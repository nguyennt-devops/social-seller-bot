import asyncio
import tempfile
import time
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import AsyncMock, patch

from app.core.config import Config
from app.core.errors import ShopError
from app.payments.usdt_watcher import (
    UsdtBep20Watcher,
    UsdtTransfer,
    format_usdt_wei,
)
from app.payments.vietqr import render_usdt_qr_png
from app.storage.database import Database


class UsdtBep20Tests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temporary_directory = tempfile.TemporaryDirectory()
        self.database_path = str(Path(self.temporary_directory.name) / 'shop.db')
        self.database = Database(self.database_path)
        await self.database.initialize()
        self.wallet = '0x742d35cc6634c0532925a3b844bc454e4438f44e'
        self.configuration = Config(
            bot_token='123:test',
            admin_ids=frozenset({999}),
            database_path=self.database_path,
            manual_topups_enabled=True,
            usdt_bep20_enabled=True,
            usdt_bep20_wallet=self.wallet,
            usdt_vnd_rate=25500,
        )
        await self.database.ensure_user(1, 'alice', 'Alice')
        await self.database.ensure_user(2, 'bob', 'Bob')

    async def asyncTearDown(self):
        self.temporary_directory.cleanup()

    async def create_usdt_topup(self, user_id=1, amount=260000):
        return await self.database.create_topup(
            user_id, amount, method='usdt_bep20', exchange_rate=26000, wallet=self.wallet
        )

    def transfer(self, **kwargs):
        return replace(
            UsdtTransfer(
                tx_hash='0x' + 'a' * 64,
                log_index=0,
                from_address='0x' + '1' * 40,
                to_address=self.wallet,
                raw_amount=10 * 10**18,
                timestamp=int(time.time()),
            ),
            **kwargs,
        )

    async def test_repeated_concurrent_scans_credit_once(self):
        await self.create_usdt_topup()
        transaction = self.transfer()
        results = await asyncio.gather(
            *[self.database.apply_usdt_transfers([transaction], self.wallet) for _ in range(3)]
        )
        self.assertEqual(sum(map(len, results)), 1)
        self.assertEqual((await self.database.user(1))['balance'], 260000)

    async def test_multiple_logs_in_one_transaction_are_distinct(self):
        await self.create_usdt_topup(1)
        await self.create_usdt_topup(2)
        first = self.transfer()
        second = replace(first, log_index=1, raw_amount=10001 * 10**15)
        credited = await self.database.apply_usdt_transfers([first, second], self.wallet)
        self.assertEqual(len(credited), 2)

    async def test_simultaneous_topups_receive_distinct_thousandth_amounts(self):
        for user_id in range(3, 17):
            await self.database.ensure_user(user_id, None, f'User {user_id}')
        topups = await asyncio.gather(
            *(self.create_usdt_topup(user_id) for user_id in range(1, 17))
        )
        self.assertEqual(
            {topup['usdt_amount'] for topup in topups},
            {f'10.{suffix:03d}' for suffix in range(16)},
        )

    async def test_quote_rounds_up_to_a_thousandth_without_floats(self):
        topup = await self.create_usdt_topup(amount=10000)
        self.assertEqual(topup['usdt_amount'], '0.385')
        self.assertEqual(topup['amount'], 10000)

    async def test_legacy_two_decimal_quote_remains_payable(self):
        topup = await self.create_usdt_topup()
        async with self.database.connect() as connection:
            await connection.execute(
                "UPDATE topups SET usdt_amount='10.00' WHERE id=?", (topup['id'],)
            )
            await connection.commit()
        reused = await self.create_usdt_topup()
        self.assertEqual(reused['usdt_amount'], '10.00')
        credited = await self.database.apply_usdt_transfers([self.transfer()], self.wallet)
        self.assertEqual(len(credited), 1)
        self.assertEqual((await self.database.user(1))['balance'], 260000)

    async def test_legacy_two_decimal_quote_reserves_its_equivalent_thousandth(self):
        topup = await self.create_usdt_topup()
        async with self.database.connect() as connection:
            await connection.execute(
                "UPDATE topups SET usdt_amount='10.00' WHERE id=?", (topup['id'],)
            )
            await connection.commit()
        new = await self.create_usdt_topup(2)
        self.assertEqual(new['usdt_amount'], '10.001')

    async def test_sub_thousandth_overpayment_is_not_credited(self):
        await self.create_usdt_topup(1)
        await self.create_usdt_topup(2)
        transaction = self.transfer(raw_amount=10001 * 10**15 + 1)
        self.assertEqual(await self.database.apply_usdt_transfers([transaction], self.wallet), [])
        self.assertEqual((await self.database.user(2))['balance'], 0)

    async def test_extra_precision_is_not_rounded_into_matching_amount(self):
        await self.create_usdt_topup()
        transaction = self.transfer(raw_amount=10 * 10**18 + 1)
        self.assertEqual(transaction.usdt_amount, '10.000000000000000001')
        self.assertEqual(await self.database.apply_usdt_transfers([transaction], self.wallet), [])
        self.assertEqual((await self.database.user(1))['balance'], 0)

    async def test_old_transfer_cannot_credit_new_request(self):
        topup = await self.create_usdt_topup()
        transaction = self.transfer(timestamp=topup['created_at'] - 1)
        self.assertEqual(await self.database.apply_usdt_transfers([transaction], self.wallet), [])

    async def test_in_time_transfer_can_credit_after_expiry(self):
        topup = await self.create_usdt_topup()
        transaction = self.transfer(timestamp=topup['expires_at'] - 1)
        with patch('app.storage.database.time.time', return_value=topup['expires_at'] + 30):
            credited = await self.database.apply_usdt_transfers([transaction], self.wallet)
        self.assertEqual(len(credited), 1)

    async def test_late_transfer_requires_review(self):
        topup = await self.create_usdt_topup()
        transaction = self.transfer(timestamp=topup['expires_at'])
        with patch('app.storage.database.time.time', return_value=transaction.timestamp + 1):
            self.assertEqual(
                await self.database.apply_usdt_transfers([transaction], self.wallet), []
            )

    async def test_usdt_observation_window_does_not_extend_payment_deadline(self):
        topup = await self.create_usdt_topup()
        self.assertEqual(topup['expires_at'] - topup['created_at'], 300)
        with patch('app.storage.database.time.time', return_value=topup['expires_at'] + 301):
            self.assertTrue(await self.database.has_active_usdt_topups())
            late = self.transfer(timestamp=topup['expires_at'] + 1)
            self.assertEqual(await self.database.apply_usdt_transfers([late], self.wallet), [])
        with patch('app.storage.database.time.time', return_value=topup['expires_at'] + 601):
            self.assertFalse(await self.database.has_active_usdt_topups())
        self.assertEqual((await self.database.user(1))['balance'], 0)

    async def test_wallet_change_does_not_reuse_or_credit_old_request(self):
        topup = await self.create_usdt_topup()
        other_wallet = '0x' + '3' * 40
        transaction = self.transfer(to_address=other_wallet)
        self.assertEqual(await self.database.apply_usdt_transfers([transaction], other_wallet), [])
        new = await self.database.create_topup(
            1, 260000, method='usdt_bep20', exchange_rate=26000, wallet=other_wallet
        )
        self.assertNotEqual(topup['id'], new['id'])

    async def test_env_disable_is_respected(self):
        settings = await self.database.payment_settings(
            replace(self.configuration, usdt_bep20_enabled=False)
        )
        self.assertFalse(settings['usdt_topups_enabled'])

    async def test_invalid_rate_is_rejected(self):
        for rate in (0, -1, 999, 1000001):
            with self.assertRaises(ShopError):
                await self.database.create_topup(1, 260000, method='usdt_bep20', exchange_rate=rate)

    async def test_recent_expired_amount_is_not_immediately_reassigned(self):
        topup = await self.create_usdt_topup()
        with patch('app.storage.database.time.time', return_value=topup['expires_at'] + 1):
            new = await self.create_usdt_topup(2)
        self.assertEqual(new['usdt_amount'], '10.001')

    async def test_database_failure_does_not_advance_watcher_cursor(self):
        await self.create_usdt_topup()
        watcher = UsdtBep20Watcher(self.configuration, self.database)
        watcher._scan_wallet, watcher._scan_block = self.wallet, 42

        async def fetch(*args, progress, **kwargs):
            progress.scanned_block = 100
            return [self.transfer()]

        with (
            patch('app.payments.usdt_watcher.fetch_incoming_usdt_transfers', side_effect=fetch),
            patch.object(
                self.database, 'apply_usdt_transfers', side_effect=RuntimeError('DB failed')
            ),
            self.assertRaisesRegex(RuntimeError, 'DB failed'),
        ):
            await watcher.poll_once()
        self.assertEqual(watcher._scan_block, 42)

    async def test_failure_rolls_back_receipts_and_wallet_credit_together(self):
        await self.create_usdt_topup()
        with self.assertRaises(OverflowError):
            await self.database.apply_usdt_transfers(
                [
                    self.transfer(),
                    self.transfer(log_index=1, raw_amount=10**60),
                ],
                self.wallet,
            )
        self.assertEqual((await self.database.user(1))['balance'], 0)
        self.assertEqual(
            len(await self.database.apply_usdt_transfers([self.transfer()], self.wallet)), 1
        )

    async def test_settings_table_seeds_26000_and_falls_back_to_env_25500(self):
        settings = await self.database.payment_settings(self.configuration)
        self.assertEqual(settings['usdt_vnd_rate'], 26000)
        self.assertEqual(settings['usdt_bep20_wallet'], self.wallet)
        self.assertTrue(settings['usdt_topups_enabled'])

        await self.database.set_settings({'usdt_vnd_rate': 'invalid'})
        fallback = await self.database.payment_settings(self.configuration)
        self.assertEqual(fallback['usdt_vnd_rate'], 25500)

    async def test_usdt_qr_png_renders_valid_png_with_center_badge(self):
        png = render_usdt_qr_png(self.wallet)
        self.assertTrue(png.startswith(b'\x89PNG\r\n\x1a\n'))
        self.assertGreater(len(png), 2000)

    async def test_concurrent_same_amount_topups_assign_distinct_usdt_amounts(self):
        first_topup = await self.create_usdt_topup(1)
        second_topup = await self.create_usdt_topup(2)
        self.assertEqual(first_topup['usdt_amount'], '10.000')
        self.assertEqual(second_topup['usdt_amount'], '10.001')

    async def test_watcher_credits_matching_transfer_and_flags_mismatch_for_review(self):
        topup = await self.create_usdt_topup(1)
        self.assertEqual(topup['usdt_amount'], '10.000')
        self.assertTrue(await self.database.has_active_usdt_topups())

        now = int(time.time())
        tx_match = UsdtTransfer(
            tx_hash='0x' + 'a' * 64,
            log_index=0,
            from_address='0x' + '1' * 40,
            to_address=self.wallet,
            raw_amount=10 * 10**18,
            timestamp=now,
        )
        tx_wrong = UsdtTransfer(
            tx_hash='0x' + 'b' * 64,
            log_index=1,
            from_address='0x' + '2' * 40,
            to_address=self.wallet,
            raw_amount=5 * 10**18,
            timestamp=now,
        )
        self.assertEqual(format_usdt_wei(tx_match.raw_amount), '10.000')

        notify = AsyncMock()
        watcher = UsdtBep20Watcher(
            self.configuration, self.database, notify_topup=notify, interval=5.0
        )
        with patch(
            'app.payments.usdt_watcher.fetch_incoming_usdt_transfers',
            new=AsyncMock(return_value=[tx_match, tx_wrong]),
        ):
            credited = await watcher.poll_once()

        self.assertEqual(len(credited), 1)
        self.assertEqual(credited[0]['user_id'], 1)
        self.assertEqual(credited[0]['amount'], 260000)
        self.assertEqual((await self.database.user(1))['balance'], 260000)
        notify.assert_awaited_once_with(1, 260000, topup['reference'])

        issues = await self.database.payment_issues()
        self.assertEqual(len(issues), 1)
        self.assertEqual(issues[0]['gateway'], 'USDT_BEP20')
        self.assertEqual(issues[0]['amount'], 130000)
