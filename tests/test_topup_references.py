import asyncio
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from app.errors import ShopError
from app.identifiers import make_topup_reference
from app.payments.pay2s import Pay2STransaction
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

    def test_generated_reference_is_13_uppercase_letters_and_digits(self):
        for _ in range(50):
            value = make_topup_reference()
            self.assertRegex(value, r'^[A-Z0-9]{13}$')
            self.assertTrue(any(character.isdigit() for character in value))
            self.assertTrue(any(character.isalpha() for character in value))

    def test_reference_in_content_and_payment_code_is_normalized(self):
        code = 'A1B2C3D4E5F6G'
        for transaction in (
            self.transaction('CHUYEN TIEN ' + code),
            self.transaction(code.lower()),
            self.transaction(payment_code=code),
            self.transaction(code, code.lower()),
        ):
            self.assertEqual(transaction.topup_reference(), (code, None))
        self.assertEqual(self.transaction('NAP123').topup_reference(), ('NAP123', None))

    def test_multiple_or_embedded_codes_do_not_match_a_topup(self):
        first, second = 'A1B2C3D4E5F6G', 'H7J8K9L0M1N2P'
        self.assertEqual(
            self.transaction(first + ' ' + second).topup_reference(), (None, 'ambiguous_reference')
        )
        self.assertEqual(
            self.transaction(first, second).topup_reference(), (None, 'ambiguous_reference')
        )
        for text in (first + '1', 'X' + first, '1234567890123', 'ABCDEFGHIJKLM'):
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
        self.assertRegex(rows[0]['reference'], r'^[A-Z0-9]{13}$')
        reopened = Database(self.database.path)
        await reopened.initialize()
        self.assertEqual((await reopened.create_topup(1, 20000))['reference'], rows[0]['reference'])

    async def test_reference_collisions_retry_and_do_not_duplicate_codes(self):
        first_code, second_code = 'A1B2C3D4E5F6G', 'H7J8K9L0M1N2P'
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

    async def test_legacy_pending_codes_and_paid_receipts_survive_migration_and_retry(self):
        pending = await self.database.create_topup(1, 20000)
        paid = await self.database.create_topup(1, 30000)
        async with self.database.connect() as connection:
            await connection.execute(
                'UPDATE topups SET reference=? WHERE id=?', (f'NAP{paid["id"]}', paid['id'])
            )
            await connection.commit()
        transaction = Pay2STransaction(
            id='paid-legacy',
            gateway='ACB',
            transactionNumber='bank-paid',
            accountNumber='0012345',
            transferType='IN',
            transferAmount=30000,
            content=f'NAP{paid["id"]}',
        )
        await self.database.apply_pay2s_transactions([transaction], '0012345', 'ACB')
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
        self.assertEqual(
            await reopened.apply_pay2s_transactions([transaction], '0012345', 'ACB'), []
        )
        self.assertEqual((await reopened.user(1))['balance'], 30000)
        pending_tx = transaction.model_copy(
            update={
                'id': 'pending-legacy',
                'transactionNumber': 'bank-pending',
                'content': f'NAP{pending["id"]}',
                'transferAmount': 20000,
            }
        )
        await reopened.apply_pay2s_transactions([pending_tx], '0012345', 'ACB')
        self.assertEqual((await reopened.user(1))['balance'], 50000)
        new = await reopened.create_topup(1, 40000)
        self.assertRegex(new['reference'], r'^[A-Z0-9]{13}$')


if __name__ == '__main__':
    unittest.main()
