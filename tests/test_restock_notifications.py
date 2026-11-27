import asyncio
import tempfile
import time
import unittest
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import httpx
from aiogram.exceptions import TelegramForbiddenError, TelegramNetworkError, TelegramRetryAfter
from aiogram.methods import SendMessage

from app.api.application import create_app
from app.config import Config
from app.inventory.models import InventoryAccount
from app.runtime import start_services
from app.storage.database import Database
from app.storage.restocks import (
    DELIVERIES_SQL,
    DELIVERY_LEASE_SECONDS,
    NOTIFICATIONS_SQL,
    claim_delivery,
    finish_delivery,
    subscribe_customer,
)
from app.telegram.restocks import RestockNotifier, restock_message


class RestockNotificationsTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.database = Database(str(Path(self.directory.name) / 'shop.db'))
        await self.database.initialize()
        self.configuration = Config(bot_token='123456:TEST', admin_ids=frozenset({999}))
        for user_id in (1, 2, 3, 999):
            await self.database.ensure_user(user_id, None, f'Customer {user_id}')
        for user_id in (1, 2, 999):
            await subscribe_customer(self.database, user_id)
        self.key = await self.database.get_or_create_api_key(999)
        self.product_id = await self.database.add_product(
            'Hotmail <Trust> & New', '', 120, format='Email|Password'
        )
        self.client = httpx.AsyncClient(
            transport=httpx.ASGITransport(create_app(self.configuration, self.database)),
            base_url='http://test',
            headers={'Authorization': f'Bearer {self.key}', 'X-Product-Format': 'Email|Password'},
        )
        self.bot = AsyncMock()
        self.notifier = RestockNotifier(self.database, self.configuration.admin_ids)

    async def asyncTearDown(self):
        await self.notifier.stop()
        await self.client.aclose()
        self.directory.cleanup()

    async def upload(self, quantity, *, prefix='account', product_id=None, notify=None):
        content = '\n'.join(
            f'{prefix}{index}@example.com|private-secret' for index in range(quantity)
        )
        return await self.client.post(
            f'/api/admin/products/{product_id or self.product_id}/inventory',
            content=content.encode(),
            params={'notify': notify} if notify is not None else None,
        )

    async def queue(self):
        response = await self.upload(1001)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json(), {'added': 1001, 'skipped': 0})

    async def notification_count(self):
        async with self.database.connect() as connection:
            return (
                await (
                    await connection.execute('SELECT COUNT(*) FROM restock_notifications')
                ).fetchone()
            )[0]

    async def test_threshold_counts_only_new_accounts_for_each_upload_and_product(self):
        for quantity in (0, 1, 999):
            response = await self.upload(quantity, prefix=f'batch{quantity}-')
            self.assertEqual(response.status_code, 400 if quantity == 0 else 200)
            self.assertEqual(await self.notification_count(), 0)
        response = await self.upload(1000, prefix='batch1000-')
        self.assertEqual(response.json(), {'added': 1000, 'skipped': 0})
        self.assertEqual(await self.notification_count(), 1)
        response = await self.upload(1000, prefix='batch1000-')
        self.assertEqual(response.json(), {'added': 0, 'skipped': 1000})
        self.assertEqual(await self.notification_count(), 1)
        response = await self.upload(2000, prefix='batch1000-')
        self.assertEqual(response.json(), {'added': 1000, 'skipped': 1000})
        self.assertEqual(await self.notification_count(), 2)
        another_product = await self.database.add_product(
            'Another product', '', 450, format='Email|Password'
        )
        self.assertEqual((await self.upload(1001, product_id=another_product)).status_code, 200)
        self.assertEqual(await self.notification_count(), 3)

    async def test_admin_overrides_restock_notification_for_each_upload(self):
        self.assertEqual((await self.upload(1, notify='always')).json()['added'], 1)
        self.assertEqual(await self.notification_count(), 1)
        self.assertEqual((await self.upload(1, notify='always')).json()['added'], 0)
        self.assertEqual(await self.notification_count(), 1)
        self.assertEqual(
            (await self.upload(1000, prefix='silent-', notify='never')).json()['added'], 1000
        )
        self.assertEqual(await self.notification_count(), 1)

    async def test_legacy_notification_constraint_migrates_with_delivery_progress(self):
        async with self.database.connect() as connection:
            await connection.execute('DROP TABLE restock_deliveries')
            await connection.execute('DROP TABLE restock_notifications')
            await connection.execute(
                NOTIFICATIONS_SQL.replace('added_quantity > 0', 'added_quantity > 1000')
            )
            await connection.execute(DELIVERIES_SQL)
            await connection.execute(
                'INSERT INTO restock_notifications VALUES(7, ?, ?, 1001, 1001, 120, 1)',
                (self.product_id, 'Previous product'),
            )
            await connection.execute(
                "INSERT INTO restock_deliveries(notification_id,user_id,status) VALUES(7,1,'sent')"
            )
            await connection.commit()
        await self.database.initialize()
        await self.database.initialize()
        self.assertEqual((await self.upload(1, notify='always')).json()['added'], 1)
        async with self.database.connect() as connection:
            progress = await (
                await connection.execute(
                    'SELECT status FROM restock_deliveries WHERE notification_id=7 AND user_id=1'
                )
            ).fetchone()
            self.assertEqual(progress['status'], 'sent')
            self.assertIsNone(
                await (await connection.execute('PRAGMA foreign_key_check')).fetchone()
            )
        self.assertEqual(await self.notification_count(), 2)

    async def test_message_matches_committed_snapshot_and_buy_button_and_language(self):
        await self.database.add_inventory(
            self.product_id, [InventoryAccount(email='old@example.com', password='old')]
        )
        await self.queue()
        await self.database.set_product(self.product_id, price=999)
        delivery = await claim_delivery(self.database)
        text, markup = restock_message(delivery)
        self.assertIn('Hotmail &lt;Trust&gt; &amp; New', text)
        self.assertIn('Thêm: <b>1,001</b>', text)
        self.assertIn('Tồn kho: <b>1,002</b>', text)
        self.assertIn('Giá: <b>120đ</b>', text)
        self.assertEqual(markup.inline_keyboard[0][0].text, '🛒 Mua ngay')
        self.assertEqual(markup.inline_keyboard[0][0].callback_data, f'quantity:{self.product_id}')
        self.assertNotIn('private-secret', text)
        english, english_markup = restock_message(replace(delivery, language='en'))
        self.assertIn('Added:', english)
        self.assertEqual(english_markup.inline_keyboard[0][0].text, '🛒 Buy now')

    async def test_customer_snapshot_excludes_non_subscribers_and_later_starters_and_admins(self):
        await self.queue()
        await subscribe_customer(self.database, 3)
        for _ in range(4):
            await self.notifier.deliver_next(self.bot)
        self.assertEqual([call.args[0] for call in self.bot.send_message.await_args_list], [1, 2])
        self.assertEqual(self.bot.send_message.await_args.kwargs['parse_mode'], 'HTML')
        self.assertIsNone(await claim_delivery(self.database))

    async def test_failed_import_cannot_queue_or_commit_stock(self):
        with patch(
            'app.storage.database.enqueue_restock', side_effect=RuntimeError('queue unavailable')
        ):
            with self.assertRaises(Exception):
                await self.upload(1001)
        self.assertEqual((await self.database.product(self.product_id))['stock'], 0)
        self.assertEqual(await self.notification_count(), 0)
        response = await self.client.post(
            f'/api/admin/products/{self.product_id}/inventory', content=b'invalid'
        )
        self.assertEqual(response.status_code, 400)
        self.assertEqual(await self.notification_count(), 0)

    async def test_demo_uploads_and_unauthorized_uploads_do_not_queue(self):
        response = await self.client.post(
            f'/api/admin/products/{self.product_id}/inventory',
            content=b'a@example.com|secret',
            headers={'Authorization': 'Bearer invalid'},
        )
        self.assertEqual(response.status_code, 401)
        await self.client.aclose()
        self.client = httpx.AsyncClient(
            transport=httpx.ASGITransport(
                create_app(replace(self.configuration, demo_mode=True), self.database)
            ),
            base_url='http://test',
            headers={'Authorization': f'Bearer {self.key}', 'X-Product-Format': 'Email|Password'},
        )
        await self.queue()
        self.assertEqual(await self.notification_count(), 0)
        self.assertEqual((await self.upload(1, prefix='demo-', notify='always')).status_code, 200)
        self.assertEqual(await self.notification_count(), 0)

    async def test_leases_survive_restart_and_prevent_competing_workers(self):
        await self.queue()
        timestamp = time.time()
        first, second = await asyncio.gather(
            claim_delivery(self.database, timestamp), claim_delivery(self.database, timestamp)
        )
        self.assertNotEqual(first.user_id, second.user_id)
        await finish_delivery(self.database, second)
        admin_delivery = await claim_delivery(self.database, timestamp)
        await finish_delivery(self.database, admin_delivery, skipped=True)
        self.assertIsNone(await claim_delivery(self.database, timestamp))
        restarted_database = Database(self.database.path)
        await restarted_database.initialize()
        recovered = await claim_delivery(restarted_database, timestamp + DELIVERY_LEASE_SECONDS + 1)
        self.assertEqual(recovered.user_id, first.user_id)
        await finish_delivery(self.database, first)
        self.assertIsNone(
            await claim_delivery(restarted_database, timestamp + DELIVERY_LEASE_SECONDS + 1)
        )
        await finish_delivery(restarted_database, recovered)
        self.assertIsNone(
            await claim_delivery(restarted_database, timestamp + DELIVERY_LEASE_SECONDS * 2 + 2)
        )

    async def test_blocked_customer_does_not_interrupt_remaining_recipients(self):
        await self.queue()
        self.bot.send_message.side_effect = [
            TelegramForbiddenError(method=SendMessage(chat_id=1, text=''), message='blocked'),
            None,
        ]
        await self.notifier.deliver_next(self.bot)
        await self.notifier.deliver_next(self.bot)
        self.assertEqual(self.bot.send_message.await_count, 2)

    async def test_retry_after_and_network_errors_preserve_pending_recipients(self):
        await self.queue()
        self.bot.send_message.side_effect = TelegramRetryAfter(
            method=SendMessage(chat_id=1, text=''), message='rate limit', retry_after=10
        )
        delay = await self.notifier.deliver_next(self.bot)
        self.assertEqual(delay, 10)
        self.bot.send_message.side_effect = TelegramNetworkError(
            method=SendMessage(chat_id=2, text=''), message='temporary failure'
        )
        await self.notifier.deliver_next(self.bot)
        async with self.database.connect() as connection:
            deliveries = await (
                await connection.execute('SELECT * FROM restock_deliveries WHERE user_id IN (1,2)')
            ).fetchall()
        self.assertTrue(all(delivery['status'] == 'pending' for delivery in deliveries))
        self.assertTrue(all(delivery['available_at'] > time.time() for delivery in deliveries))

    async def test_existing_users_are_synced_into_customer_audience(self):
        async with self.database.connect() as connection:
            await connection.execute('DROP TABLE telegram_customers')
            await connection.commit()
        await self.database.initialize()
        await self.database.ensure_user(4, None, 'Later customer')
        await self.database.initialize()
        async with self.database.connect() as connection:
            subscribers = await (
                await connection.execute('SELECT user_id FROM telegram_customers')
            ).fetchall()
        self.assertEqual({row['user_id'] for row in subscribers}, {1, 2, 3, 4, 999})

    async def test_api_lifespan_reuses_shared_bot_and_closes_only_owned_bot(self):
        for shared_bot in (self.bot, None):
            with self.subTest(shared_bot=shared_bot is not None):
                self.bot.reset_mock()
                worker = SimpleNamespace(start=AsyncMock(), stop=AsyncMock())
                application = create_app(self.configuration, self.database, telegram_bot=shared_bot)
                with (
                    patch('app.api.application.Bot', return_value=self.bot) as bot_factory,
                    patch('app.api.application.RestockNotifier', return_value=worker),
                ):
                    async with application.router.lifespan_context(application):
                        worker.start.assert_awaited_once_with(self.bot)
                    worker.stop.assert_awaited_once()
                    if shared_bot is None:
                        bot_factory.assert_called_once()
                        self.bot.session.close.assert_awaited_once()
                    else:
                        bot_factory.assert_not_called()
                        self.bot.session.close.assert_not_awaited()

    async def test_demo_lifespan_never_starts_telegram_delivery(self):
        application = create_app(replace(self.configuration, demo_mode=True), self.database)
        with patch('app.api.application.Bot') as bot_factory:
            async with application.router.lifespan_context(application):
                pass
        bot_factory.assert_not_called()

    async def test_bot_without_api_starts_and_stops_restock_worker(self):
        dispatcher = SimpleNamespace(start_polling=AsyncMock())
        shop = SimpleNamespace(
            configuration=replace(self.configuration, api_enabled=False),
            database=self.database,
            dispatcher=Mock(return_value=dispatcher),
        )
        worker = SimpleNamespace(start=AsyncMock(), stop=AsyncMock())
        watcher = SimpleNamespace(start=AsyncMock(), stop=AsyncMock())
        with (
            patch('app.runtime.RestockNotifier', return_value=worker),
            patch('app.runtime.UsdtBep20Watcher', return_value=watcher),
        ):
            await start_services(self.bot, shop)
        worker.start.assert_awaited_once_with(self.bot)
        worker.stop.assert_awaited_once()
        watcher.stop.assert_awaited_once()
