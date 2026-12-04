import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

from app.core.errors import ShopError
from app.core.identifiers import make_order_id
from app.inventory.models import InventoryAccount
from app.storage.database import Database


class OrderIdFormatTests(unittest.TestCase):
    def test_day_changes_at_midnight_in_vietnam(self):
        before = int(datetime(2026, 9, 28, 16, 59, 59, tzinfo=timezone.utc).timestamp())
        midnight = before + 1
        self.assertRegex(make_order_id(before), r'^ORD-20260928-[A-Z0-9]{4}$')
        code = make_order_id(midnight)
        self.assertRegex(code, r'^ORD-20260929-[A-Z0-9]{4}$')
        suffix = code.rsplit('-', 1)[1]
        self.assertTrue(any(character.isalpha() for character in suffix))
        self.assertTrue(any(character.isdigit() for character in suffix))


class OrderIdDatabaseTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.database = Database(str(Path(self.temp.name) / 'shop.db'))
        await self.database.initialize()
        for user_id in (1, 2):
            await self.database.ensure_user(user_id, None, f'Customer {user_id}')
        topup = await self.database.create_topup(1, 20000)
        await self.database.process_topup(topup['id'], 999, True)
        self.product_id = await self.database.add_product('Mail', '', 120)
        await self.database.add_inventory(
            self.product_id,
            [InventoryAccount(username=f'user{index}', password='pw') for index in range(3)],
        )

    async def asyncTearDown(self):
        self.temp.cleanup()

    async def quote(self):
        return await self.database.create_quote(1, self.product_id, 1)

    async def test_collision_generates_another_code_without_extra_debit(self):
        first_quote, second_quote = await self.quote(), await self.quote()
        with patch('app.storage.database.make_order_id', return_value='ORD-20260928-63AB'):
            first = await self.database.checkout(1, first_quote['token'])
        with patch(
            'app.storage.database.make_order_id',
            side_effect=['ORD-20260928-63AB', 'ORD-20260928-Z9Y8'],
        ):
            second = await self.database.checkout(1, second_quote['token'])
        self.assertNotEqual(first['order_id'], second['order_id'])
        self.assertEqual(second['order_id'], 'ORD-20260928-Z9Y8')
        self.assertEqual((await self.database.user(1))['balance'], 19760)
        self.assertEqual((await self.database.product(self.product_id))['stock'], 1)
        self.assertEqual(
            (await self.database.checkout(1, second_quote['token']))['order_id'], second['order_id']
        )

    async def test_exhausted_attempts_roll_back_purchase(self):
        first_quote, second_quote = await self.quote(), await self.quote()
        with patch('app.storage.database.make_order_id', return_value='ORD-20260928-63AB'):
            await self.database.checkout(1, first_quote['token'])
            with self.assertRaises(ShopError) as ctx:
                await self.database.checkout(1, second_quote['token'])
        self.assertEqual(ctx.exception.code, 'order_id_unavailable')
        self.assertEqual((await self.database.user(1))['balance'], 19880)
        self.assertEqual((await self.database.product(self.product_id))['stock'], 2)
        self.assertEqual(len(await self.database.history(1)), 1)

    async def test_old_orders_gain_stable_codes_without_changing_links_or_money(self):
        quote = await self.quote()
        original = await self.database.checkout(1, quote['token'])
        created = int(datetime(2026, 9, 28, 18, tzinfo=timezone.utc).timestamp())
        async with self.database.connect() as connection:
            await connection.execute('DROP INDEX idx_orders_order_id')
            await connection.execute('ALTER TABLE orders DROP COLUMN order_id')
            await connection.execute(
                'UPDATE orders SET created_at=? WHERE id=?', (created, original['id'])
            )
            await connection.commit()
        reopened = Database(self.database.path)
        await reopened.initialize()
        migrated, accounts = await reopened.order(original['id'], 1)
        code = migrated['order_id']
        self.assertRegex(code, r'^ORD-20260929-[A-Z0-9]{4}$')
        self.assertEqual(len(accounts), 1)
        self.assertEqual(migrated['id'], original['id'])
        await reopened.initialize()
        by_code, copied = await reopened.order(code, 1)
        self.assertEqual(by_code['id'], original['id'])
        self.assertEqual(tuple(copied[0]), tuple(accounts[0]))
        self.assertEqual((await reopened.checkout(1, quote['token']))['order_id'], code)
        self.assertEqual((await reopened.user(1))['balance'], 19880)
        with self.assertRaises(ShopError):
            await reopened.order(code, 2)

    async def test_rename_legacy_column_preserves_existing_ord_identifier(self):
        quote = await self.quote()
        original = await self.database.checkout(1, quote['token'])
        identifier = original['order_id']
        async with self.database.connect() as connection:
            await connection.execute('DROP INDEX idx_orders_order_id')
            await connection.execute('ALTER TABLE orders RENAME COLUMN order_id TO order_code')
            await connection.execute('CREATE UNIQUE INDEX idx_orders_code ON orders(order_code)')
            await connection.commit()
        reopened = Database(self.database.path)
        await reopened.initialize()
        await reopened.initialize()
        order, accounts = await reopened.order(identifier, 1)
        self.assertEqual(order['order_id'], identifier)
        self.assertEqual(order['id'], original['id'])
        self.assertEqual(len(accounts), 1)
        self.assertEqual((await reopened.checkout(1, quote['token']))['order_id'], identifier)
        self.assertEqual((await reopened.user(1))['balance'], 19880)
        async with reopened.connect() as connection:
            columns = {
                row['name']
                for row in await (await connection.execute('PRAGMA table_info(orders)')).fetchall()
            }
            self.assertIn('order_id', columns)
            self.assertNotIn('order_code', columns)
            indexes = {
                row['name']
                for row in await (await connection.execute('PRAGMA index_list(orders)')).fetchall()
            }
            self.assertIn('idx_orders_order_id', indexes)
            self.assertNotIn('idx_orders_code', indexes)
            self.assertEqual(
                list(await (await connection.execute('PRAGMA foreign_key_check')).fetchall()), []
            )


if __name__ == '__main__':
    unittest.main()
