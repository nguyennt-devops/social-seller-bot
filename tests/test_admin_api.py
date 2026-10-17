import tempfile
import unittest
from pathlib import Path

import httpx

from app.api.application import create_app
from app.config import Config
from app.storage.database import Database


class AdminApiTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.db = Database(str(Path(self.temp.name) / 'shop.db'), admin_ids={999})
        await self.db.init()
        self.admin_key = await self.db.get_or_create_api_key(999)
        await self.db.ensure_user(1, 'user', 'Customer')
        self.user_key = await self.db.get_or_create_api_key(1)
        cfg = Config(
            bot_token='123456:FAKE_TEST_TOKEN',
            admin_ids=frozenset({999}),
            db_path=self.db.path,
        )
        self.app = create_app(cfg, self.db)
        self.client = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=self.app), base_url='http://test'
        )

    async def asyncTearDown(self):
        await self.client.aclose()
        self.temp.cleanup()

    def headers(self, key=None):
        return {'X-Admin-API-Key': key or self.admin_key}

    async def test_admin_can_create_update_and_import_inventory(self):
        created = await self.client.post(
            '/api/admin/products',
            headers=self.headers(),
            json={
                'name': 'Mail API',
                'description': 'Created through admin API',
                'price': 150,
                'format': 'Email|Password',
                'product_type': 'mail',
            },
        )
        self.assertEqual(created.status_code, 201)
        product = created.json()
        self.assertEqual(product['name'], 'Mail API')
        product_id = product['id']

        updated = await self.client.patch(
            f'/api/admin/products/{product_id}',
            headers=self.headers(),
            json={'name': 'Mail API Updated', 'active': False},
        )
        self.assertEqual(updated.status_code, 200)
        self.assertEqual(updated.json()['name'], 'Mail API Updated')
        self.assertFalse(updated.json()['active'])

        line = await self.client.post(
            f'/api/admin/products/{product_id}/inventory/line',
            headers=self.headers(),
            json={'line': 'one@example.com|password'},
        )
        self.assertEqual(line.status_code, 200)
        self.assertEqual(line.json()['added'], 1)

        file_import = await self.client.post(
            f'/api/admin/products/{product_id}/inventory/file',
            headers={**self.headers(), 'Content-Type': 'text/plain'},
            content=b'two@example.com|password\n',
        )
        self.assertEqual(file_import.status_code, 200)
        self.assertEqual(file_import.json(), {'product_id': product_id, 'added': 1, 'skipped': 0})

    async def test_admin_api_rejects_user_key_and_missing_key(self):
        for headers, status in (
            ({}, 401),
            ({'X-Admin-API-Key': self.user_key}, 403),
        ):
            with self.subTest(status=status):
                response = await self.client.post(
                    '/api/admin/products',
                    headers=headers,
                    json={'name': 'Denied', 'price': 1},
                )
                self.assertEqual(response.status_code, status)


if __name__ == '__main__':
    unittest.main()
