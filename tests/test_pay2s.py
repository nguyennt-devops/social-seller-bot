import asyncio
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import AsyncMock

import httpx

from app.api.app_factory import create_app
from app.core.config import Config
from app.core.errors import ShopError
from app.payments.pay2s_webhook import HOOK_PATH, parse_payload
from app.storage.database import Database


class Pay2STests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.database = Database(str(Path(self.temp.name) / 'shop.db'))
        await self.database.initialize()
        for user_id in (1, 2):
            await self.database.ensure_user(user_id, f'user{user_id}', f'Customer {user_id}')
        self.topup = await self.database.create_topup(1, 20000)
        self.configuration = Config(
            bot_token='123456:FAKE_TEST_TOKEN',
            admin_ids=frozenset({999}),
            database_path=self.database.path,
            pay2s_webhook_enabled=True,
            pay2s_webhook_token='private-pay2s-hook-token',
            pay2s_gateway='ACB',
            bank_name='ACB',
            bank_account='00123456789',
            bank_owner='SHOP OWNER',
        )
        self.notifier = AsyncMock()
        self.app = create_app(self.configuration, self.database, notify_topup=self.notifier)
        self.client = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=self.app), base_url='http://test'
        )
        self.headers = {'Authorization': 'Bearer ' + self.configuration.pay2s_webhook_token}

    async def asyncTearDown(self):
        await self.client.aclose()
        self.temp.cleanup()

    def transaction(self, **changes):
        return {
            'id': 10001,
            'gateway': 'ACB',
            'transactionDate': '2026-10-16 10:00:00',
            'transactionNumber': 'BANK-TXN-10001',
            'accountNumber': '00123456789',
            'content': f'CHUYEN TIEN {self.topup["reference"]}',
            'transferType': 'IN',
            'transferAmount': 20000,
            'checksum': 'pay2s-unique-10001',
            **changes,
        }

    async def post(self, transactions=None, **kwargs):
        return await self.client.post(
            HOOK_PATH,
            json={'transactions': transactions or [self.transaction()]},
            headers=self.headers,
            **kwargs,
        )

    async def receipt(self):
        async with self.database.connect() as connection:
            return await (
                await connection.execute(
                    'SELECT * FROM pay2s_transactions ORDER BY id DESC LIMIT 1'
                )
            ).fetchone()

    async def test_webhook_uses_saved_bank_and_preserves_previously_issued_account(self):
        await self.database.set_bank_settings(
            {
                'bank_name': 'MB Bank',
                'bank_account': '0099999',
                'bank_owner': 'NEW OWNER',
                'pay2s_gateway': 'MB',
                'bank_topups_enabled': 'true',
            },
            await self.database.payment_settings(self.configuration),
        )
        new = await self.database.create_topup(
            2,
            30000,
            bank_account='0099999',
            bank_gateway='MB',
        )
        response = await self.post(
            [
                self.transaction(),
                self.transaction(
                    id=10002,
                    transactionNumber='BANK-NEW-2',
                    checksum='new-bank-2',
                    accountNumber='0099999',
                    gateway='MB',
                    transferAmount=30000,
                    content=new['reference'],
                ),
            ]
        )
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual((await self.database.user(1))['balance'], 20000)
        self.assertEqual((await self.database.user(2))['balance'], 30000)
        await self.post()
        self.assertEqual((await self.database.user(1))['balance'], 20000)

    async def test_wrong_account_does_not_credit_a_saved_bank_request(self):
        new = await self.database.create_topup(2, 30000, bank_account='0099999', bank_gateway='MB')
        response = await self.post(
            [
                self.transaction(
                    accountNumber='00123456789',
                    gateway='ACB',
                    transferAmount=30000,
                    content=new['reference'],
                )
            ]
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual((await self.database.user(2))['balance'], 0)
        self.assertEqual((await self.receipt())['reason'], 'wrong_destination')

    async def test_authenticated_incoming_transaction_credits_wallet_and_notifies_after_commit(
        self,
    ):
        async def verify_notification(user_id, amount, reference):
            self.assertEqual((user_id, amount, reference), (1, 20000, self.topup['reference']))
            self.assertEqual((await self.database.user(1))['balance'], 20000)
            self.assertEqual((await self.receipt())['status'], 'credited')

        self.notifier.side_effect = verify_notification
        response = await self.post()
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {'success': True})
        user = await self.database.user(1)
        self.assertEqual((user['balance'], user['total_topup']), (20000, 20000))
        self.assertEqual((await self.database.topups(1))[0]['status'], 'approved')
        self.assertIsNone((await self.database.topups(1))[0]['processed_by'])
        self.notifier.assert_awaited_once()

    async def test_missing_wrong_query_or_customer_key_cannot_authorize_webhook(self):
        customer_key = await self.database.get_or_create_api_key(1)
        for headers in (
            {},
            {'Authorization': 'Bearer wrong'},
            {'Authorization': 'Basic ' + self.configuration.pay2s_webhook_token},
            {'Authorization': 'Bearer ' + customer_key},
        ):
            response = await self.client.post(
                HOOK_PATH,
                json={'transactions': [self.transaction()]},
                headers=headers,
                params={'api_key': customer_key},
            )
            self.assertEqual((response.status_code, response.json()), (401, {'success': False}))
            self.assertNotIn(self.configuration.pay2s_webhook_token, response.text)
        self.assertEqual((await self.database.user(1))['balance'], 0)
        self.assertIsNone(await self.receipt())

    async def test_disabled_webhook_does_not_read_or_credit_payments(self):
        app = create_app(replace(self.configuration, pay2s_webhook_enabled=False), self.database)
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url='http://test'
        ) as client:
            response = await client.post(
                HOOK_PATH, json={'transactions': [self.transaction()]}, headers=self.headers
            )
        self.assertEqual((response.status_code, response.json()), (503, {'success': False}))
        self.assertEqual((await self.database.user(1))['balance'], 0)

    async def test_concurrent_retries_and_restart_credit_only_once(self):
        responses = await asyncio.gather(*(self.post() for _ in range(8)))
        self.assertEqual({response.status_code for response in responses}, {200})
        self.assertTrue(all(response.json() == {'success': True} for response in responses))
        self.assertEqual((await self.database.user(1))['balance'], 20000)
        self.notifier.assert_awaited_once()
        reopened = Database(self.database.path)
        await reopened.initialize()
        self.assertEqual(
            await reopened.apply_pay2s_transactions(
                parse_payload({'transactions': [self.transaction()]}).transactions,
                self.configuration.bank_account,
                self.configuration.pay2s_gateway,
            ),
            [],
        )
        self.assertEqual((await reopened.user(1))['balance'], 20000)

    async def test_checksum_or_bank_reference_duplicates_do_not_credit_twice(self):
        await self.post()
        for changes in (
            {'id': 20002, 'transactionNumber': 'DIFFERENT-ID-SAME-CHECKSUM'},
            {'id': 30003, 'checksum': 'new-checksum-same-bank-reference'},
        ):
            response = await self.post([self.transaction(**changes)])
            self.assertEqual(response.json(), {'success': True})
        self.assertEqual((await self.database.user(1))['balance'], 20000)
        self.notifier.assert_awaited_once()

    async def test_same_transaction_id_with_different_amount_or_reference_is_rejected(self):
        await self.post()
        for changes in (
            {'transferAmount': 30000},
            {'content': 'BOT99999999A1'},
            {'accountNumber': '999999'},
        ):
            response = await self.post([self.transaction(**changes)])
            self.assertEqual(response.status_code, 409)
            self.assertFalse(response.json()['success'])
        self.assertEqual((await self.database.user(1))['balance'], 20000)

    async def test_different_bank_transaction_for_same_topup_does_not_credit_twice(self):
        await self.post()
        response = await self.post(
            [
                self.transaction(
                    id=20002, transactionNumber='BANK-TXN-20002', checksum='checksum-20002'
                )
            ]
        )
        self.assertEqual(response.json(), {'success': True})
        self.assertEqual((await self.receipt())['status'], 'already_approved')
        self.assertEqual((await self.database.user(1))['balance'], 20000)

    async def test_outgoing_wrong_account_and_wrong_gateway_are_saved_without_credit(self):
        for index, changes in enumerate(
            ({'transferType': 'OUT'}, {'accountNumber': '999999'}, {'gateway': 'MB'}), 1
        ):
            transaction = self.transaction(
                id=index, transactionNumber=f'BANK-{index}', checksum=f'checksum-{index}', **changes
            )
            response = await self.post([transaction])
            self.assertEqual(response.json(), {'success': True})
            self.assertEqual((await self.receipt())['status'], 'ignored')
        self.assertEqual((await self.database.user(1))['balance'], 0)
        self.notifier.assert_not_awaited()

    async def test_amount_mismatch_is_saved_for_review_and_retry_still_does_not_credit(self):
        transaction = self.transaction(transferAmount=30000)
        for _ in range(2):
            response = await self.post([transaction])
            self.assertEqual(response.json(), {'success': True})
        self.assertEqual((await self.receipt())['reason'], 'amount_mismatch')
        self.assertEqual(len(await self.database.payment_issues()), 1)
        self.assertEqual((await self.database.user(1))['balance'], 0)
        self.assertEqual((await self.database.topups(1))[0]['status'], 'pending')

    async def test_unknown_or_ambiguous_reference_never_credits_anyone(self):
        for index, content in enumerate(
            (
                'some ordinary bank transfer',
                'BOT99999999A1',
                f'{self.topup["reference"]} BOT99999999A1',
                f'XN AP{self.topup["id"]}',
                f'{self.topup["reference"]}0',
                f'X{self.topup["reference"]}',
            ),
            1,
        ):
            response = await self.post(
                [
                    self.transaction(
                        id=index,
                        transactionNumber=f'BANK-{index}',
                        checksum=f'check-{index}',
                        content=content,
                    )
                ]
            )
            self.assertEqual(response.json(), {'success': True})
        self.assertEqual((await self.database.user(1))['balance'], 0)
        self.assertGreaterEqual(len(await self.database.payment_issues()), 2)

    async def test_optional_payment_code_and_direct_single_transaction_payload(self):
        transaction = self.transaction(
            content='BANK TRANSFER', paymentCode=f'{self.topup["reference"]}'
        )
        transaction.pop('checksum')
        transaction['extraData'] = {'remitterName': 'N/A', 'newProviderField': 'future'}
        response = await self.client.post(HOOK_PATH, json=transaction, headers=self.headers)
        self.assertEqual(response.json(), {'success': True})
        self.assertEqual((await self.database.user(1))['balance'], 20000)

    async def test_batch_credits_each_matching_user_and_ignores_outgoing(self):
        other = await self.database.create_topup(2, 30000)
        txs = [
            self.transaction(),
            self.transaction(
                id=20002,
                transactionNumber='BANK-2',
                checksum='check-2',
                content=f'{other["reference"]}',
                transferAmount=30000,
            ),
            self.transaction(
                id=30003, transactionNumber='BANK-3', checksum='check-3', transferType='OUT'
            ),
        ]
        response = await self.post(txs)
        self.assertEqual(response.json(), {'success': True})
        self.assertEqual((await self.database.user(1))['balance'], 20000)
        self.assertEqual((await self.database.user(2))['balance'], 30000)
        self.assertEqual(self.notifier.await_count, 2)

    async def test_batch_storage_failure_rolls_back_all_credits_before_ack(self):
        async with self.database.connect() as connection:
            await connection.execute("""CREATE TRIGGER fail_second_receipt BEFORE INSERT ON pay2s_transactions
                WHEN NEW.external_id='20002' BEGIN SELECT RAISE(ABORT, 'Simulated storage failure'); END""")
            await connection.commit()
        txs = [
            self.transaction(),
            self.transaction(id=20002, transactionNumber='BANK-2', checksum='check-2'),
        ]
        response = await self.post(txs)
        self.assertEqual((response.status_code, response.json()), (500, {'success': False}))
        self.assertIsNone(await self.receipt())
        self.assertEqual((await self.database.user(1))['balance'], 0)
        self.assertEqual((await self.database.topups(1))[0]['status'], 'pending')
        self.notifier.assert_not_awaited()

    async def test_manual_approval_race_and_rejected_requests_cannot_credit_twice(self):
        manual, webhook = await asyncio.gather(
            self.database.process_topup(self.topup['id'], 999, True),
            self.post(),
            return_exceptions=True,
        )
        self.assertEqual(webhook.status_code, 200)
        self.assertTrue(isinstance(manual, ShopError) or manual['amount'] == 20000)
        self.assertEqual((await self.database.user(1))['balance'], 20000)
        rejected = await self.database.create_topup(1, 30000)
        await self.database.process_topup(rejected['id'], 999, False)
        response = await self.post(
            [
                self.transaction(
                    id=20002,
                    transactionNumber='BANK-2',
                    checksum='check-2',
                    content=f'{rejected["reference"]}',
                    transferAmount=30000,
                )
            ]
        )
        self.assertEqual(response.json(), {'success': True})
        self.assertEqual((await self.receipt())['reason'], 'topup_rejected')
        self.assertEqual((await self.database.user(1))['balance'], 20000)

    async def test_invalid_payloads_never_acknowledge_success(self):
        for payload in (
            {},
            {'transactions': []},
            {'transactions': 'wrong'},
            {'transactions': [self.transaction(transferAmount=True)]},
            {'transactions': [self.transaction(transferAmount='20000')]},
            {'transactions': [self.transaction(transferAmount=-20000)]},
            {'transactions': [self.transaction(accountNumber=12345)]},
            {'transactions': [self.transaction(id=None)]},
        ):
            response = await self.client.post(HOOK_PATH, json=payload, headers=self.headers)
            self.assertEqual((response.status_code, response.json()), (400, {'success': False}))
        response = await self.client.post(HOOK_PATH, content=b'not json', headers=self.headers)
        self.assertEqual(response.status_code, 400)
        response = await self.client.post(
            HOOK_PATH, content=b'x' * (1024 * 1024 + 1), headers=self.headers
        )
        self.assertEqual(response.status_code, 413)
        self.assertEqual((await self.database.user(1))['balance'], 0)

    async def test_notification_failure_keeps_credit_and_acknowledges_retry(self):
        self.notifier.side_effect = RuntimeError('Simulated Telegram failure')
        response = await self.post()
        self.assertEqual(response.json(), {'success': True})
        again = await self.post()
        self.assertEqual(again.json(), {'success': True})
        self.assertEqual((await self.database.user(1))['balance'], 20000)
        self.notifier.assert_awaited_once()


if __name__ == '__main__':
    unittest.main()
