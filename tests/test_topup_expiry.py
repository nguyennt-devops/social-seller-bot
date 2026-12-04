import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from app.core.constants import TOPUP_TTL_SECONDS
from app.core.errors import ShopError
from app.payments.pay2s_webhook import Pay2STransaction
from app.storage.database import Database


class TopupExpiryTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.database = Database(str(Path(self.temp.name) / 'shop.db'))
        await self.database.initialize()
        await self.database.ensure_user(1, None, 'Customer')
        self.now = int(time.time())
        with patch('app.storage.database.time.time', return_value=self.now):
            self.row = await self.database.create_topup(1, 20000)

    async def asyncTearDown(self):
        self.temp.cleanup()

    async def test_bank_and_usdt_expire_exactly_five_minutes_after_creation(self):
        for method in ('bank', 'usdt_bep20'):
            with self.subTest(method=method):
                with patch('app.storage.database.time.time', return_value=self.now):
                    row = await self.database.create_topup(
                        1,
                        260000,
                        method=method,
                        exchange_rate=26000,
                        wallet='0x' + '1' * 40,
                    )
                self.assertEqual(row['expires_at'] - row['created_at'], 300)
                with patch('app.storage.database.time.time', return_value=self.now + 299):
                    pending = await self.database.topups(pending_only=True)
                    self.assertIn(row['id'], [item['id'] for item in pending])
                with patch('app.storage.database.time.time', return_value=self.now + 300):
                    pending = await self.database.topups(pending_only=True)
                    self.assertNotIn(row['id'], [item['id'] for item in pending])
                    history = {item['id']: item for item in await self.database.topups(1)}
                    self.assertEqual(history[row['id']]['status'], 'expired')

    async def test_existing_issued_deadline_is_preserved_after_restart(self):
        async with self.database.connect() as connection:
            await connection.execute(
                'UPDATE topups SET expires_at=? WHERE id=?', (self.now + 600, self.row['id'])
            )
            await connection.commit()
        with patch('app.storage.database.time.time', return_value=self.now + 301):
            reopened = Database(self.database.path)
            await reopened.initialize()
            row = await reopened.create_topup(1, 20000)
        self.assertEqual(row['id'], self.row['id'])
        self.assertEqual(row['expires_at'], self.now + 600)

    def transaction(self, row=None, suffix='1'):
        row = self.row if row is None else row
        return Pay2STransaction(
            id='tx-' + suffix,
            transactionNumber='bank-' + suffix,
            gateway='ACB',
            accountNumber='0012345',
            transferType='IN',
            transferAmount=row['amount'],
            content=row['reference'],
        )

    async def test_reopening_does_not_extend_five_minute_deadline(self):
        self.assertEqual(self.row['expires_at'], self.now + TOPUP_TTL_SECONDS)
        with patch('app.storage.database.time.time', return_value=self.now + TOPUP_TTL_SECONDS - 1):
            reopened = Database(self.database.path)
            await reopened.initialize()
            row = await reopened.create_topup(1, 20000)
        self.assertEqual(
            (row['reference'], row['expires_at']),
            (self.row['reference'], self.now + TOPUP_TTL_SECONDS),
        )

    async def test_exact_deadline_expires_and_renews_with_new_code(self):
        with patch('app.storage.database.time.time', return_value=self.now + TOPUP_TTL_SECONDS):
            self.assertEqual(await self.database.topups(pending_only=True), [])
            self.assertEqual((await self.database.topups(1))[0]['status'], 'expired')
            row = await self.database.create_topup(1, 20000)
        self.assertNotEqual(row['reference'], self.row['reference'])
        self.assertEqual(row['expires_at'], self.now + 2 * TOPUP_TTL_SECONDS)

    async def test_expired_requests_release_pending_limit(self):
        for amount in (30000, 40000, 50000, 60000):
            with patch('app.storage.database.time.time', return_value=self.now):
                await self.database.create_topup(1, amount)
        with patch('app.storage.database.time.time', return_value=self.now + TOPUP_TTL_SECONDS):
            await self.database.create_topup(1, 70000)
            self.assertEqual(len(await self.database.topups(pending_only=True)), 1)

    async def test_webhook_at_deadline_goes_to_review_without_credit(self):
        with patch('app.storage.database.time.time', return_value=self.now + TOPUP_TTL_SECONDS):
            self.assertEqual(
                await self.database.apply_pay2s_transactions(
                    [self.transaction()], '0012345', 'ACB'
                ),
                [],
            )
            self.assertEqual(
                await self.database.apply_pay2s_transactions(
                    [self.transaction()], '0012345', 'ACB'
                ),
                [],
            )
        self.assertEqual((await self.database.user(1))['balance'], 0)
        issues = await self.database.payment_issues()
        self.assertEqual(len(issues), 1)
        self.assertEqual(issues[0]['reason'], 'topup_expired')

    async def test_paid_before_expiry_stays_approved_and_replay_does_not_credit(self):
        with patch('app.storage.database.time.time', return_value=self.now + TOPUP_TTL_SECONDS - 1):
            self.assertEqual(
                len(
                    await self.database.apply_pay2s_transactions(
                        [self.transaction()], '0012345', 'ACB'
                    )
                ),
                1,
            )
        with patch(
            'app.storage.database.time.time', return_value=self.now + TOPUP_TTL_SECONDS + 100
        ):
            self.assertEqual(
                await self.database.apply_pay2s_transactions(
                    [self.transaction(), self.transaction(suffix='2')], '0012345', 'ACB'
                ),
                [],
            )
            self.assertEqual((await self.database.topups(1))[0]['status'], 'approved')
        self.assertEqual((await self.database.user(1))['balance'], 20000)

    async def test_manual_approval_cannot_bypass_expiry(self):
        with (
            patch('app.storage.database.time.time', return_value=self.now + TOPUP_TTL_SECONDS),
            self.assertRaises(ShopError) as error,
        ):
            await self.database.process_topup(self.row['id'], 999, True)
        self.assertEqual(error.exception.code, 'topup_expired')
        self.assertEqual((await self.database.user(1))['balance'], 0)

    async def test_old_schema_migration_keeps_codes_wallet_receipts_and_sequence(self):
        paid = await self.database.create_topup(1, 30000)
        await self.database.apply_pay2s_transactions([self.transaction(paid)], '0012345', 'ACB')
        async with self.database.connect() as connection:
            await connection.execute("""CREATE TABLE topups_old (
                id INTEGER PRIMARY KEY AUTOINCREMENT, reference TEXT,
                user_id INTEGER NOT NULL REFERENCES users(user_id), amount INTEGER NOT NULL,
                status TEXT NOT NULL DEFAULT 'pending' CHECK(status IN ('pending','approved','rejected')),
                created_at INTEGER NOT NULL, processed_at INTEGER, processed_by INTEGER)""")
            await connection.execute("""INSERT INTO topups_old SELECT id,reference,user_id,amount,status,
                                   created_at,processed_at,processed_by FROM topups""")
            await connection.execute('DROP TABLE topups')
            await connection.execute('ALTER TABLE topups_old RENAME TO topups')
            await connection.execute("UPDATE sqlite_sequence SET seq=200 WHERE name='topups'")
            await connection.commit()
        with patch('app.storage.database.time.time', return_value=self.now + TOPUP_TTL_SECONDS + 1):
            reopened = Database(self.database.path)
            await reopened.initialize()
            rows = {row['id']: row for row in await reopened.topups(1)}
            self.assertEqual(rows[self.row['id']]['status'], 'expired')
            self.assertEqual(rows[self.row['id']]['expires_at'], self.now + TOPUP_TTL_SECONDS)
            self.assertEqual(rows[self.row['id']]['reference'], self.row['reference'])
            self.assertEqual(rows[paid['id']]['status'], 'approved')
            self.assertEqual(
                await reopened.apply_pay2s_transactions([self.transaction(paid)], '0012345', 'ACB'),
                [],
            )
            new = await reopened.create_topup(1, 40000)
        self.assertGreater(new['id'], 200)
        self.assertEqual((await reopened.user(1))['balance'], 30000)
        async with reopened.connect() as connection:
            self.assertEqual(
                await (await connection.execute('PRAGMA foreign_key_check')).fetchall(), []
            )

    async def test_lower_minimum_migration_preserves_existing_deadlines_and_receipts(self):
        paid = await self.database.create_topup(1, 30000)
        await self.database.apply_pay2s_transactions([self.transaction(paid)], '0012345', 'ACB')
        async with self.database.connect() as connection:
            await connection.execute(
                'UPDATE topups SET expires_at=? WHERE id=?', (self.now + 123, self.row['id'])
            )
            await connection.execute("""CREATE TABLE topups_old (
                id INTEGER PRIMARY KEY AUTOINCREMENT, reference TEXT,
                user_id INTEGER NOT NULL REFERENCES users(user_id),
                amount INTEGER NOT NULL CHECK(amount BETWEEN 20000 AND 10000000),
                status TEXT NOT NULL DEFAULT 'pending' CHECK(status IN ('pending','approved','rejected','expired')),
                created_at INTEGER NOT NULL, expires_at INTEGER NOT NULL,
                processed_at INTEGER, processed_by INTEGER)""")
            await connection.execute("""INSERT INTO topups_old
                SELECT id,reference,user_id,amount,status,created_at,expires_at,processed_at,processed_by FROM topups""")
            await connection.execute('DROP TABLE topups')
            await connection.execute('ALTER TABLE topups_old RENAME TO topups')
            await connection.execute("UPDATE sqlite_sequence SET seq=200 WHERE name='topups'")
            await connection.commit()
        with patch('app.storage.database.time.time', return_value=self.now):
            reopened = Database(self.database.path)
            await reopened.initialize()
            await reopened.initialize()
            rows = {row['id']: row for row in await reopened.topups(1)}
            self.assertEqual(rows[self.row['id']]['reference'], self.row['reference'])
            self.assertEqual(rows[self.row['id']]['expires_at'], self.now + 123)
            self.assertEqual(rows[paid['id']]['status'], 'approved')
            self.assertEqual(
                await reopened.apply_pay2s_transactions([self.transaction(paid)], '0012345', 'ACB'),
                [],
            )
            self.assertEqual((await reopened.user(1))['balance'], 30000)
            new = await reopened.create_topup(1, 10000)
            self.assertGreater(new['id'], 200)
            self.assertEqual(new['amount'], 10000)
            self.assertEqual(new['expires_at'], self.now + TOPUP_TTL_SECONDS)
            credited = await reopened.apply_pay2s_transactions(
                [self.transaction(new, suffix='10k')], '0012345', 'ACB'
            )
            self.assertEqual(len(credited), 1)
            self.assertEqual((await reopened.user(1))['balance'], 40000)
        async with reopened.connect() as connection:
            self.assertEqual(
                await (await connection.execute('PRAGMA foreign_key_check')).fetchall(), []
            )
