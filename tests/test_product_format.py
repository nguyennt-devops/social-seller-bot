import tempfile
import unittest
from pathlib import Path

from app.core.errors import ShopError
from app.inventory.formats import (
    DEFAULT_PRODUCT_FORMAT,
    ProductFormatError,
    format_fields,
    normalize_format,
    render_accounts,
)
from app.inventory.models import InventoryAccount
from app.storage.database import Database

HOTMAIL_FORMAT = 'Email|Password|RefreshToken|ClientId|EmailRecovery|PasswordRecovery'


class FormatTests(unittest.TestCase):
    def test_txt_uses_selected_columns_in_requested_order_without_header(self):
        account = dict(
            zip(
                (
                    'username',
                    'password',
                    'two_fa',
                    'email',
                    'email_password',
                    'refresh_token',
                    'client_id',
                    'email_recovery',
                    'recovery_password',
                ),
                (
                    'login',
                    ' pass,word ',
                    '001234',
                    'mail@example.com',
                    'different-mail-pw',
                    'refresh',
                    'client',
                    'recovery@example.com',
                    'recovery-pw',
                ),
            )
        )
        self.assertEqual(
            render_accounts(HOTMAIL_FORMAT, [account]),
            b'mail@example.com| pass,word |refresh|client|recovery@example.com|recovery-pw\n',
        )

    def test_aliases_and_empty_fields_preserve_column_positions(self):
        self.assertEqual(
            normalize_format(' email | password | refresh_token | client_id '),
            'email|password|refresh_token|client_id',
        )
        self.assertEqual(format_fields('ID|PASS|2FA'), ('username', 'password', 'two_fa'))
        self.assertEqual(
            render_accounts(
                'Email|Password|RefreshToken|ClientId',
                [
                    {
                        'email': 'mail@example.com',
                        'password': '',
                        'refresh_token': 'token',
                        'client_id': '',
                    }
                ],
            ),
            b'mail@example.com||token|\n',
        )

    def test_invalid_formats_and_ambiguous_rows_are_rejected(self):
        for value in ('', 'Email|', 'Email|Unknown', 'Password|Pass'):
            with self.subTest(value=value), self.assertRaises(ProductFormatError):
                format_fields(value)
        with self.assertRaises(ProductFormatError) as ctx:
            render_accounts(
                'Email|Password', [{'email': 'test@example.com', 'password': 'SECRET|VALUE'}]
            )
        self.assertNotIn('SECRET', str(ctx.exception))

    def test_null_recovery_password_exports_as_empty_last_column(self):
        account = {
            'email': 'mail@example.com',
            'password': 'pw',
            'refresh_token': 'token',
            'client_id': 'client',
            'email_recovery': 'recovery@example.com',
            'recovery_password': None,
        }
        self.assertEqual(
            render_accounts(HOTMAIL_FORMAT, [account]),
            b'mail@example.com|pw|token|client|recovery@example.com|\n',
        )


class FormatDatabaseTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.database = Database(str(Path(self.temp.name) / 'shop.db'))
        await self.database.initialize()
        await self.database.ensure_user(1, None, 'Customer')
        topup = await self.database.create_topup(1, 20000)
        await self.database.process_topup(topup['id'], 999, True)
        self.product_id = await self.database.add_product(
            'Hotmail', 'Format: ' + HOTMAIL_FORMAT, 150, format=HOTMAIL_FORMAT
        )

    async def asyncTearDown(self):
        self.temp.cleanup()

    async def test_order_keeps_original_format_after_product_changes_and_restart(self):
        await self.database.add_inventory(
            self.product_id, [InventoryAccount(email='test@example.com', password='pw')]
        )
        quote = await self.database.create_quote(1, self.product_id, 1)
        bought = await self.database.checkout(1, quote['token'])
        await self.database.set_product(self.product_id, format='Email|Password')
        reopened = Database(self.database.path)
        await reopened.initialize()
        order, accounts = await reopened.order(bought['order_id'], 1)
        self.assertEqual(order['format'], HOTMAIL_FORMAT)
        self.assertEqual((await reopened.product(self.product_id))['format'], 'Email|Password')
        self.assertEqual(
            render_accounts(order['format'], [dict(item) for item in accounts]),
            b'test@example.com|pw||||\n',
        )
        self.assertEqual((await reopened.checkout(1, quote['token']))['format'], HOTMAIL_FORMAT)

    async def test_null_recovery_password_survives_import_purchase_and_restart(self):
        await self.database.add_inventory(
            self.product_id,
            [InventoryAccount(email='test@example.com', password='pw', recovery_password=None)],
        )
        quote = await self.database.create_quote(1, self.product_id, 1)
        order = await self.database.checkout(1, quote['token'])
        reopened = Database(self.database.path)
        await reopened.initialize()
        saved, accounts = await reopened.order(order['order_id'], 1)
        self.assertIsNone(accounts[0]['recovery_password'])
        self.assertEqual(
            render_accounts(saved['format'], [dict(item) for item in accounts]),
            b'test@example.com|pw||||\n',
        )

    async def test_bad_inventory_is_not_charged_and_bad_format_is_not_saved(self):
        with self.assertRaises(ShopError):
            await self.database.set_product(self.product_id, format='Email|InvalidField')
        self.assertEqual((await self.database.product(self.product_id))['format'], HOTMAIL_FORMAT)
        with self.assertRaises(ShopError):
            await self.database.add_inventory(
                self.product_id, [InventoryAccount(email='test@example.com', password='bad|pw')]
            )
        self.assertEqual((await self.database.product(self.product_id))['stock'], 0)
        await self.database.add_inventory(
            self.product_id, [InventoryAccount(email='test@example.com', password='pw')]
        )
        async with self.database.connect() as connection:
            await connection.execute(
                "UPDATE inventory SET password='bad|pw' WHERE product_id=?", (self.product_id,)
            )
            await connection.commit()
        quote = await self.database.create_quote(1, self.product_id, 1)
        with self.assertRaises(ShopError) as ctx:
            await self.database.checkout(1, quote['token'])
        self.assertEqual(ctx.exception.code, 'invalid_inventory')
        self.assertEqual((await self.database.user(1))['balance'], 20000)
        self.assertEqual((await self.database.product(self.product_id))['stock'], 1)
        self.assertEqual(await self.database.history(1), [])

    async def test_old_product_and_order_schema_get_default_format(self):
        await self.database.add_inventory(
            self.product_id, [InventoryAccount(email='old@example.com', password='pw')]
        )
        quote = await self.database.create_quote(1, self.product_id, 1)
        original = await self.database.checkout(1, quote['token'])
        async with self.database.connect() as connection:
            await connection.execute('ALTER TABLE products DROP COLUMN format')
            await connection.execute('ALTER TABLE orders DROP COLUMN format')
            await connection.commit()
        reopened = Database(self.database.path)
        await reopened.initialize()
        self.assertEqual(
            (await reopened.product(self.product_id))['format'], DEFAULT_PRODUCT_FORMAT
        )
        order, accounts = await reopened.order(original['order_id'], 1)
        self.assertEqual(order['format'], DEFAULT_PRODUCT_FORMAT)
        self.assertEqual(len(accounts), 1)
        self.assertEqual((await reopened.user(1))['balance'], 19850)


if __name__ == '__main__':
    unittest.main()
