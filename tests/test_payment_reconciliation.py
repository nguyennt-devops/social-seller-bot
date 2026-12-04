import asyncio
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock

import httpx

from app.api.app_factory import create_app
from app.core.config import Config
from app.payments.pay2s_webhook import Pay2STransaction
from app.storage.database import Database
from app.storage.reconciliation_repo import resolve_issue


class PaymentReconciliationTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.database = Database(str(Path(self.temp.name) / 'test.db'))
        await self.database.initialize()
        for user_id in (1, 2, 999):
            await self.database.ensure_user(user_id, f'user{user_id}', f'Customer {user_id}')
        self.configuration = Config(
            bot_token='123456:TEST',
            admin_ids=frozenset({999}),
            bank_account='123456789',
            pay2s_gateway='ACB',
        )
        self.auth = {'Authorization': 'Bearer ' + await self.database.get_or_create_api_key(999)}
        self.notify = AsyncMock()
        self.client = httpx.AsyncClient(
            transport=httpx.ASGITransport(
                create_app(self.configuration, self.database, notify_topup_decision=self.notify)
            ),
            base_url='http://test',
        )
        self.topup = await self.database.create_topup(1, 20000)

    async def asyncTearDown(self):
        await self.client.aclose()
        self.temp.cleanup()

    async def test_bank_change_preserves_reconciliation_for_an_issued_request(self):
        await self.database.set_bank_settings(
            {
                'bank_name': 'MB',
                'bank_account': '0099999',
                'bank_owner': 'NEW OWNER',
                'pay2s_gateway': 'MB',
                'bank_topups_enabled': 'true',
            },
            await self.database.payment_settings(self.configuration),
        )
        async with self.database.connect() as connection:
            await connection.execute(
                'UPDATE topups SET expires_at=1 WHERE id=?', (self.topup['id'],)
            )
            await connection.commit()
        receipt, _ = await self.receipt(content=self.topup['reference'])
        self.assertEqual(receipt['reason'], 'topup_expired')
        await resolve_issue(
            self.database,
            self.configuration,
            receipt['id'],
            999,
            'credit',
            self.topup['reference'],
            'Verified payment to the original receiving account',
        )
        self.assertEqual((await self.database.user(1))['balance'], 20000)

    async def receipt(self, *, content='NO MATCH', amount=20000, number=1):
        transaction = Pay2STransaction(
            id=f'TEST-{number}',
            gateway='ACB',
            transactionNumber=f'BANK-{number}',
            accountNumber='123456789',
            content=content,
            transferType='IN',
            transferAmount=amount,
        )
        await self.database.apply_pay2s_transactions([transaction], '123456789', 'ACB')
        async with self.database.connect() as connection:
            row = await (
                await connection.execute(
                    'SELECT * FROM pay2s_transactions WHERE external_id=?', (transaction.id,)
                )
            ).fetchone()
        return row, transaction

    async def resolve(self, issue_id, **changes):
        return await self.client.post(
            f'/api/admin/payment-issues/{issue_id}/resolve',
            headers=self.auth,
            json={
                'action': 'credit',
                'reference': self.topup['reference'],
                'note': 'Checked bank statement and customer.',
                **changes,
            },
        )

    async def test_missing_reference_is_visible_and_credit_is_atomic_with_audit_and_notification(
        self,
    ):
        receipt, transaction = await self.receipt()
        items = (await self.client.get('/api/admin/payment-issues', headers=self.auth)).json()[
            'items'
        ]
        self.assertEqual(items[0]['reason'], 'missing_reference')
        self.assertEqual(items[0]['content'], transaction.content)
        self.assertEqual(
            (await self.client.get('/api/admin/overview', headers=self.auth)).json()['stats'][
                'payment_issues'
            ],
            1,
        )
        preview = await self.client.get(
            f'/api/admin/payment-issues/{receipt["id"]}/target',
            params={'reference': self.topup['reference'].lower()},
            headers=self.auth,
        )
        self.assertEqual(preview.json()['user_id'], 1)
        responses = await asyncio.gather(self.resolve(receipt['id']), self.resolve(receipt['id']))
        self.assertEqual(sorted(response.status_code for response in responses), [200, 409])
        self.assertEqual((await self.database.user(1))['balance'], 20000)
        self.notify.assert_awaited_once_with(1, 20000, self.topup['reference'], True)
        self.assertEqual(
            (await self.client.get('/api/admin/payment-issues', headers=self.auth)).json()['items'],
            [],
        )
        history = (
            await self.client.get('/api/admin/payment-issues?resolved=true', headers=self.auth)
        ).json()['items']
        self.assertEqual(history[0]['resolution'], 'credit')
        self.assertEqual(history[0]['reason'], 'missing_reference')
        self.assertEqual(history[0]['admin_id'], 999)
        self.assertEqual(history[0]['resolved_reference'], self.topup['reference'])
        self.assertIsNotNone(history[0]['resolved_at'])
        self.assertEqual(
            await self.database.apply_pay2s_transactions([transaction], '123456789', 'ACB'), []
        )
        self.assertEqual((await self.database.user(1))['balance'], 20000)

    async def test_expired_and_rejected_requests_can_be_reconciled(self):
        for index, status in enumerate(('expired', 'rejected'), start=1):
            topup = self.topup if index == 1 else await self.database.create_topup(2, 20000)
            async with self.database.connect() as connection:
                await connection.execute(
                    'UPDATE topups SET status=? WHERE id=?', (status, topup['id'])
                )
                await connection.commit()
            receipt, _ = await self.receipt(content=topup['reference'], number=index)
            response = await self.resolve(receipt['id'], reference=topup['reference'])
            self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual((await self.database.user(1))['balance'], 20000)
        self.assertEqual((await self.database.user(2))['balance'], 20000)

    async def test_wrong_amount_reference_and_already_credited_are_rejected_without_mutation(self):
        receipt, _ = await self.receipt(amount=25000)
        self.assertEqual((await self.resolve(receipt['id'])).status_code, 409)
        self.assertEqual((await self.resolve(receipt['id'], reference='UNKNOWN')).status_code, 404)
        await self.database.process_topup(self.topup['id'], 999, True)
        other, _ = await self.receipt(number=2)
        self.assertEqual((await self.resolve(other['id'])).status_code, 409)
        self.assertEqual((await self.database.user(1))['balance'], 20000)
        self.assertEqual(
            len(
                (await self.client.get('/api/admin/payment-issues', headers=self.auth)).json()[
                    'items'
                ]
            ),
            2,
        )
        self.assertEqual(
            (
                await self.client.get('/api/admin/payment-issues?resolved=true', headers=self.auth)
            ).json()['items'],
            [],
        )

    async def test_dismiss_preserves_wallet_and_original_reason_and_webhook_retry(self):
        receipt, transaction = await self.receipt(content='BOT99999999A1')
        response = await self.resolve(receipt['id'], action='dismiss', reference='')
        self.assertEqual(response.status_code, 200)
        self.assertEqual((await self.resolve(receipt['id'], action='dismiss')).status_code, 409)
        self.assertEqual((await self.database.user(1))['balance'], 0)
        self.notify.assert_not_awaited()
        self.assertEqual(
            await self.database.apply_pay2s_transactions([transaction], '123456789', 'ACB'), []
        )
        history = (
            await self.client.get('/api/admin/payment-issues?resolved=true', headers=self.auth)
        ).json()['items']
        self.assertEqual(history[0]['resolution'], 'dismiss')
        self.assertEqual(history[0]['reason'], 'topup_not_found')

    async def test_competing_receipts_for_one_topup_credit_only_once(self):
        first_receipt, _ = await self.receipt(number=1)
        second_receipt, _ = await self.receipt(number=2)
        results = await asyncio.gather(
            self.resolve(first_receipt['id']), self.resolve(second_receipt['id'])
        )
        self.assertEqual(sorted(response.status_code for response in results), [200, 409])
        self.assertEqual((await self.database.user(1))['total_topup'], 20000)

    async def test_webhook_and_admin_race_credit_only_once(self):
        receipt, _ = await self.receipt()
        matched = Pay2STransaction(
            id='AUTO',
            gateway='ACB',
            transactionNumber='AUTO',
            accountNumber='123456789',
            content=self.topup['reference'],
            transferType='IN',
            transferAmount=20000,
        )
        await asyncio.gather(
            self.resolve(receipt['id']),
            self.database.apply_pay2s_transactions([matched], '123456789', 'ACB'),
        )
        self.assertEqual((await self.database.user(1))['balance'], 20000)

    async def test_resolution_requires_admin_csrf_and_a_note(self):
        receipt, _ = await self.receipt()
        path = f'/api/admin/payment-issues/{receipt["id"]}'
        body = {'action': 'dismiss', 'note': 'Checked bank'}
        self.assertEqual((await self.client.post(path + '/resolve', json=body)).status_code, 401)
        customer = await self.database.get_or_create_api_key(1)
        self.assertEqual(
            (
                await self.client.post(
                    path + '/resolve', json=body, headers={'Authorization': f'Bearer {customer}'}
                )
            ).status_code,
            403,
        )
        self.assertEqual((await self.client.get(path + '/target?reference=test')).status_code, 401)
        self.assertEqual((await self.resolve(receipt['id'], note='  ')).status_code, 422)
        self.assertEqual((await self.resolve(receipt['id'], action='invalid')).status_code, 422)
        await self.client.post('/api/admin/auth/verify', headers=self.auth)
        self.assertEqual((await self.client.post(path + '/resolve', json=body)).status_code, 403)

    async def test_invalid_destination_cannot_credit_and_audit_survives_reinit(self):
        receipt, _ = await self.receipt()
        async with self.database.connect() as connection:
            await connection.execute(
                'UPDATE pay2s_transactions SET account_number=? WHERE id=?',
                ('OTHER', receipt['id']),
            )
            await connection.commit()
        self.assertEqual((await self.resolve(receipt['id'])).status_code, 409)
        self.assertEqual((await self.database.user(1))['balance'], 0)
        self.assertEqual((await self.resolve(receipt['id'], action='dismiss')).status_code, 200)
        await self.database.initialize()
        self.assertEqual(len(await self.database.payment_issues(resolved=True)), 1)

    async def test_amount_mismatch_can_link_a_matching_request_without_breaking_webhook_retries(
        self,
    ):
        receipt, transaction = await self.receipt(content=self.topup['reference'], amount=25000)
        matching = await self.database.create_topup(1, 25000)
        result = await self.resolve(receipt['id'], reference=matching['reference'])
        self.assertEqual(result.status_code, 200, result.text)
        self.assertEqual((await self.database.user(1))['balance'], 25000)
        self.assertEqual(
            await self.database.apply_pay2s_transactions([transaction], '123456789', 'ACB'), []
        )
        history = (await self.database.payment_issues(resolved=True))[0]
        self.assertEqual(history['reference'], self.topup['reference'])
        self.assertEqual(history['resolved_reference'], matching['reference'])
        self.assertEqual(history['reason'], 'amount_mismatch')

    async def test_audit_failure_rolls_back_wallet_receipt_and_topup_together(self):
        receipt, _ = await self.receipt()
        async with self.database.connect() as connection:
            await connection.execute("""CREATE TRIGGER fail_audit BEFORE INSERT ON payment_issue_resolutions
                BEGIN SELECT RAISE(ABORT, 'test failure'); END""")
            await connection.commit()
        with self.assertRaises(sqlite3.IntegrityError):
            await resolve_issue(
                self.database,
                self.configuration,
                receipt['id'],
                999,
                'credit',
                self.topup['reference'],
                'Verified bank',
            )
        self.assertEqual((await self.database.user(1))['balance'], 0)
        self.assertEqual((await self.database.topups(user_id=1))[0]['status'], 'pending')
        self.assertEqual(len(await self.database.payment_issues()), 1)
        self.assertEqual(await self.database.payment_issues(resolved=True), [])
