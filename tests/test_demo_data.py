import tempfile
import unittest
from pathlib import Path

import httpx

from app.api.application import create_app
from app.demo import CATALOG, DEMO_ADMIN_ID, demo_config, seed_demo
from app.inventory.txt import parse_inventory
from app.storage.database import Database


class DemoDataTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.directory = Path(self.temp.name) / 'ui-demo'
        self.summary = await seed_demo(self.directory)
        self.database = Database(str(self.directory / 'shop.db'))
        await self.database.initialize()

    async def asyncTearDown(self):
        self.temp.cleanup()

    async def test_data_matches_catalog_and_wallet_order_inventory_invariants(self):
        self.assertEqual(self.summary['products'], 24)
        self.assertEqual(self.summary['users'], 121)
        self.assertEqual(self.summary['stock'], sum(row[2] for row in CATALOG))
        self.assertEqual(self.summary['pending_topups'], 32)
        self.assertEqual(self.summary['payment_issues'], 36)
        async with self.database.connect() as connection:
            self.assertEqual(
                await (await connection.execute('PRAGMA foreign_key_check')).fetchall(), []
            )
            self.assertEqual(
                (await (await connection.execute('PRAGMA integrity_check')).fetchone())[0], 'ok'
            )
            broken = await (
                await connection.execute("""SELECT o.id FROM orders o JOIN quotes q ON q.token=o.quote_token
                LEFT JOIN inventory i ON i.order_id=o.id GROUP BY o.id
                HAVING COUNT(i.id)<>o.quantity OR o.amount<>o.quantity*q.unit_price
                OR o.user_id<>q.user_id OR o.product_id<>q.product_id""")
            ).fetchall()
            self.assertEqual(broken, [])
            broken_wallets = await (
                await connection.execute("""SELECT u.user_id FROM users u WHERE
                u.balance<>u.total_topup-u.total_spent OR
                u.total_topup<>COALESCE((SELECT SUM(amount) FROM topups t WHERE t.user_id=u.user_id AND t.status='approved'),0) OR
                u.total_spent<>COALESCE((SELECT SUM(amount) FROM orders o WHERE o.user_id=u.user_id),0)""")
            ).fetchall()
            self.assertEqual(broken_wallets, [])
            reasons = await (
                await connection.execute(
                    "SELECT DISTINCT reason FROM pay2s_transactions WHERE status='review'"
                )
            ).fetchall()
            self.assertEqual(
                {reason[0] for reason in reasons},
                {
                    'amount_mismatch',
                    'ambiguous_reference',
                    'topup_not_found',
                    'topup_expired',
                    'topup_rejected',
                },
            )

    async def test_real_admin_api_and_generated_import_files_work(self):
        app = create_app(demo_config(self.directory), self.database)
        key = (self.directory / 'access-key.txt').read_text().strip()
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app), base_url='http://test'
        ) as client:
            response = await client.post(
                '/api/admin/auth/verify', headers={'Authorization': f'Bearer {key}'}
            )
            self.assertEqual(response.json()['admin_id'], DEMO_ADMIN_ID)
            self.assertIn('bot_manager_demo_session', client.cookies)
            self.assertNotIn('bot_manager_session', client.cookies)
            overview = (await client.get('/api/admin/overview')).json()
            self.assertTrue(overview['demo_mode'])
            self.assertEqual(overview['stats']['stock'], self.summary['stock'])
            self.assertEqual(len(overview['daily']), 7)
            for endpoint, expected in (('topups', 12), ('payment-issues', 16)):
                first = (await client.get(f'/api/admin/{endpoint}')).json()
                second = (await client.get(f'/api/admin/{endpoint}?offset=20')).json()
                self.assertEqual(len(first['items']), 20)
                self.assertTrue(first['has_more'])
                self.assertEqual(len(second['items']), expected)
                self.assertFalse(second['has_more'])
            product = await self.database.product(1)
            content = (self.directory / 'imports/product-1-valid.txt').read_bytes()
            self.assertEqual(len(parse_inventory(content, product['format'])), 12)
            response = await client.post(
                '/api/admin/products/1/inventory',
                content=content,
                headers={'X-Product-Format': product['format'], 'X-Bot-Manager-Request': '1'},
            )
            self.assertEqual(response.json(), {'added': 12, 'skipped': 0})
            row = (await self.database.topups(pending_only=True, limit=1))[0]
            before = (await self.database.user(row['user_id']))['balance']
            response = await client.post(
                f'/api/admin/topups/{row["id"]}/decision',
                json={'approve': True},
                headers={'X-Bot-Manager-Request': '1'},
            )
            self.assertEqual(response.status_code, 200)
            self.assertEqual(
                (await self.database.user(row['user_id']))['balance'], before + row['amount']
            )

    async def test_seed_is_repeatable_without_duplicates_or_changing_key(self):
        key = (self.directory / 'access-key.txt').read_text()
        again = await seed_demo(self.directory)
        for field in ('products', 'orders', 'stock', 'users', 'pending_topups', 'revenue'):
            self.assertEqual(again[field], self.summary[field])
        self.assertEqual((self.directory / 'access-key.txt').read_text(), key)
        self.assertFalse(demo_config(self.directory).pay2s_webhook_enabled)

    async def test_refuses_to_seed_a_database_without_demo_marker(self):
        import sqlite3

        directory = Path(self.temp.name) / 'real-store'
        directory.mkdir()
        connection = sqlite3.connect(directory / 'shop.db')
        connection.execute('CREATE TABLE sentinel(value TEXT)')
        connection.execute("INSERT INTO sentinel VALUES('do not alter')")
        connection.commit()
        connection.close()
        original = (directory / 'shop.db').read_bytes()
        with self.assertRaises(ValueError):
            await seed_demo(directory)
        self.assertEqual((directory / 'shop.db').read_bytes(), original)
