import tempfile
import unittest
from pathlib import Path

import httpx

from app.api.app_factory import create_app
from app.core.config import Config
from app.inventory.models import InventoryAccount
from app.storage.database import Database


class ExportInventoryTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.database = Database(str(Path(self.directory.name) / 'shop.db'))
        await self.database.initialize()
        self.configuration = Config(bot_token='123456:TEST', admin_ids=frozenset({999}))
        await self.database.ensure_user(999, 'boss', 'Admin Boss')
        self.product_id = await self.database.add_product(
            'Hotmail Test', '', 10_000, format='Email|Password'
        )
        await self.database.add_inventory(
            self.product_id,
            [InventoryAccount(email=f'user{i}@example.com', password=f'pass{i}') for i in range(5)],
        )
        key = await self.database.get_or_create_api_key(999)
        self.client = httpx.AsyncClient(
            transport=httpx.ASGITransport(create_app(self.configuration, self.database)),
            base_url='http://127.0.0.1:8000',
            headers={'Authorization': f'Bearer {key}'},
        )

    async def asyncTearDown(self):
        await self.client.aclose()
        self.directory.cleanup()

    async def test_export_quantity_and_remove_modes(self):
        # 1. Export all & keep in DB
        res_all_keep = await self.client.post(
            f'/api/admin/products/{self.product_id}/inventory/export',
            json={'quantity': None, 'remove': False},
        )
        self.assertEqual(res_all_keep.status_code, 200)
        self.assertEqual(res_all_keep.headers['x-exported-count'], '5')
        self.assertEqual(len(res_all_keep.text.strip().splitlines()), 5)
        self.assertEqual((await self.database.product(self.product_id))['stock'], 5)

        # 2. Export custom quantity (2) & keep in DB
        res_part_keep = await self.client.post(
            f'/api/admin/products/{self.product_id}/inventory/export',
            json={'quantity': 2, 'remove': False},
        )
        self.assertEqual(res_part_keep.status_code, 200)
        self.assertEqual(res_part_keep.headers['x-exported-count'], '2')
        self.assertEqual(
            res_part_keep.text.strip().splitlines(),
            ['user0@example.com|pass0', 'user1@example.com|pass1'],
        )
        self.assertEqual((await self.database.product(self.product_id))['stock'], 5)

        # 3. Requesting more than stock returns 409 without deleting
        too_many = await self.client.post(
            f'/api/admin/products/{self.product_id}/inventory/export',
            json={'quantity': 10, 'remove': True},
        )
        self.assertEqual(too_many.status_code, 409)
        self.assertEqual(too_many.json()['error']['code'], 'insufficient_stock')
        self.assertEqual((await self.database.product(self.product_id))['stock'], 5)

        # 4. Export custom quantity (2) & remove from DB
        res_part_remove = await self.client.post(
            f'/api/admin/products/{self.product_id}/inventory/export',
            json={'quantity': 2, 'remove': True},
        )
        self.assertEqual(res_part_remove.status_code, 200)
        self.assertEqual(res_part_remove.headers['x-exported-count'], '2')
        self.assertEqual((await self.database.product(self.product_id))['stock'], 3)

        # 5. Export remaining all & remove from DB
        res_all_remove = await self.client.post(
            f'/api/admin/products/{self.product_id}/inventory/export',
            json={'quantity': None, 'remove': True},
        )
        self.assertEqual(res_all_remove.status_code, 200)
        self.assertEqual(res_all_remove.headers['x-exported-count'], '3')
        self.assertEqual(
            res_all_remove.text.strip().splitlines(),
            [
                'user2@example.com|pass2',
                'user3@example.com|pass3',
                'user4@example.com|pass4',
            ],
        )
        self.assertEqual((await self.database.product(self.product_id))['stock'], 0)

    async def test_delete_unsold_by_email_and_username_keys(self):
        # Delete by email (case-insensitive, supports full line or email-only, ignores missing)
        res_email = await self.client.post(
            f'/api/admin/products/{self.product_id}/inventory/delete',
            json={
                'keys': [
                    'USER0@example.com',
                    'user2@example.com|pass2',
                    'missing@example.com',
                    'user0@example.com',
                ]
            },
        )
        self.assertEqual(res_email.status_code, 200, res_email.text)
        self.assertEqual(res_email.json(), {'deleted': 2, 'requested': 3, 'not_found': 1})
        self.assertEqual((await self.database.product(self.product_id))['stock'], 3)

        # Delete by username for X / social product
        x_product = await self.database.add_product(
            'X Account', '', 20_000, format='Username|Password|TwoFA'
        )
        await self.database.add_inventory(
            x_product,
            [
                InventoryAccount(username='alice_x', password='p1', two_fa='111111'),
                InventoryAccount(username='bob_x', password='p2', two_fa='222222'),
                InventoryAccount(username='charlie_x', password='p3', two_fa='333333'),
            ],
        )
        res_x = await self.client.post(
            f'/api/admin/products/{x_product}/inventory/delete',
            json={'keys': ['ALICE_X', 'bob_x|p2|222222', 'nobody_x']},
        )
        self.assertEqual(res_x.status_code, 200, res_x.text)
        self.assertEqual(res_x.json(), {'deleted': 2, 'requested': 3, 'not_found': 1})
        self.assertEqual((await self.database.product(x_product))['stock'], 1)
