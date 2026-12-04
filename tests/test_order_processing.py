import asyncio
import tempfile
import threading
import unittest
import zipfile
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from app.core.config import Config
from app.core.errors import ShopError
from app.core.order_limiter import OrderLimiter
from app.inventory.delivery import ExportCancelled, order_file
from app.inventory.models import InventoryAccount
from app.storage.database import Database


class OrderProcessingTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.database = Database(str(Path(self.temp.name) / 'shop.db'))
        await self.database.initialize()
        self.configuration = Config(bot_token='123456:TEST', admin_ids=frozenset({999}))
        await self.database.ensure_user(1, None, 'Customer')
        topup = await self.database.create_topup(1, 10000)
        await self.database.process_topup(topup['id'], 999, True)
        self.product_id = await self.database.add_product(
            'Mail', '', 100, format='Email|PasswordRecovery'
        )
        await self.database.add_inventory(
            self.product_id, [InventoryAccount(email='test@example.com', recovery_password=None)]
        )

    async def asyncTearDown(self):
        self.temp.cleanup()

    async def purchase(self):
        quote = await self.database.create_quote(1, self.product_id, 1)
        return await self.database.checkout(1, quote['token'])

    async def test_independent_limiters_share_per_user_and_global_slots(self):
        configuration = replace(self.configuration, max_concurrent_orders=2)
        first = OrderLimiter(self.database, configuration)
        second = OrderLimiter(Database(self.database.path), configuration)
        async with first.operation(1):
            with self.assertRaises(ShopError) as rejected:
                async with second.operation(1):
                    self.fail('Same user admitted twice')
            self.assertEqual(rejected.exception.code, 'order_in_progress')
            async with second.operation(2):
                with self.assertRaises(ShopError) as full:
                    async with OrderLimiter(Database(self.database.path), configuration).operation(
                        3
                    ):
                        self.fail('Global limit exceeded')
                self.assertEqual(full.exception.code, 'server_busy')
        async with second.operation(1):
            pass

    async def test_expired_lease_recovers_and_old_owner_cannot_unlock_new_owner(self):
        await self.database.acquire_order_slot(1, 'old', 1, -1)
        await self.database.acquire_order_slot(1, 'new', 1, 60)
        await self.database.release_order_slot('old')
        with self.assertRaises(ShopError):
            await self.database.acquire_order_slot(2, 'other', 1, 60)
        await self.database.release_order_slot('new')
        await self.database.acquire_order_slot(2, 'other', 1, 60)
        await self.database.release_order_slot('other')

    async def test_timeout_and_cancellation_release_slots(self):
        limiter = OrderLimiter(
            self.database, replace(self.configuration, order_processing_timeout=0.02)
        )
        with self.assertRaises(ShopError) as timed_out:
            async with limiter.operation(1):
                await asyncio.Event().wait()
        self.assertEqual(timed_out.exception.code, 'order_timeout')
        entered = asyncio.Event()

        async def run():
            async with limiter.operation(1):
                entered.set()
                await asyncio.Event().wait()

        task = asyncio.create_task(run())
        await entered.wait()
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task
        async with OrderLimiter(Database(self.database.path), self.configuration).operation(1):
            pass

    async def test_oversized_delivery_is_rejected_before_debit_or_stock_change(self):
        quote = await self.database.create_quote(1, self.product_id, 1)
        self.database.max_order_bytes = 5
        with self.assertRaises(ShopError) as rejected:
            await self.database.checkout(1, quote['token'])
        self.assertEqual(rejected.exception.code, 'delivery_too_large')
        self.assertEqual((await self.database.user(1))['balance'], 10000)
        self.assertEqual((await self.database.product(self.product_id))['stock'], 1)
        self.assertEqual(await self.database.history(1), [])

    async def test_delivery_is_one_txt_or_one_zip_and_temp_files_are_removed(self):
        order = await self.purchase()
        async with order_file(self.database, order['id'], 1, self.configuration) as (_, path):
            self.assertEqual(path.suffix, '.txt')
            self.assertEqual(path.read_bytes(), b'test@example.com|\n')
        self.assertFalse(path.exists())
        with self.assertRaisesRegex(RuntimeError, 'simulated send failure'):
            async with order_file(
                self.database, order['id'], 1, replace(self.configuration, order_zip_threshold_mb=0)
            ) as (_, archive):
                self.assertEqual(archive.suffix, '.zip')
                with zipfile.ZipFile(archive) as zipped:
                    self.assertEqual(zipped.namelist(), [order['order_id'] + '.txt'])
                    self.assertEqual(zipped.read(zipped.namelist()[0]), b'test@example.com|\n')
                raise RuntimeError('simulated send failure')
        self.assertFalse(archive.exists())

    async def test_cancellation_joins_export_worker_before_removing_directory(self):
        order = await self.purchase()
        started = threading.Event()
        directories = []

        def worker(database_path, row, directory, threshold, limit, cancelled):
            directories.append(Path(directory))
            started.set()
            cancelled.wait(timeout=5)
            raise ExportCancelled

        async def run():
            async with order_file(self.database, order['id'], 1, self.configuration):
                self.fail('Cancelled export should not be delivered')

        with patch('app.inventory.delivery._export', side_effect=worker):
            task = asyncio.create_task(run())
            self.assertTrue(await asyncio.to_thread(started.wait, 5))
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await asyncio.wait_for(task, timeout=5)
        self.assertFalse(directories[0].exists())
