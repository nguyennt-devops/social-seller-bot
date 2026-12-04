import asyncio
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

import httpx

from app.api.app_factory import create_app
from app.core.api_keys import hash_api_key
from app.core.config import Config
from app.core.errors import ShopError
from app.inventory.formats import DEFAULT_PRODUCT_FORMAT
from app.inventory.models import INVENTORY_FIELDS, InventoryAccount
from app.inventory.txt_parser import parse_inventory
from app.storage.database import Database


class ApiTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.database = Database(str(Path(self.temp.name) / 'shop.db'))
        await self.database.initialize()
        self.keys = {}
        for user_id in (1, 2):
            await self.database.ensure_user(user_id, f'user{user_id}', f'Customer {user_id}')
            topup = await self.database.create_topup(user_id, 20000)
            await self.database.process_topup(topup['id'], 999, True)
            self.keys[user_id] = await self.database.get_or_create_api_key(user_id)
        self.product_id = await self.database.add_product('Mail', 'Test product', 120)
        self.accounts = [
            InventoryAccount(
                f'user{index}',
                ' secret,pass ',
                '001234',
                f'mail{index}@example.com',
                'email-pw',
                f'refresh{index}',
                'client-id',
                'recovery@example.com',
                'recovery-pw',
            )
            for index in range(5)
        ]
        await self.database.add_inventory(self.product_id, self.accounts)
        self.configuration = Config(
            bot_token='123456:FAKE_TEST_TOKEN',
            admin_ids=frozenset({999}),
            database_path=self.database.path,
        )
        self.app = create_app(self.configuration, self.database)
        self.client = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=self.app), base_url='http://test'
        )

    async def asyncTearDown(self):
        await self.client.aclose()
        self.temp.cleanup()

    def params(self, user_id=1):
        return {'api_key': self.keys[user_id]}

    async def buy(self, user_id=1, **kwargs):
        body = {'product_id': self.product_id, 'quantity': 1, **kwargs}
        return await self.client.get('/api/buy', params={**self.params(user_id), **body})

    async def test_lifespan_health_and_generated_documentation(self):
        async with self.app.router.lifespan_context(self.app):
            response = await self.client.get('/health')
        self.assertEqual(response.json(), {'status': 'ok'})
        schema = (await self.client.get('/openapi.json')).json()
        self.assertIn('/api/buy', schema['paths'])
        self.assertNotIn('order_code', str(schema))
        self.assertIn('order_id', schema['components']['schemas']['OrderResponse']['properties'])
        for path, operations in schema['paths'].items():
            self.assertEqual(set(operations), {'get'})
            self.assertNotIn('/public', path)
        self.assertEqual(schema['components']['securitySchemes']['APIKeyQuery']['in'], 'query')
        self.assertEqual(
            set(schema['components']['schemas']['InventoryAccount']['properties']),
            set(INVENTORY_FIELDS),
        )
        self.assertEqual((await self.client.get('/docs')).status_code, 200)

    async def test_production_uses_one_public_url_and_rejects_other_hosts(self):
        configuration = replace(
            self.configuration,
            application_environment='production',
            api_base_url='https://api.example.com',
        )
        app = create_app(configuration, self.database)
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url=configuration.api_base_url
        ) as client:
            self.assertEqual((await client.get('/health')).status_code, 200)
            schema = (await client.get('/openapi.json')).json()
            self.assertEqual(schema['servers'], [{'url': configuration.api_base_url}])
            response = await client.get('/api/balance', params=self.params())
            self.assertEqual(response.json(), {'balance': 20000})
            for host in ('meteor.pikamc.vn:25010', '127.0.0.1:25010', 'unrelated.example.com'):
                with self.subTest(host=host):
                    self.assertEqual(
                        (await client.get('/health', headers={'Host': host})).status_code, 400
                    )

    async def test_stock_query_checks_one_product_without_exposing_accounts(self):
        response = await self.client.get(
            '/api/stock', params={**self.params(), 'product_id': self.product_id}
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {'product_id': self.product_id, 'stock': 5})
        self.assertNotIn('secret,pass', response.text)
        for params in ({'product_id': 99999}, {'product_id': 0}, {}, {'product_id': 'wrong'}):
            response = await self.client.get('/api/stock', params={**self.params(), **params})
            self.assertEqual(
                response.status_code, 404 if params.get('product_id') == 99999 else 422
            )
        await self.database.set_product(self.product_id, active=0)
        response = await self.client.get(
            '/api/stock', params={**self.params(), 'product_id': self.product_id}
        )
        self.assertEqual(response.status_code, 404)

    async def test_buy_requires_query_parameters_and_only_get_creates_order(self):
        for missing in ({}, {'product_id': self.product_id}, {'quantity': 1}):
            response = await self.client.get('/api/buy', params={**self.params(), **missing})
            self.assertEqual(response.status_code, 422)
        params = {**self.params(), 'product_id': self.product_id, 'quantity': 1}
        self.assertEqual((await self.client.post('/api/buy', params=params)).status_code, 405)
        self.assertEqual((await self.client.head('/api/buy', params=params)).status_code, 405)
        self.assertEqual((await self.database.user(1))['balance'], 20000)
        self.assertEqual(await self.database.history(1), [])

    async def test_api_key_is_required_in_query(self):
        for params, headers in (
            ({}, {}),
            ({'api_key': 'wrong'}, {}),
            ({}, {'Authorization': 'Bearer ' + self.keys[1]}),
        ):
            response = await self.client.get('/api/balance', params=params, headers=headers)
            self.assertEqual(response.status_code, 401)
            self.assertNotIn(self.keys[1], response.text)
        valid = await self.client.get('/api/balance', params=self.params())
        self.assertEqual(valid.status_code, 200)
        self.assertEqual(valid.headers['Cache-Control'], 'no-store')
        self.assertEqual(valid.headers['Referrer-Policy'], 'no-referrer')

    async def test_products_return_entire_active_catalog_without_pagination(self):
        response = await self.client.get('/api/balance', params=self.params())
        self.assertEqual(response.json(), {'balance': 20000})
        other = await self.database.add_product('Hidden', '', 200)
        await self.database.set_product(other, active=0)
        async with self.database.connect() as connection:
            await connection.executemany(
                'INSERT INTO products(name, description, price) VALUES(?,?,?)',
                [(f'Product {index}', '', 150) for index in range(110)],
            )
            await connection.commit()
        response = await self.client.get('/api/products', params=self.params())
        body = response.json()
        self.assertEqual(set(body), {'items'})
        self.assertEqual(len(body['items']), 111)
        self.assertNotIn(other, {item['id'] for item in body['items']})
        self.assertEqual(body['items'][0]['stock'], 5)
        self.assertEqual(
            set(body['items'][0]), {'id', 'name', 'price', 'stock', 'format', 'product_type'}
        )
        self.assertEqual(body['items'][0]['product_type'], 'default')
        self.assertEqual(body['items'][0]['format'], DEFAULT_PRODUCT_FORMAT)
        self.assertNotIn('secret,pass', response.text)
        self.assertEqual(response.headers['Cache-Control'], 'no-store')
        legacy_params = await self.client.get(
            '/api/products', params={**self.params(), 'offset': 100, 'limit': 1}
        )
        self.assertEqual(legacy_params.json(), body)
        schema = (await self.client.get('/openapi.json')).json()
        parameters = schema['paths']['/api/products']['get'].get('parameters', [])
        self.assertFalse({'offset', 'limit'} & {param['name'] for param in parameters})
        async with self.database.connect() as connection:
            await connection.execute('UPDATE products SET active=0')
            await connection.commit()
        empty = await self.client.get('/api/products', params=self.params())
        self.assertEqual(empty.json(), {'items': []})

    async def test_concurrent_get_purchases_do_not_queue_extra_orders(self):
        started = asyncio.Event()
        release = asyncio.Event()
        checkout = self.database.api_checkout

        async def held_checkout(*args):
            started.set()
            await release.wait()
            return await checkout(*args)

        with patch.object(self.database, 'api_checkout', side_effect=held_checkout):
            first = asyncio.create_task(self.buy())
            try:
                await asyncio.wait_for(started.wait(), timeout=5)
                responses = await asyncio.gather(*(self.buy() for _ in range(3)))
            finally:
                release.set()
                completed = await asyncio.wait_for(first, timeout=5)
        responses.append(completed)
        self.assertEqual(
            sorted(response.status_code for response in responses), [200, 409, 409, 409]
        )
        for response in responses:
            if response.status_code == 409:
                self.assertEqual(response.json()['error']['code'], 'order_in_progress')
                self.assertEqual(response.headers['Retry-After'], '2')
        payloads = [response.json() for response in responses if response.status_code == 200]
        for body in payloads:
            self.assertEqual(
                set(body),
                {
                    'order_id',
                    'product_id',
                    'product_name',
                    'quantity',
                    'amount',
                    'format',
                    'accounts',
                },
            )
            self.assertRegex(body['order_id'], r'^ORD-[0-9]{8}-[A-Z0-9]{4}$')
            self.assertEqual(
                set(body['accounts'][0]),
                {field for field in INVENTORY_FIELDS if field != 'cookie'},
            )
            self.assertEqual(body['format'], DEFAULT_PRODUCT_FORMAT)
        self.assertEqual((await self.database.user(1))['balance'], 19880)
        self.assertEqual((await self.database.product(self.product_id))['stock'], 4)
        self.assertEqual(len(await self.database.history(1)), 1)

    async def test_repeated_get_purchase_creates_new_order(self):
        first = await self.buy()
        second = await self.buy()
        self.assertEqual((first.status_code, second.status_code), (200, 200))
        self.assertNotEqual(first.json()['order_id'], second.json()['order_id'])
        self.assertNotEqual(first.json()['accounts'], second.json()['accounts'])
        self.assertEqual((await self.database.user(1))['balance'], 19760)
        self.assertEqual((await self.database.product(self.product_id))['stock'], 3)
        schema = (await self.client.get('/openapi.json')).json()
        self.assertNotIn('idempotency', str(schema).lower())

    async def test_email_product_response_contains_only_graph_fields(self):
        product_format = 'Email|EmailPassword|RefreshToken|ClientId|EmailRecovery'
        product_id = await self.database.add_product(
            'Hotmail Graph',
            'Email Graph accounts',
            120,
            format=product_format,
            product_type='email-hotmail-graph',
        )
        imported = parse_inventory(
            b'mail@example.com|mail-password|refresh-token|client-id|recovery@example.com',
            product_format,
        )
        await self.database.add_inventory(product_id, imported)
        response = await self.client.get(
            '/api/buy',
            params={**self.params(), 'product_id': product_id, 'quantity': 1},
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.json()['accounts'][0],
            {
                'email': 'mail@example.com',
                'email_password': 'mail-password',
                'refresh_token': 'refresh-token',
                'client_id': 'client-id',
                'email_recovery': 'recovery@example.com',
            },
        )
        # Product types are no longer editable through set_product; simulate a legacy change.
        async with self.database.connect() as connection:
            await connection.execute(
                "UPDATE products SET product_type='default' WHERE id=?", (product_id,)
            )
            await connection.commit()
        await self.database.initialize()
        repeated = await self.client.get(
            '/api/order', params={**self.params(), 'order_id': response.json()['order_id']}
        )
        self.assertEqual(repeated.status_code, 200)
        self.assertEqual(repeated.json(), response.json())

    async def test_mixed_inventory_types_select_fields_for_each_account(self):
        product_id = await self.database.add_product(
            'Simple X', '', 120, format='Username|Password|TwoFA'
        )
        await self.database.add_inventory(
            product_id,
            [
                InventoryAccount(username='user1', password='pw1', two_fa='111111'),
                InventoryAccount(username='user2', password='pw2', two_fa='222222'),
            ],
        )
        response = await self.client.get(
            '/api/buy', params={**self.params(), 'product_id': product_id, 'quantity': 2}
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.json()['accounts'],
            [
                {'username': 'user1', 'password': 'pw1', 'two_fa': '111111'},
                {'username': 'user2', 'password': 'pw2', 'two_fa': '222222'},
            ],
        )

    async def test_failures_do_not_charge_or_reserve_stock(self):
        response = await self.buy(quantity=6)
        self.assertEqual(
            (response.status_code, response.json()['error']['code']), (409, 'out_of_stock')
        )
        response = await self.buy(max_unit_price=119)
        self.assertEqual(
            (response.status_code, response.json()['error']['code']), (409, 'price_limit_exceeded')
        )
        await self.database.set_product(self.product_id, price=30000)
        response = await self.buy()
        self.assertEqual(
            (response.status_code, response.json()['error']['code']), (402, 'insufficient_balance')
        )
        self.assertEqual((await self.database.user(1))['balance'], 20000)
        self.assertEqual((await self.database.product(self.product_id))['stock'], 5)
        async with self.database.connect() as connection:
            for table in ('quotes', 'orders'):
                row = await (await connection.execute(f'SELECT COUNT(*) FROM {table}')).fetchone()
                self.assertEqual(row[0], 0)

    async def test_request_validation_and_missing_product(self):
        for body in (
            {'quantity': 0},
            {'quantity': 101},
            {'quantity': True},
            {'quantity': 'abc'},
            {'quantity': 1.5},
            {'product_id': -1},
            {'max_unit_price': 0},
        ):
            response = await self.buy(**body)
            self.assertEqual(response.status_code, 422)
            self.assertEqual(set(response.json()), {'error'})
            self.assertEqual(set(response.json()['error']), {'code', 'message'})
            self.assertEqual(response.json()['error']['code'], 'invalid_request')
            self.assertNotIn(self.keys[1], response.text)
        self.assertEqual((await self.buy(product_id=99999)).status_code, 404)
        self.assertEqual((await self.database.user(1))['balance'], 20000)

    async def test_api_maximum_remains_100_even_when_stock_is_larger(self):
        await self.database.add_inventory(
            self.product_id,
            [InventoryAccount(username=f'bulk{index}', password='pw') for index in range(100)],
        )
        too_many = await self.buy(quantity=101)
        self.assertEqual(too_many.status_code, 422)
        self.assertEqual((await self.database.product(self.product_id))['stock'], 105)
        self.assertEqual((await self.database.user(1))['balance'], 20000)
        purchased = await self.buy(quantity=100)
        self.assertEqual(purchased.status_code, 200)
        self.assertEqual(purchased.json()['quantity'], 100)
        self.assertEqual(len(purchased.json()['accounts']), 100)
        self.assertEqual((await self.database.product(self.product_id))['stock'], 5)
        self.assertEqual((await self.database.user(1))['balance'], 8000)

    async def test_only_owner_can_retrieve_orders_and_histories_are_shared(self):
        purchased = (await self.buy()).json()
        obsolete = await self.client.get(
            '/api/order', params={**self.params(), 'order_code': purchased['order_id']}
        )
        self.assertEqual(obsolete.status_code, 422)
        response = await self.client.get(
            '/api/order', params={**self.params(2), 'order_id': purchased['order_id']}
        )
        self.assertEqual(response.status_code, 404)
        self.assertNotIn('secret,pass', response.text)
        internal_id = (await self.database.history(1))[0]['id']
        own = await self.client.get('/api/order', params={**self.params(), 'order_id': internal_id})
        self.assertEqual(own.json(), purchased)
        by_code = await self.client.get(
            '/api/order', params={**self.params(), 'order_id': purchased['order_id']}
        )
        self.assertEqual(by_code.json(), purchased)
        forbidden = await self.client.get(
            '/api/order', params={**self.params(2), 'order_id': purchased['order_id']}
        )
        self.assertEqual(forbidden.status_code, 404)
        self.assertNotIn('secret,pass', forbidden.text)
        rows = await self.client.get('/api/orders', params=self.params())
        self.assertEqual(set(rows.json()), {'items', 'has_more'})
        self.assertEqual(
            set(rows.json()['items'][0]),
            {'order_id', 'product_id', 'product_name', 'quantity', 'amount'},
        )
        self.assertEqual(rows.json()['items'][0]['order_id'], purchased['order_id'])
        self.assertNotIn('accounts', rows.json()['items'][0])
        self.assertEqual(
            (await self.client.get('/api/orders', params=self.params(2))).json()['items'], []
        )

    async def test_legacy_key_is_upgraded_once_and_fixed_key_is_not_stored_in_plaintext(self):
        old_key = 'sk_live_' + 'a' * 43
        async with self.database.connect() as connection:
            await connection.execute(
                'UPDATE api_keys SET key_hash=?, key_ciphertext=NULL WHERE user_id=1',
                (hash_api_key(old_key),),
            )
            await connection.commit()
        self.keys[1] = await self.database.get_or_create_api_key(1)
        self.assertRegex(self.keys[1], r'^sk_[A-Za-z0-9_-]{43}$')
        self.assertEqual(await self.database.get_or_create_api_key(1), self.keys[1])
        response = await self.client.get('/api/balance', params={'api_key': old_key})
        self.assertEqual(response.status_code, 401)
        with self.assertRaises(ShopError) as ctx:
            await self.database.api_checkout(hash_api_key(old_key), self.product_id, 1)
        self.assertEqual(ctx.exception.status_code, 401)
        self.assertEqual(
            (await self.client.get('/api/balance', params=self.params())).status_code, 200
        )
        async with self.database.connect() as connection:
            row = await (
                await connection.execute('SELECT * FROM api_keys WHERE user_id=1')
            ).fetchone()
            self.assertEqual(row['key_hash'], hash_api_key(self.keys[1]))
            self.assertTrue(row['key_ciphertext'])
            self.assertNotIn(self.keys[1], str(tuple(row)))
            self.assertNotIn(old_key, str(tuple(row)))

    async def test_api_and_telegram_cannot_buy_same_last_account(self):
        # Four prior purchases leave one account for the simultaneous requests.
        await self.buy(quantity=4)
        quote = await self.database.create_quote(2, self.product_id, 1)
        api_response, telegram_result = await asyncio.gather(
            self.buy(),
            self.database.checkout(2, quote['token']),
            return_exceptions=True,
        )
        if isinstance(telegram_result, ShopError):
            self.assertEqual(api_response.status_code, 200)
        else:
            self.assertEqual(api_response.status_code, 409)
        self.assertEqual((await self.database.product(self.product_id))['stock'], 0)
        self.assertEqual(
            sum([(await self.database.user(user_id))['balance'] for user_id in (1, 2)]), 39400
        )


if __name__ == '__main__':
    unittest.main()
