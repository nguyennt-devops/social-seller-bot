import tempfile
import unittest
from pathlib import Path

import httpx

from app.api.app_factory import create_app
from app.core.config import Config
from app.inventory.models import InventoryAccount
from app.storage.database import Database


class CustomersAdminApiTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.database = Database(str(Path(self.directory.name) / 'shop.db'))
        await self.database.initialize()
        self.configuration = Config(bot_token='123456:TEST', admin_ids=frozenset({999}))
        await self.database.ensure_user(999, 'boss', 'Admin Boss')
        await self.database.ensure_user(101, 'minhanh', 'Nguyễn Minh Anh')
        await self.database.ensure_user(102, 'quocbao', 'Trần Quốc Bảo')
        topup = await self.database.create_topup(101, 200_000)
        await self.database.process_topup(topup['id'], 999, True)
        product_id = await self.database.add_product(
            'Mail Pro', '', 50_000, format='Email|Password'
        )
        await self.database.add_inventory(
            product_id, [InventoryAccount(email='a@example.com', password='secret-password')]
        )
        customer_key = await self.database.get_or_create_api_key(101)
        from app.core.api_keys import hash_api_key

        await self.database.api_checkout(hash_api_key(customer_key), product_id, 1)
        self.admin_key = await self.database.get_or_create_api_key(999)
        self.client = httpx.AsyncClient(
            transport=httpx.ASGITransport(create_app(self.configuration, self.database)),
            base_url='http://127.0.0.1:8000',
            headers={'Authorization': f'Bearer {self.admin_key}'},
        )

    async def asyncTearDown(self):
        await self.client.aclose()
        self.directory.cleanup()

    async def test_list_filter_and_search_customers(self):
        all_res = await self.client.get('/api/admin/customers')
        self.assertEqual(all_res.status_code, 200)
        body = all_res.json()
        self.assertEqual(body['total'], 3)
        self.assertEqual(body['summary']['buyers'], 1)
        self.assertEqual(body['summary']['has_balance'], 1)
        self.assertEqual(body['summary']['total_balance'], 150_000)
        self.assertEqual(body['summary']['total_spent'], 50_000)

        buyers = (
            await self.client.get('/api/admin/customers', params={'segment': 'buyers'})
        ).json()
        self.assertEqual([item['user_id'] for item in buyers['items']], [101])

        by_name = (await self.client.get('/api/admin/customers', params={'q': 'minh anh'})).json()
        self.assertEqual([item['user_id'] for item in by_name['items']], [101])

        by_handle = (await self.client.get('/api/admin/customers', params={'q': '@quocbao'})).json()
        self.assertEqual([item['user_id'] for item in by_handle['items']], [102])

    async def test_detail_and_balance_adjustments_are_atomic_and_audited(self):
        credit = await self.client.post(
            '/api/admin/customers/102/balance',
            json={'action': 'credit', 'amount': 75_000, 'note': 'Khuyến mãi khách mới'},
        )
        self.assertEqual(credit.status_code, 200, credit.text)
        self.assertEqual(credit.json()['balance'], 75_000)
        self.assertEqual(credit.json()['delta'], 75_000)

        overdraft = await self.client.post(
            '/api/admin/customers/102/balance',
            json={'action': 'debit', 'amount': 100_000, 'note': 'Trừ quá số dư'},
        )
        self.assertEqual(overdraft.status_code, 409)
        self.assertEqual(overdraft.json()['error']['code'], 'insufficient_balance')

        debit = await self.client.post(
            '/api/admin/customers/102/balance',
            json={'action': 'debit', 'amount': 25_000, 'note': 'Điều chỉnh hoàn sai'},
        )
        self.assertEqual(debit.status_code, 200)
        self.assertEqual(debit.json()['balance'], 50_000)

        detail = (await self.client.get('/api/admin/customers/102')).json()
        self.assertEqual(detail['balance'], 50_000)
        self.assertEqual(len(detail['adjustments']), 2)
        self.assertEqual(detail['adjustments'][0]['delta'], -25_000)
        self.assertEqual(detail['adjustments'][1]['delta'], 75_000)

        buyer_detail = (await self.client.get('/api/admin/customers/101')).json()
        self.assertEqual(len(buyer_detail['orders']), 1)
        self.assertNotIn('secret-password', str(buyer_detail))

        missing = await self.client.get('/api/admin/customers/999999')
        self.assertEqual(missing.status_code, 404)

        unauth = await self.client.get(
            '/api/admin/customers', headers={'Authorization': 'Bearer invalid'}
        )
        self.assertEqual(unauth.status_code, 401)
