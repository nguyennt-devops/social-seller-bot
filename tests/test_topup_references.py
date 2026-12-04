import asyncio
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from app.core.errors import ShopError
from app.core.identifiers import make_topup_reference
from app.payments.pay2s_webhook import Pay2STransaction
from app.storage.database import Database


class ReferenceParsingTests(unittest.TestCase):
    def transaction(self, content='', payment_code=None):
        return Pay2STransaction(
            id='test',
            gateway='ACB',
            transactionNumber='bank-test',
            accountNumber='0012345',
            content=content,
            paymentCode=payment_code,
            transferType='IN',
            transferAmount=20000,
        )

    def test_generated_reference_has_bot_prefix_and_10_alphanumeric_suffix(self):
        for _ in range(50):
            value = make_topup_reference()
            self.assertRegex(value, r'^BOT[A-Z0-9]{10}$')
            suffix = value[3:]
            self.assertTrue(any(character.isdigit() for character in suffix))
            self.assertTrue(any(character.isalpha() for character in suffix))

    def test_reference_in_content_and_payment_code_is_normalized(self):
        code = 'BOTA1B2C3D4E5'
        for transaction in (
            self.transaction('CHUYEN TIEN ' + code),
            self.transaction(code.lower()),
            self.transaction(payment_code=code),
            self.transaction(code, code.lower()),
        ):
            self.assertEqual(transaction.topup_reference(), (code, None))
        self.assertEqual(self.transaction('NAP123').topup_reference(), (None, 'missing_reference'))

    def test_multiple_or_embedded_codes_do_not_match_a_topup(self):
        first, second = 'BOTA1B2C3D4E5', 'BOTH7J8K9L0M1'
        self.assertEqual(
            self.transaction(first + ' ' + second).topup_reference(), (None, 'ambiguous_reference')
        )
        self.assertEqual(
            self.transaction(first, second).topup_reference(), (None, 'ambiguous_reference')
        )
        for text in (
            first + '1',
            'X' + first,
            'A1B2C3D4E5F6G',
            'BOT1234567890',
            'BOTABCDEFGHIJ',
        ):
            self.assertEqual(self.transaction(text).topup_reference(), (None, 'missing_reference'))


class ReferenceDatabaseTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.database = Database(str(Path(self.temp.name) / 'shop.db'))
        await self.database.initialize()
        await self.database.ensure_user(1, None, 'Customer')

    async def asyncTearDown(self):
        self.temp.cleanup()

    async def test_concurrent_requests_reuse_code_and_restart_keeps_it(self):
        rows = await asyncio.gather(*(self.database.create_topup(1, 20000) for _ in range(6)))
        self.assertEqual(len({row['reference'] for row in rows}), 1)
        self.assertRegex(rows[0]['reference'], r'^BOT[A-Z0-9]{10}$')
        reopened = Database(self.database.path)
        await reopened.initialize()
        self.assertEqual((await reopened.create_topup(1, 20000))['reference'], rows[0]['reference'])

    async def test_reference_collisions_retry_and_do_not_duplicate_codes(self):
        first_code, second_code = 'BOTA1B2C3D4E5', 'BOTH7J8K9L0M1'
        with patch('app.storage.database.make_topup_reference', return_value=first_code):
            first = await self.database.create_topup(1, 20000)
        with patch(
            'app.storage.database.make_topup_reference', side_effect=[first_code, second_code]
        ):
            second = await self.database.create_topup(1, 30000)
        self.assertEqual(first['reference'], first_code)
        self.assertEqual(second['reference'], second_code)
        with (
            patch('app.storage.database.make_topup_reference', return_value=first_code),
            self.assertRaises(ShopError),
        ):
            await self.database.create_topup(1, 40000)
        self.assertEqual(len(await self.database.topups(1)), 2)

    async def test_legacy_nap_codes_are_not_auto_credited_and_new_codes_use_bot_prefix(self):
        pending = await self.database.create_topup(1, 20000)
        paid = await self.database.create_topup(1, 30000)
        paid_tx = Pay2STransaction(
            id='paid-bot',
            gateway='ACB',
            transactionNumber='bank-paid',
            accountNumber='0012345',
            transferType='IN',
            transferAmount=30000,
            content=paid['reference'],
        )
        await self.database.apply_pay2s_transactions([paid_tx], '0012345', 'ACB')
        self.assertEqual(
            await self.database.apply_pay2s_transactions([paid_tx], '0012345', 'ACB'), []
        )
        self.assertEqual((await self.database.user(1))['balance'], 30000)
        async with self.database.connect() as connection:
            await connection.execute('DROP INDEX idx_topups_reference')
            await connection.execute('ALTER TABLE topups DROP COLUMN reference')
            await connection.execute('DROP INDEX idx_pay2s_reference')
            await connection.execute('ALTER TABLE pay2s_transactions DROP COLUMN reference')
            await connection.commit()
        reopened = Database(self.database.path)
        await reopened.initialize()
        rows = {row['id']: row for row in await reopened.topups(1)}
        self.assertEqual(rows[pending['id']]['reference'], f'NAP{pending["id"]}')
        self.assertEqual(rows[paid['id']]['reference'], f'NAP{paid["id"]}')
        self.assertEqual((await reopened.user(1))['balance'], 30000)
        legacy_tx = paid_tx.model_copy(
            update={
                'id': 'pending-legacy',
                'transactionNumber': 'bank-pending',
                'content': f'NAP{pending["id"]}',
                'transferAmount': 20000,
            }
        )
        self.assertEqual(await reopened.apply_pay2s_transactions([legacy_tx], '0012345', 'ACB'), [])
        self.assertEqual((await reopened.user(1))['balance'], 30000)
        new = await reopened.create_topup(1, 40000)
        self.assertRegex(new['reference'], r'^BOT[A-Z0-9]{10}$')


if __name__ == '__main__':
    unittest.main()
