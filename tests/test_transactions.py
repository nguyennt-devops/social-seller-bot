import tempfile
import time
import unittest
from pathlib import Path

import httpx

from app.api.app_factory import create_app
from app.core.config import Config
from app.payments.pay2s_webhook import Pay2STransaction
from app.storage.database import Database
from app.storage.reconciliation_repo import resolve_issue


class TransactionsTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.database = Database(str(Path(self.temp.name) / 'test.db'))
        await self.database.initialize()
        await self.database.ensure_user(1, 'customer', 'Nguyễn Đăng')
        await self.database.ensure_user(999, 'admin', 'Admin')
        self.configuration = Config(
            bot_token='123456:TEST',
            admin_ids=frozenset({999}),
            bank_account='123',
            pay2s_gateway='ACB',
        )
        self.auth = {'Authorization': 'Bearer ' + await self.database.get_or_create_api_key(999)}
        self.client = httpx.AsyncClient(
            transport=httpx.ASGITransport(create_app(self.configuration, self.database)),
            base_url='http://test',
        )

    async def asyncTearDown(self):
        await self.client.aclose()
        self.temp.cleanup()

    async def get(self, **params):
        response = await self.client.get(
            '/api/admin/transactions', params=params, headers=self.auth
        )
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    async def receipt(self, reference='', amount=20000, number=1):
        transaction = Pay2STransaction(
            id=f'PAY-{number}',
            gateway='ACB',
            transactionNumber=f'BANK-{number}',
            accountNumber='123',
            content=reference,
            transferType='IN',
            transferAmount=amount,
        )
        await self.database.apply_pay2s_transactions([transaction], '123', 'ACB')
        return transaction

    async def test_empty_ledger_requires_admin_and_valid_filters(self):
        self.assertEqual((await self.client.get('/api/admin/transactions')).status_code, 401)
        key = await self.database.get_or_create_api_key(1)
        self.assertEqual(
            (
                await self.client.get(
                    '/api/admin/transactions', headers={'Authorization': f'Bearer {key}'}
                )
            ).status_code,
            403,
        )
        for params in (
            {'status': 'invalid'},
            {'offset': -1},
            {'limit': 0},
            {'limit': 201},
            {'q': 'x' * 101},
        ):
            self.assertEqual(
                (
                    await self.client.get(
                        '/api/admin/transactions', headers=self.auth, params=params
                    )
                ).status_code,
                422,
            )
        result = await self.get()
        self.assertEqual(result['items'], [])
        self.assertEqual(result['summary']['credited_amount'], 0)

    async def test_all_statuses_include_unpaid_expiry_and_automatic_credit_without_duplicates(self):
        paid = await self.database.create_topup(1, 20000)
        await self.receipt(paid['reference'])
        await self.database.create_topup(1, 30000)
        expired = await self.database.create_topup(1, 40000)
        review = await self.database.create_topup(1, 50000)
        async with self.database.connect() as connection:
            await connection.execute(
                'UPDATE topups SET expires_at=? WHERE id IN (?,?)',
                (int(time.time()) - 1, expired['id'], review['id']),
            )
            await connection.commit()
        await self.receipt(review['reference'], 50000, 2)
        rejected = await self.database.create_topup(1, 60000)
        await self.database.process_topup(rejected['id'], 999, False)
        result = await self.get()
        self.assertEqual(
            result['summary'],
            {
                'total': 5,
                'success': 1,
                'review': 1,
                'expired': 1,
                'pending': 1,
                'closed': 1,
                'credited_amount': 20000,
            },
        )
        self.assertEqual(len(result['items']), 5)
        for status in ('success', 'review', 'expired', 'pending', 'closed'):
            page = await self.get(status=status)
            self.assertEqual(page['total'], 1)
            self.assertEqual(page['items'][0]['status'], status)
        paid_item = (await self.get(status='success'))['items'][0]
        self.assertEqual(paid_item['user_id'], 1)
        self.assertEqual(paid_item['payment']['external_id'], 'PAY-1')
        self.assertEqual(paid_item['source'], 'pay2s')
        self.assertEqual((await self.get(status='review'))['items'][0]['reason'], 'topup_expired')

    async def test_missing_reference_and_manual_credit_are_preserved(self):
        manual = await self.database.create_topup(1, 20000)
        await self.database.process_topup(manual['id'], 999, True)
        await self.receipt(number=1)
        result = await self.get()
        self.assertEqual(result['summary']['success'], 1)
        self.assertEqual(result['summary']['review'], 1)
        unknown = next(row for row in result['items'] if row['status'] == 'review')
        self.assertIsNone(unknown['user_id'])
        self.assertEqual(unknown['reason'], 'missing_reference')
        await self.receipt(manual['reference'], number=2)
        result = await self.get()
        self.assertEqual(result['summary']['credited_amount'], 20000)
        self.assertEqual(result['summary']['success'], 1)
        self.assertEqual(result['summary']['closed'], 1)

    async def test_reconciliation_is_visible_once_and_retains_audit(self):
        topup = await self.database.create_topup(1, 20000)
        await self.receipt('BOT99999999A1')
        issue = (await self.get())['items'][0]
        await resolve_issue(
            self.database,
            self.configuration,
            issue['payment']['id'],
            999,
            'credit',
            topup['reference'],
            'Checked bank statement',
        )
        result = await self.get(status='success')
        self.assertEqual(result['total'], 1)
        row = result['items'][0]
        self.assertEqual(row['source'], 'reconciliation')
        self.assertEqual(row['reference'], topup['reference'])
        self.assertEqual(row['payment']['reference'], 'BOT99999999A1')
        self.assertEqual(row['payment']['note'], 'Checked bank statement')
        self.assertEqual((await self.get())['summary']['total'], 1)

    async def test_search_is_accent_insensitive_parameterized_and_paginated(self):
        for index in range(25):
            await self.database.create_topup(1, 10000 + index)
            async with self.database.connect() as connection:
                await connection.execute("UPDATE topups SET status='expired'")
                await connection.commit()
        first = await self.get(q='nguyen dang')
        second = await self.get(q='NGUYỄN ĐĂNG', offset=20)
        self.assertEqual(first['total'], 25)
        self.assertTrue(first['has_more'])
        self.assertEqual(len(second['items']), 5)
        self.assertFalse(second['has_more'])
        self.assertFalse(
            {row['id'] for row in first['items']} & {row['id'] for row in second['items']}
        )
        self.assertEqual((await self.get(q="' OR 1=1 --"))['total'], 0)
        self.assertEqual((await self.get(q='%'))['total'], 0)
        self.assertEqual((await self.get(q=first['items'][0]['reference']))['total'], 1)

    async def test_selected_page_sizes_return_complete_non_overlapping_pages(self):
        async with self.database.connect() as connection:
            await connection.executemany(
                """INSERT INTO topups(reference, user_id, amount, status, created_at, expires_at)
                VALUES(?, 1, 10000, 'expired', ?, ?)""",
                [(f'NAP{index:06d}', 1000 + index, 1300 + index) for index in range(205)],
            )
            await connection.commit()
        for page_size in (20, 50, 100, 200):
            with self.subTest(page_size=page_size):
                first_page = await self.get(limit=page_size)
                second_page = await self.get(limit=page_size, offset=page_size)
                self.assertEqual(first_page['total'], 205)
                self.assertEqual(len(first_page['items']), page_size)
                self.assertTrue(first_page['has_more'])
                self.assertEqual(len(second_page['items']), min(page_size, 205 - page_size))
                self.assertEqual(second_page['has_more'], page_size * 2 < 205)
                self.assertFalse(
                    {item['id'] for item in first_page['items']}
                    & {item['id'] for item in second_page['items']}
                )

    async def test_dismissed_receipt_and_webhook_retries_do_not_create_duplicate_entries(self):
        topup = await self.database.create_topup(1, 20000)
        transaction = await self.receipt(topup['reference'], 25000)
        issue = (await self.get())['items'][0]
        await resolve_issue(
            self.database,
            self.configuration,
            issue['payment']['id'],
            999,
            'dismiss',
            '',
            'Closed after verification',
        )
        await self.database.apply_pay2s_transactions([transaction], '123', 'ACB')
        result = await self.get()
        self.assertEqual(result['summary']['total'], 1)
        self.assertEqual(result['items'][0]['status'], 'closed')
        self.assertEqual(result['summary']['credited_amount'], 0)

    async def test_legacy_receipts_gain_reference_before_indexes_are_created(self):
        topup = await self.database.create_topup(1, 20000)
        await self.receipt(topup['reference'], 25000)
        async with self.database.connect() as connection:
            await connection.execute('DROP INDEX idx_pay2s_reference')
            await connection.execute('ALTER TABLE pay2s_transactions DROP COLUMN reference')
            await connection.commit()
        await self.database.initialize()
        result = await self.get(status='review')
        self.assertEqual(result['total'], 1)
        self.assertEqual(result['items'][0]['reference'], topup['reference'])

    async def test_outgoing_transfers_are_excluded_and_wrong_destination_does_not_hide_pending_request(
        self,
    ):
        topup = await self.database.create_topup(1, 20000)
        for number, direction, account in ((1, 'OUT', '123'), (2, 'IN', 'OTHER')):
            transaction = Pay2STransaction(
                id=f'IGNORED-{number}',
                gateway='ACB',
                transactionNumber=f'IGNORED-{number}',
                accountNumber=account,
                content=topup['reference'],
                transferType=direction,
                transferAmount=20000,
            )
            await self.database.apply_pay2s_transactions([transaction], '123', 'ACB')
        result = await self.get()
        self.assertEqual(result['summary']['total'], 2)
        self.assertEqual(result['summary']['pending'], 1)
        self.assertEqual(result['summary']['closed'], 1)
        self.assertEqual(result['summary']['credited_amount'], 0)
