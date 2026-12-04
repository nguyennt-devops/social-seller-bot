import asyncio
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from app.core.errors import ShopError
from app.inventory.models import INVENTORY_FIELDS, InventoryAccount
from app.storage.database import Database


class DatabaseTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.database = Database(str(Path(self.temp.name) / 'shop.db'))
        await self.database.initialize()
        for user_id in (1, 2):
            await self.database.ensure_user(user_id, f'user{user_id}', f'Customer {user_id}')
        self.product_id = await self.database.add_product('Mail', 'Test description', 120)

    async def asyncTearDown(self):
        self.temp.cleanup()

    async def fund(self, user_id=1, amount=20000):
        topup = await self.database.create_topup(user_id, amount)
        await self.database.process_topup(topup['id'], 999, True)

    async def stock(self, count=3):
        return await self.database.add_inventory(
            self.product_id,
            [
                InventoryAccount(
                    username=f'mail{index}@example.com',
                    password=f'pw{index}',
                    two_fa=f'2fa{index}',
                    email=f'mail{index}@example.com',
                    email_password=f'epw{index}',
                    refresh_token=f'refresh{index}',
                    client_id=f'client{index}',
                    email_recovery=f'recovery{index}@example.com',
                    recovery_password=f'rpw{index}',
                )
                for index in range(count)
            ],
        )

    async def test_purchase_preserves_items_and_totals(self):
        await self.fund()
        await self.stock()
        quote = await self.database.create_quote(1, self.product_id, 2)
        order = await self.database.checkout(1, quote['token'])
        saved, items = await self.database.order(order['id'], 1)
        user = await self.database.user(1)
        self.assertEqual(
            [index['username'] for index in items], ['mail0@example.com', 'mail1@example.com']
        )
        self.assertEqual(tuple(items[0].keys()), INVENTORY_FIELDS)
        self.assertEqual(
            tuple(items[0]),
            (
                'mail0@example.com',
                'pw0',
                '2fa0',
                'mail0@example.com',
                'epw0',
                'refresh0',
                'client0',
                'recovery0@example.com',
                'rpw0',
                None,
            ),
        )
        self.assertEqual(saved['amount'], 240)
        self.assertEqual(
            (user['balance'], user['total_spent'], user['total_topup']), (19760, 240, 20000)
        )
        self.assertEqual((await self.database.product(self.product_id))['stock'], 1)

    async def test_product_type_is_stored_on_product_and_copied_to_inventory(self):
        product_id = await self.database.add_product('Typed Mail', '', 120, product_type='hotmail')
        await self.database.add_inventory(product_id, [InventoryAccount(email='typed@example.com')])
        product = await self.database.product(product_id)
        self.assertEqual(product['product_type'], 'hotmail')
        async with self.database.connect() as connection:
            row = await (
                await connection.execute(
                    'SELECT product_type FROM inventory WHERE product_id=?', (product_id,)
                )
            ).fetchone()
        self.assertEqual(row['product_type'], 'hotmail')
        # The type is fixed at creation: renaming works and leaves the type untouched.
        with self.assertRaises(TypeError):
            await self.database.set_product(product_id, product_type='hotmail-graph')  # type: ignore[call-arg]
        await self.database.set_product(product_id, name='Renamed Mail')
        updated = await self.database.product(product_id)
        self.assertEqual(updated['name'], 'Renamed Mail')
        self.assertEqual(updated['product_type'], 'hotmail')
        with self.assertRaises(ShopError):
            await self.database.set_product(product_id, name='   ')
        await self.database.add_inventory(
            product_id, [InventoryAccount(email='typed2@example.com')]
        )
        async with self.database.connect() as connection:
            rows = await (
                await connection.execute(
                    'SELECT product_type FROM inventory WHERE product_id=? ORDER BY id',
                    (product_id,),
                )
            ).fetchall()
        self.assertEqual([row['product_type'] for row in rows], ['hotmail', 'hotmail'])

    async def test_concurrent_confirmation_is_idempotent(self):
        await self.fund()
        await self.stock()
        quote = await self.database.create_quote(1, self.product_id, 1)
        orders = await asyncio.gather(
            *(self.database.checkout(1, quote['token']) for _ in range(8))
        )
        self.assertEqual(len({order['id'] for order in orders}), 1)
        self.assertEqual((await self.database.user(1))['balance'], 19880)
        self.assertEqual(len(await self.database.history(1)), 1)
        self.assertEqual((await self.database.product(self.product_id))['stock'], 2)

    async def test_two_buyers_cannot_buy_last_item(self):
        await self.fund(1)
        await self.fund(2)
        await self.stock(1)
        quotes = [
            await self.database.create_quote(user_id, self.product_id, 1) for user_id in (1, 2)
        ]
        results = await asyncio.gather(
            *(
                self.database.checkout(user_id, quote['token'])
                for user_id, quote in zip((1, 2), quotes)
            ),
            return_exceptions=True,
        )
        self.assertEqual(sum(isinstance(result, ShopError) for result in results), 1)
        balances = [(await self.database.user(user_id))['balance'] for user_id in (1, 2)]
        self.assertEqual(sum(balances), 39880)
        self.assertEqual((await self.database.product(self.product_id))['stock'], 0)

    async def test_insufficient_balance_rolls_back_stock(self):
        await self.stock()
        quote = await self.database.create_quote(1, self.product_id, 2)
        with self.assertRaises(ShopError):
            await self.database.checkout(1, quote['token'])
        self.assertEqual((await self.database.product(self.product_id))['stock'], 3)
        self.assertEqual(await self.database.history(1), [])
        self.assertEqual((await self.database.user(1))['balance'], 0)

    async def test_quote_and_order_are_owner_only(self):
        await self.fund()
        await self.stock()
        quote = await self.database.create_quote(1, self.product_id, 1)
        with self.assertRaises(ShopError):
            await self.database.checkout(2, quote['token'])
        order = await self.database.checkout(1, quote['token'])
        with self.assertRaises(ShopError):
            await self.database.order(order['id'], 2)

    async def test_price_change_requires_new_confirmation(self):
        await self.fund()
        await self.stock()
        quote = await self.database.create_quote(1, self.product_id, 1)
        await self.database.set_product(self.product_id, price=200)
        with self.assertRaises(ShopError):
            await self.database.checkout(1, quote['token'])
        self.assertEqual((await self.database.user(1))['balance'], 20000)

    async def test_expired_quote_and_hidden_product_do_not_charge(self):
        await self.fund()
        await self.stock()
        quote = await self.database.create_quote(1, self.product_id, 1)
        async with self.database.connect() as connection:
            await connection.execute(
                'UPDATE quotes SET expires_at=0 WHERE token=?', (quote['token'],)
            )
            await connection.commit()
        with self.assertRaises(ShopError):
            await self.database.checkout(1, quote['token'])
        second_quote = await self.database.create_quote(1, self.product_id, 1)
        await self.database.set_product(self.product_id, active=0)
        with self.assertRaises(ShopError):
            await self.database.checkout(1, second_quote['token'])
        self.assertEqual(await self.database.products(), [])
        self.assertEqual((await self.database.user(1))['balance'], 20000)

    async def test_duplicate_topup_approval_credits_once(self):
        topup = await self.database.create_topup(1, 20000)
        results = await asyncio.gather(
            *(self.database.process_topup(topup['id'], admin, True) for admin in (100, 200)),
            return_exceptions=True,
        )
        self.assertEqual(sum(isinstance(result, ShopError) for result in results), 1)
        user = await self.database.user(1)
        self.assertEqual((user['balance'], user['total_topup']), (20000, 20000))
        record = (await self.database.topups(1))[0]
        self.assertEqual(record['status'], 'approved')
        self.assertIn(record['processed_by'], (100, 200))
        self.assertIsNotNone(record['processed_at'])

    async def test_topup_rejection_and_pending_deduplication(self):
        first_topup, second_topup = await asyncio.gather(
            self.database.create_topup(1, 30000), self.database.create_topup(1, 30000)
        )
        self.assertEqual(first_topup['id'], second_topup['id'])
        await self.database.process_topup(first_topup['id'], 100, False)
        with self.assertRaises(ShopError):
            await self.database.process_topup(first_topup['id'], 100, True)
        self.assertEqual((await self.database.user(1))['balance'], 0)
        self.assertEqual(await self.database.topups(pending_only=True), [])

    async def test_topup_bounds_and_pending_limit(self):
        for amount in (-20000, 0, 9999, 10000001):
            with self.assertRaises(ShopError):
                await self.database.create_topup(1, amount)
        for amount in (10000, 30000, 40000, 50000, 100000):
            await self.database.create_topup(1, amount)
        with self.assertRaises(ShopError):
            await self.database.create_topup(1, 200000)
        self.assertEqual(len(await self.database.topups(1)), 5)

    async def test_inventory_duplicates_cannot_be_resold(self):
        await self.stock(1)
        other = await self.database.add_product('Other', '', 150)
        duplicate = InventoryAccount(username='MAIL0@example.com', password='different')
        self.assertEqual(await self.database.add_inventory(self.product_id, [duplicate]), (0, 1))
        self.assertEqual(await self.database.add_inventory(other, [duplicate]), (1, 0))
        await self.fund()
        quote = await self.database.create_quote(1, self.product_id, 1)
        order = await self.database.checkout(1, quote['token'])
        await self.database.mark_delivered(order['id'])
        self.assertEqual(await self.database.add_inventory(self.product_id, [duplicate]), (0, 1))
        self.assertIsNotNone((await self.database.order(order['id'], 1))[0]['delivered_at'])

    async def test_email_fallback_and_shared_linked_email(self):
        accounts = [
            InventoryAccount(email='only@example.com', refresh_token='refresh'),
            InventoryAccount(email='ONLY@example.com', email_password='new'),
            InventoryAccount(username='user1', email='shared@example.com'),
            InventoryAccount(username='user2', email='shared@example.com'),
        ]
        self.assertEqual(await self.database.add_inventory(self.product_id, accounts), (3, 1))
        self.assertEqual((await self.database.product(self.product_id))['stock'], 3)

    async def test_migrate_legacy_inventory_preserves_sold_orders_and_extra(self):
        await self.fund()
        await self.stock(1)
        quote = await self.database.create_quote(1, self.product_id, 1)
        order = await self.database.checkout(1, quote['token'])
        async with self.database.connect() as connection:
            await connection.execute('DROP TABLE inventory')
            await connection.execute("""CREATE TABLE inventory (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                product_id INTEGER NOT NULL REFERENCES products(id),
                login TEXT NOT NULL COLLATE NOCASE UNIQUE,
                password TEXT NOT NULL, extra TEXT NOT NULL DEFAULT '',
                order_id INTEGER REFERENCES orders(id)
            )""")
            await connection.execute(
                'CREATE INDEX idx_inventory_stock ON inventory(product_id, order_id)'
            )
            await connection.executemany(
                'INSERT INTO inventory VALUES(?,?,?,?,?,?)',
                [
                    (
                        7,
                        self.product_id,
                        'old@example.com',
                        ' old pw ',
                        'opaque-extra',
                        order['id'],
                    ),
                    (8, self.product_id, 'stock@example.com', 'stock-pw', '', None),
                ],
            )
            await connection.commit()
        await self.database.initialize()
        await self.database.initialize()  # Restart must not migrate or duplicate rows again.
        saved, items = await self.database.order(order['id'], 1)
        self.assertEqual(saved['amount'], 120)
        self.assertEqual(
            tuple(items[0]),
            ('old@example.com', ' old pw ', '', 'old@example.com', '', '', '', '', None, None),
        )
        self.assertEqual((await self.database.product(self.product_id))['stock'], 1)
        self.assertEqual((await self.database.user(1))['balance'], 19880)
        async with self.database.connect() as connection:
            archive = await (
                await connection.execute('SELECT * FROM inventory_legacy_v1 WHERE id=7')
            ).fetchone()
            self.assertEqual(archive['extra'], 'opaque-extra')
            current = await (
                await connection.execute('SELECT id FROM inventory ORDER BY id')
            ).fetchall()
            self.assertEqual([result['id'] for result in current], [7, 8])
            self.assertEqual(
                await (await connection.execute('PRAGMA foreign_key_check')).fetchall(), []
            )
            indexes = await (await connection.execute('PRAGMA index_list(inventory)')).fetchall()
            self.assertIn('idx_inventory_stock', {result['name'] for result in indexes})

    async def test_failed_migration_rolls_back_original_table(self):
        async with self.database.connect() as connection:
            await connection.execute('DROP TABLE inventory')
            await connection.execute("""CREATE TABLE inventory (
                id INTEGER PRIMARY KEY, product_id INTEGER, login TEXT, password TEXT, extra TEXT, order_id INTEGER
            )""")
            await connection.execute(
                "INSERT INTO inventory VALUES(1,?,'','pw','original',NULL)", (self.product_id,)
            )
            await connection.commit()
        with self.assertRaises(Exception):
            await self.database.initialize()
        async with self.database.connect() as connection:
            original = await (
                await connection.execute('SELECT login, extra FROM inventory')
            ).fetchone()
            self.assertEqual(tuple(original), ('', 'original'))
            archive = await (
                await connection.execute(
                    "SELECT name FROM sqlite_master WHERE name='inventory_legacy_v1'"
                )
            ).fetchone()
            self.assertIsNone(archive)

    async def test_state_survives_new_database_instance(self):
        await self.fund()
        await self.stock()
        quote = await self.database.create_quote(1, self.product_id, 1)
        order = await self.database.checkout(1, quote['token'])
        reopened = Database(self.database.path)
        await reopened.initialize()
        self.assertEqual((await reopened.user(1))['balance'], 19880)
        self.assertEqual((await reopened.checkout(1, quote['token']))['id'], order['id'])
        self.assertEqual(len((await reopened.order(order['id'], 1))[1]), 1)

    async def test_invalid_product_and_quantity(self):
        with self.assertRaises(ShopError):
            await self.database.add_product('', '', 120)
        with self.assertRaises(ShopError):
            await self.database.add_product('Mail', '', -1)
        await self.stock()
        for count in (0, -1, 4, 101):
            with self.assertRaises(ShopError):
                await self.database.create_quote(1, self.product_id, count)
        self.assertEqual((await self.database.user(1))['balance'], 0)

    async def test_legacy_quantity_constraint_migrates_without_losing_paid_or_pending_quotes(self):
        await self.fund()
        await self.database.set_product(self.product_id, price=1)
        await self.stock(1002)
        paid_quote = await self.database.create_quote(1, self.product_id, 1)
        paid = await self.database.checkout(1, paid_quote['token'])
        pending_quote = await self.database.create_quote(1, self.product_id, 1)
        # Emulate the previously shipped table while keeping existing orders.
        with closing(sqlite3.connect(self.database.path)) as legacy:
            legacy.executescript("""
                BEGIN IMMEDIATE;
                CREATE TABLE quotes_legacy (
                    token TEXT PRIMARY KEY,
                    user_id INTEGER NOT NULL REFERENCES users(user_id),
                    product_id INTEGER NOT NULL REFERENCES products(id),
                    quantity INTEGER NOT NULL CHECK(quantity BETWEEN 1 AND 100),
                    unit_price INTEGER NOT NULL,
                    expires_at INTEGER NOT NULL
                );
                INSERT INTO quotes_legacy SELECT * FROM quotes;
                DROP TABLE quotes;
                ALTER TABLE quotes_legacy RENAME TO quotes;
                COMMIT;
            """)
        reopened = Database(self.database.path)
        await reopened.initialize()
        await reopened.initialize()
        replay = await reopened.checkout(1, paid_quote['token'])
        self.assertEqual(replay['id'], paid['id'])
        self.assertEqual(replay['order_id'], paid['order_id'])
        await reopened.checkout(1, pending_quote['token'])
        bulk = await reopened.create_quote(1, self.product_id, 1000)
        bought = await reopened.checkout(1, bulk['token'])
        self.assertEqual(bought['quantity'], 1000)
        self.assertEqual((await reopened.product(self.product_id))['stock'], 0)
        self.assertEqual((await reopened.user(1))['balance'], 18998)
        async with reopened.connect() as connection:
            self.assertEqual(
                list(await (await connection.execute('PRAGMA foreign_key_check')).fetchall()), []
            )
            self.assertEqual(
                (await (await connection.execute('PRAGMA foreign_keys')).fetchone())[0], 1
            )


if __name__ == '__main__':
    unittest.main()
