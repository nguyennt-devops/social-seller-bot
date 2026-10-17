import asyncio
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from app.errors import ShopError
from app.inventory.models import INVENTORY_FIELDS, InventoryAccount
from app.storage.database import Database


class DatabaseTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.db = Database(str(Path(self.temp.name) / 'shop.db'))
        await self.db.init()
        for uid in (1, 2):
            await self.db.ensure_user(uid, f'user{uid}', f'Customer {uid}')
        self.product_id = await self.db.add_product('Mail', 'Test description', 120)

    async def asyncTearDown(self):
        self.temp.cleanup()

    async def fund(self, uid=1, amount=20000):
        topup = await self.db.create_topup(uid, amount)
        await self.db.process_topup(topup['id'], 999, True)

    async def stock(self, count=3):
        return await self.db.add_inventory(
            self.product_id,
            [
                InventoryAccount(
                    username=f'mail{i}@example.com',
                    password=f'pw{i}',
                    two_fa=f'2fa{i}',
                    email=f'mail{i}@example.com',
                    email_password=f'epw{i}',
                    refresh_token=f'refresh{i}',
                    client_id=f'client{i}',
                    email_recovery=f'recovery{i}@example.com',
                    recovery_password=f'rpw{i}',
                )
                for i in range(count)
            ],
        )

    async def test_purchase_preserves_items_and_totals(self):
        await self.fund()
        await self.stock()
        q = await self.db.create_quote(1, self.product_id, 2)
        order = await self.db.checkout(1, q['token'])
        saved, items = await self.db.order(order['id'], 1)
        user = await self.db.user(1)
        self.assertEqual([i['username'] for i in items], ['mail0@example.com', 'mail1@example.com'])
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
            ),
        )
        self.assertEqual(saved['amount'], 240)
        self.assertEqual(
            (user['balance'], user['total_spent'], user['total_topup']), (19760, 240, 20000)
        )
        self.assertEqual((await self.db.product(self.product_id))['stock'], 1)

    async def test_product_type_is_stored_on_product_and_copied_to_inventory(self):
        product_id = await self.db.add_product('Typed Mail', '', 120, product_type='hotmail')
        await self.db.add_inventory(product_id, [InventoryAccount(email='typed@example.com')])
        product = await self.db.product(product_id)
        self.assertEqual(product['product_type'], 'hotmail')
        async with self.db.connect() as conn:
            row = await (
                await conn.execute(
                    'SELECT product_type FROM inventory WHERE product_id=?', (product_id,)
                )
            ).fetchone()
        self.assertEqual(row['product_type'], 'hotmail')
        await self.db.set_product(product_id, product_type='hotmail-graph')
        updated = await self.db.product(product_id)
        self.assertEqual(updated['product_type'], 'hotmail-graph')
        # Existing inventory keeps its snapshot; newly imported inventory uses the new type.
        await self.db.add_inventory(product_id, [InventoryAccount(email='typed2@example.com')])
        async with self.db.connect() as conn:
            rows = await (
                await conn.execute(
                    'SELECT product_type FROM inventory WHERE product_id=? ORDER BY id',
                    (product_id,),
                )
            ).fetchall()
        self.assertEqual([row['product_type'] for row in rows], ['hotmail', 'hotmail-graph'])

    async def test_concurrent_confirmation_is_idempotent(self):
        await self.fund()
        await self.stock()
        q = await self.db.create_quote(1, self.product_id, 1)
        orders = await asyncio.gather(*(self.db.checkout(1, q['token']) for _ in range(8)))
        self.assertEqual(len({o['id'] for o in orders}), 1)
        self.assertEqual((await self.db.user(1))['balance'], 19880)
        self.assertEqual(len(await self.db.history(1)), 1)
        self.assertEqual((await self.db.product(self.product_id))['stock'], 2)

    async def test_two_buyers_cannot_buy_last_item(self):
        await self.fund(1)
        await self.fund(2)
        await self.stock(1)
        quotes = [await self.db.create_quote(uid, self.product_id, 1) for uid in (1, 2)]
        results = await asyncio.gather(
            *(self.db.checkout(uid, quote['token']) for uid, quote in zip((1, 2), quotes)),
            return_exceptions=True,
        )
        self.assertEqual(sum(isinstance(r, ShopError) for r in results), 1)
        balances = [(await self.db.user(uid))['balance'] for uid in (1, 2)]
        self.assertEqual(sum(balances), 39880)
        self.assertEqual((await self.db.product(self.product_id))['stock'], 0)

    async def test_insufficient_balance_rolls_back_stock(self):
        await self.stock()
        q = await self.db.create_quote(1, self.product_id, 2)
        with self.assertRaises(ShopError):
            await self.db.checkout(1, q['token'])
        self.assertEqual((await self.db.product(self.product_id))['stock'], 3)
        self.assertEqual(await self.db.history(1), [])
        self.assertEqual((await self.db.user(1))['balance'], 0)

    async def test_quote_and_order_are_owner_only(self):
        await self.fund()
        await self.stock()
        q = await self.db.create_quote(1, self.product_id, 1)
        with self.assertRaises(ShopError):
            await self.db.checkout(2, q['token'])
        o = await self.db.checkout(1, q['token'])
        with self.assertRaises(ShopError):
            await self.db.order(o['id'], 2)

    async def test_price_change_requires_new_confirmation(self):
        await self.fund()
        await self.stock()
        q = await self.db.create_quote(1, self.product_id, 1)
        await self.db.set_product(self.product_id, price=200)
        with self.assertRaises(ShopError):
            await self.db.checkout(1, q['token'])
        self.assertEqual((await self.db.user(1))['balance'], 20000)

    async def test_expired_quote_and_hidden_product_do_not_charge(self):
        await self.fund()
        await self.stock()
        q = await self.db.create_quote(1, self.product_id, 1)
        async with self.db.connect() as conn:
            await conn.execute('UPDATE quotes SET expires_at=0 WHERE token=?', (q['token'],))
            await conn.commit()
        with self.assertRaises(ShopError):
            await self.db.checkout(1, q['token'])
        q2 = await self.db.create_quote(1, self.product_id, 1)
        await self.db.set_product(self.product_id, active=0)
        with self.assertRaises(ShopError):
            await self.db.checkout(1, q2['token'])
        self.assertEqual(await self.db.products(), [])
        self.assertEqual((await self.db.user(1))['balance'], 20000)

    async def test_duplicate_topup_approval_credits_once(self):
        topup = await self.db.create_topup(1, 20000)
        results = await asyncio.gather(
            *(self.db.process_topup(topup['id'], admin, True) for admin in (100, 200)),
            return_exceptions=True,
        )
        self.assertEqual(sum(isinstance(r, ShopError) for r in results), 1)
        user = await self.db.user(1)
        self.assertEqual((user['balance'], user['total_topup']), (20000, 20000))
        record = (await self.db.topups(1))[0]
        self.assertEqual(record['status'], 'approved')
        self.assertIn(record['processed_by'], (100, 200))
        self.assertIsNotNone(record['processed_at'])

    async def test_topup_rejection_and_pending_deduplication(self):
        a, b = await asyncio.gather(self.db.create_topup(1, 30000), self.db.create_topup(1, 30000))
        self.assertEqual(a['id'], b['id'])
        await self.db.process_topup(a['id'], 100, False)
        with self.assertRaises(ShopError):
            await self.db.process_topup(a['id'], 100, True)
        self.assertEqual((await self.db.user(1))['balance'], 0)
        self.assertEqual(await self.db.topups(pending_only=True), [])

    async def test_topup_bounds_and_pending_limit(self):
        for amount in (-20000, 0, 9999, 10000001):
            with self.assertRaises(ShopError):
                await self.db.create_topup(1, amount)
        for amount in (10000, 30000, 40000, 50000, 100000):
            await self.db.create_topup(1, amount)
        with self.assertRaises(ShopError):
            await self.db.create_topup(1, 200000)
        self.assertEqual(len(await self.db.topups(1)), 5)

    async def test_inventory_duplicates_cannot_be_resold(self):
        await self.stock(1)
        other = await self.db.add_product('Other', '', 150)
        duplicate = InventoryAccount(username='MAIL0@example.com', password='different')
        self.assertEqual(await self.db.add_inventory(self.product_id, [duplicate]), (0, 1))
        self.assertEqual(await self.db.add_inventory(other, [duplicate]), (1, 0))
        await self.fund()
        q = await self.db.create_quote(1, self.product_id, 1)
        o = await self.db.checkout(1, q['token'])
        await self.db.mark_delivered(o['id'])
        self.assertEqual(await self.db.add_inventory(self.product_id, [duplicate]), (0, 1))
        self.assertIsNotNone((await self.db.order(o['id'], 1))[0]['delivered_at'])

    async def test_email_fallback_and_shared_linked_email(self):
        accounts = [
            InventoryAccount(email='only@example.com', refresh_token='refresh'),
            InventoryAccount(email='ONLY@example.com', email_password='new'),
            InventoryAccount(username='user1', email='shared@example.com'),
            InventoryAccount(username='user2', email='shared@example.com'),
        ]
        self.assertEqual(await self.db.add_inventory(self.product_id, accounts), (3, 1))
        self.assertEqual((await self.db.product(self.product_id))['stock'], 3)

    async def test_migrate_legacy_inventory_preserves_sold_orders_and_extra(self):
        await self.fund()
        await self.stock(1)
        q = await self.db.create_quote(1, self.product_id, 1)
        order = await self.db.checkout(1, q['token'])
        async with self.db.connect() as conn:
            await conn.execute('DROP TABLE inventory')
            await conn.execute("""CREATE TABLE inventory (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                product_id INTEGER NOT NULL REFERENCES products(id),
                login TEXT NOT NULL COLLATE NOCASE UNIQUE,
                password TEXT NOT NULL, extra TEXT NOT NULL DEFAULT '',
                order_id INTEGER REFERENCES orders(id)
            )""")
            await conn.execute(
                'CREATE INDEX idx_inventory_stock ON inventory(product_id, order_id)'
            )
            await conn.executemany(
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
            await conn.commit()
        await self.db.init()
        await self.db.init()  # Restart must not migrate or duplicate rows again.
        saved, items = await self.db.order(order['id'], 1)
        self.assertEqual(saved['amount'], 120)
        self.assertEqual(
            tuple(items[0]),
            ('old@example.com', ' old pw ', '', 'old@example.com', '', '', '', '', None),
        )
        self.assertEqual((await self.db.product(self.product_id))['stock'], 1)
        self.assertEqual((await self.db.user(1))['balance'], 19880)
        async with self.db.connect() as conn:
            archive = await (
                await conn.execute(
                    "SELECT name FROM sqlite_master WHERE name='inventory_legacy_v1'"
                )
            ).fetchone()
            self.assertIsNone(archive)
            current = await (await conn.execute('SELECT id FROM inventory ORDER BY id')).fetchall()
            self.assertEqual([r['id'] for r in current], [7, 8])
            self.assertEqual(await (await conn.execute('PRAGMA foreign_key_check')).fetchall(), [])
            indexes = await (await conn.execute('PRAGMA index_list(inventory)')).fetchall()
            self.assertIn('idx_inventory_stock', {r['name'] for r in indexes})

    async def test_failed_migration_rolls_back_original_table(self):
        async with self.db.connect() as conn:
            await conn.execute('DROP TABLE inventory')
            await conn.execute("""CREATE TABLE inventory (
                id INTEGER PRIMARY KEY, product_id INTEGER, login TEXT, password TEXT, extra TEXT, order_id INTEGER
            )""")
            await conn.execute(
                "INSERT INTO inventory VALUES(1,?,'','pw','original',NULL)", (self.product_id,)
            )
            await conn.commit()
        with self.assertRaises(Exception):
            await self.db.init()
        async with self.db.connect() as conn:
            original = await (await conn.execute('SELECT login, extra FROM inventory')).fetchone()
            self.assertEqual(tuple(original), ('', 'original'))
            archive = await (
                await conn.execute(
                    "SELECT name FROM sqlite_master WHERE name='inventory_legacy_v1'"
                )
            ).fetchone()
            self.assertIsNone(archive)

    async def test_state_survives_new_database_instance(self):
        await self.fund()
        await self.stock()
        q = await self.db.create_quote(1, self.product_id, 1)
        order = await self.db.checkout(1, q['token'])
        reopened = Database(self.db.path)
        await reopened.init()
        self.assertEqual((await reopened.user(1))['balance'], 19880)
        self.assertEqual((await reopened.checkout(1, q['token']))['id'], order['id'])
        self.assertEqual(len((await reopened.order(order['id'], 1))[1]), 1)

    async def test_invalid_product_and_quantity(self):
        with self.assertRaises(ShopError):
            await self.db.add_product('', '', 120)
        with self.assertRaises(ShopError):
            await self.db.add_product('Mail', '', -1)
        await self.stock()
        for count in (0, -1, 4, 101):
            with self.assertRaises(ShopError):
                await self.db.create_quote(1, self.product_id, count)
        self.assertEqual((await self.db.user(1))['balance'], 0)

    async def test_legacy_quantity_constraint_migrates_without_losing_paid_or_pending_quotes(self):
        await self.fund()
        await self.db.set_product(self.product_id, price=1)
        await self.stock(1002)
        paid_quote = await self.db.create_quote(1, self.product_id, 1)
        paid = await self.db.checkout(1, paid_quote['token'])
        pending_quote = await self.db.create_quote(1, self.product_id, 1)
        # Emulate the previously shipped table while keeping existing orders.
        with closing(sqlite3.connect(self.db.path)) as legacy:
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
        reopened = Database(self.db.path)
        await reopened.init()
        await reopened.init()
        replay = await reopened.checkout(1, paid_quote['token'])
        self.assertEqual(replay['id'], paid['id'])
        self.assertEqual(replay['order_id'], paid['order_id'])
        await reopened.checkout(1, pending_quote['token'])
        bulk = await reopened.create_quote(1, self.product_id, 1000)
        bought = await reopened.checkout(1, bulk['token'])
        self.assertEqual(bought['quantity'], 1000)
        self.assertEqual((await reopened.product(self.product_id))['stock'], 0)
        self.assertEqual((await reopened.user(1))['balance'], 18998)
        async with reopened.connect() as conn:
            self.assertEqual(
                list(await (await conn.execute('PRAGMA foreign_key_check')).fetchall()), []
            )
            self.assertEqual((await (await conn.execute('PRAGMA foreign_keys')).fetchone())[0], 1)


if __name__ == '__main__':
    unittest.main()
