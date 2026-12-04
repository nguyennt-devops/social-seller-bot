import asyncio
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import AsyncMock, patch
from uuid import uuid4

import httpx
from aiogram.exceptions import TelegramNetworkError
from aiogram.methods import SendDocument

from app.api.app_factory import create_app
from app.core.config import Config
from app.core.errors import ShopError
from app.storage.database import Database


class AdminApiTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.database = Database(str(Path(self.temp.name) / 'shop.db'))
        await self.database.initialize()
        self.keys = {}
        for user_id in (1, 999):
            await self.database.ensure_user(user_id, f'user{user_id}', f'User {user_id}')
            self.keys[user_id] = await self.database.get_or_create_api_key(user_id)
        self.configuration = Config(bot_token='123456:TEST_ONLY', admin_ids=frozenset({999}))
        self.notifier = AsyncMock()
        self.app = create_app(
            self.configuration, self.database, notify_topup_decision=self.notifier
        )
        self.client = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=self.app), base_url='http://test'
        )
        self.auth = {'Authorization': 'Bearer ' + self.keys[999]}
        self.product_id = await self.database.add_product(
            'Mail', 'Description', 25000, format='Email|Password'
        )

    async def asyncTearDown(self):
        await self.client.aclose()
        self.temp.cleanup()

    async def test_all_admin_endpoints_require_admin_identity(self):
        operations = [
            ('POST', '/auth/verify', None),
            ('GET', '/auth/session', None),
            ('GET', '/overview', None),
            ('GET', '/products', None),
            ('GET', '/orders', None),
            ('GET', '/topups', None),
            ('GET', '/payment-issues', None),
            ('POST', '/products', {'name': 'Test', 'price': 1}),
            ('DELETE', f'/products/{self.product_id}', None),
            (
                'PATCH',
                f'/products/{self.product_id}',
                {
                    'price': 1,
                    'active': True,
                    'format': 'Email|Password',
                    'product_type': 'default',
                },
            ),
            ('GET', f'/products/{self.product_id}/inventory', None),
            ('DELETE', f'/products/{self.product_id}/inventory', None),
            ('POST', '/topups/1/decision', {'approve': True}),
            (
                'PATCH',
                '/settings/bank',
                {
                    'bank_name': 'ACB',
                    'bank_account': '0012345',
                    'bank_owner': 'SHOP',
                    'pay2s_gateway': 'ACB',
                    'bank_topups_enabled': True,
                },
            ),
        ]
        for method, path, body in operations:
            for headers, expected in (
                ({}, 401),
                ({'Authorization': 'Bearer invalid'}, 401),
                ({'Authorization': 'Bearer ' + self.keys[1]}, 403),
            ):
                response = await self.client.request(
                    method, '/api/admin' + path, headers=headers, json=body
                )
                self.assertEqual(response.status_code, expected, response.text)
        for headers, expected in (({}, 401), ({'Authorization': 'Bearer ' + self.keys[1]}, 403)):
            response = await self.client.post(
                f'/api/admin/products/{self.product_id}/inventory',
                content=b'a@b.com|pw',
                headers={**headers, 'X-Product-Format': 'Email|Password'},
            )
            self.assertEqual(response.status_code, expected)
        self.assertEqual(len(await self.database.products(False, limit=-1)), 1)

    async def test_orders_search_filter_and_paginate_without_inventory_credentials(self):
        await self.upload(b'first@example.com|sample-secret\nsecond@example.com|sample-secret')
        topup = await self.database.create_topup(1, 100000)
        await self.database.process_topup(topup['id'], 999, True)
        orders = []
        for _ in range(2):
            quote = await self.database.create_quote(1, self.product_id, 1)
            orders.append(await self.database.checkout(1, quote['token']))
        await self.database.mark_delivered(orders[0]['id'])

        path = '/api/admin/orders'
        first = await self.client.get(path, params={'limit': 1, 'q': '@user1'}, headers=self.auth)
        self.assertEqual(first.status_code, 200, first.text)
        self.assertNotIn('sample-secret', first.text)
        self.assertEqual(first.json()['total'], 2)
        self.assertTrue(first.json()['has_more'])
        self.assertEqual(first.json()['items'][0]['order_id'], orders[1]['order_id'])
        next_page = await self.client.get(path, params={'limit': 1, 'offset': 1}, headers=self.auth)
        self.assertFalse(next_page.json()['has_more'])
        self.assertEqual(next_page.json()['items'][0]['order_id'], orders[0]['order_id'])
        for status, order in zip(('delivered', 'undelivered'), orders):
            filtered = await self.client.get(
                path, params={'status': status, 'q': order['order_id'].lower()}, headers=self.auth
            )
            self.assertEqual(filtered.json()['total'], 1)
            self.assertEqual(filtered.json()['items'][0]['order_id'], order['order_id'])

    async def test_warranty_reserves_stock_without_debit_and_retries_the_same_order(self):
        self.app.state.warranty_bot = AsyncMock()
        send = self.app.state.warranty_bot.send_document
        send.side_effect = [
            TelegramNetworkError(
                method=SendDocument(chat_id=1, document='test'), message='offline'
            ),
            None,
        ]
        response = await self.upload(
            b'one@example.com|secret\ntwo@example.com|secret\nthree@example.com|secret'
        )
        self.assertEqual(response.status_code, 200)
        topup = await self.database.create_topup(1, 100000)
        await self.database.process_topup(topup['id'], 999, True)
        quote = await self.database.create_quote(1, self.product_id, 2)
        original = await self.database.checkout(1, quote['token'])
        path = f'/api/admin/orders/{original["order_id"]}/warranty'
        request = {'quantity': 1, 'request_id': str(uuid4())}
        denied = await self.client.post(path, json=request, headers=self.auth)
        self.assertEqual(denied.status_code, 409)
        self.assertEqual(denied.json()['error']['code'], 'out_of_stock')
        send.assert_not_awaited()
        await self.upload(b'four@example.com|secret\nfive@example.com|secret')
        first = await self.client.post(path, json=request, headers=self.auth)
        self.assertEqual(first.status_code, 200, first.text)
        code = first.json()['order_id']
        self.assertFalse(first.json()['delivered'])
        self.assertEqual(
            (await self.client.post(path, json=request, headers=self.auth)).json(),
            {'order_id': code, 'delivered': True},
        )
        self.assertEqual(
            (
                await self.client.post(
                    f'/api/admin/orders/{code}/warranty/retry', headers=self.auth
                )
            ).json(),
            {'order_id': code, 'delivered': True},
        )
        self.assertEqual([attempt.args[0] for attempt in send.await_args_list], [1, 1])
        sent = send.await_args.kwargs
        self.assertIn('<b>Đơn Bảo Hành!</b>', sent['caption'])
        self.assertIn(original['order_id'], sent['caption'])
        self.assertIn(code, sent['caption'])
        self.assertNotIn('Chi phí', sent['caption'])
        self.assertEqual(sent['reply_markup'].inline_keyboard[0][0].callback_data, 'menu:home')
        replacement, accounts = await self.database.order(code, 1)
        self.assertEqual((replacement['amount'], replacement['quantity'], len(accounts)), (0, 1, 1))
        self.assertEqual((await self.database.user(1))['balance'], 50000)
        self.assertEqual((await self.database.product(self.product_id))['stock'], 2)
        listing = (await self.client.get('/api/admin/orders', headers=self.auth)).json()['items']
        self.assertEqual(listing[0]['original_order_id'], original['order_id'])
        self.assertEqual(listing[1]['warranty_remaining'], 1)
        excessive = await self.client.post(
            path, json={'quantity': 2, 'request_id': str(uuid4())}, headers=self.auth
        )
        self.assertEqual(excessive.json()['error']['code'], 'warranty_quantity')

    async def test_verify_accepts_only_an_existing_admin_key(self):
        response = await self.client.post('/api/admin/auth/verify', headers=self.auth)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {'verified': True, 'role': 'admin', 'admin_id': 999})
        self.assertEqual(response.headers['cache-control'], 'no-store')
        for headers in (
            {'Authorization': 'Bearer sk_' + 'A' * 43},
            {'Authorization': 'Basic ' + self.keys[999]},
        ):
            response = await self.client.post('/api/admin/auth/verify', headers=headers)
            self.assertEqual(response.status_code, 401)
            self.assertNotIn('verified', response.json())
        response = await self.client.post(
            '/api/admin/auth/verify',
            params={
                'api_key': self.keys[999],
                'admin_id': 999,
            },
        )
        self.assertEqual(response.status_code, 401)

    async def test_bank_settings_persist_and_do_not_overwrite_usdt(self):
        body = {
            'bank_name': ' ACB ',
            'bank_account': '0012345',
            'bank_owner': ' SHOP OWNER ',
            'pay2s_gateway': 'acb',
            'bank_topups_enabled': True,
        }
        response = await self.client.patch('/api/admin/settings/bank', json=body, headers=self.auth)
        self.assertEqual(response.status_code, 200, response.text)
        settings = response.json()
        self.assertEqual(settings['bank_account'], '0012345')
        self.assertEqual(settings['pay2s_gateway'], 'ACB')
        self.assertEqual(settings['bank_owner'], 'SHOP OWNER')
        self.assertTrue(settings['bank_topups_enabled'])
        await self.client.patch(
            '/api/admin/settings',
            headers=self.auth,
            json={
                'usdt_vnd_rate': 27000,
                'usdt_bep20_wallet': '0x' + '1' * 40,
                'usdt_bep20_enabled': True,
            },
        )
        overview = (await self.client.get('/api/admin/overview', headers=self.auth)).json()
        self.assertEqual(overview['settings']['bank_account'], '0012345')
        self.assertEqual(overview['settings']['usdt_vnd_rate'], 27000)
        restarted = Database(self.database.path)
        self.assertEqual(
            (await restarted.payment_settings(self.configuration))['bank_account'], '0012345'
        )
        self.assertNotIn('pay2s_webhook_token', overview['settings'])

    async def test_bank_settings_validate_before_writing(self):
        valid = {
            'bank_name': 'ACB',
            'bank_account': '0012345',
            'bank_owner': 'SHOP',
            'pay2s_gateway': 'ACB',
            'bank_topups_enabled': True,
        }
        for changes in (
            {'bank_account': ''},
            {'bank_owner': '  '},
            {'pay2s_gateway': ''},
            {'bank_account': '123 456'},
            {'bank_topups_enabled': 'true'},
            {'pay2s_webhook_token': 'must-not-be-accepted'},
        ):
            response = await self.client.patch(
                '/api/admin/settings/bank',
                json={**valid, **changes},
                headers=self.auth,
            )
            self.assertEqual(response.status_code, 422, response.text)
        self.assertNotIn('bank_account', await self.database.get_settings())
        response = await self.client.patch(
            '/api/admin/settings/bank',
            json={**valid, 'bank_topups_enabled': False},
            headers=self.auth,
        )
        self.assertEqual(response.status_code, 200)
        self.assertFalse(
            (await self.database.payment_settings(self.configuration))['bank_topups_enabled']
        )

    async def test_verify_rejects_admin_after_key_revocation(self):
        async with self.database.connect() as connection:
            await connection.execute('DELETE FROM api_keys WHERE user_id=?', (999,))
            await connection.commit()
        response = await self.client.post('/api/admin/auth/verify', headers=self.auth)
        self.assertEqual(response.status_code, 401)

    async def test_admin_rights_are_rechecked_after_removal(self):
        app = create_app(replace(self.configuration, admin_ids=frozenset({777})), self.database)
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app), base_url='http://test'
        ) as client:
            response = await client.get('/api/admin/overview', headers=self.auth)
            self.assertEqual(response.status_code, 403)
            response = await client.post('/api/admin/auth/verify', headers=self.auth)
            self.assertEqual(response.status_code, 403)

    async def test_create_edit_hidden_products_and_invalid_format(self):
        response = await self.client.post(
            '/api/admin/products',
            headers=self.auth,
            json={
                'name': 'New mail',
                'description': 'Test',
                'price': 15000,
                'format': 'Email|Password',
            },
        )
        self.assertEqual(response.status_code, 201, response.text)
        product_id = response.json()['id']
        # The type is fixed server-side at creation and cannot be supplied by clients.
        self.assertEqual((await self.database.product(product_id))['product_type'], 'default')
        rejected = await self.client.post(
            '/api/admin/products',
            headers=self.auth,
            json={
                'name': 'Typed mail',
                'price': 15000,
                'format': 'Email|Password',
                'product_type': 'email-hotmail',
            },
        )
        self.assertEqual(rejected.status_code, 422, rejected.text)
        changes = {
            'name': 'Renamed mail',
            'price': 20000,
            'active': False,
            'format': 'Email|Password',
        }
        response = await self.client.patch(
            f'/api/admin/products/{product_id}', headers=self.auth, json=changes
        )
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()['active'], 0)
        self.assertEqual(response.json()['name'], 'Renamed mail')
        self.assertEqual(response.json()['product_type'], 'default')
        products = (await self.client.get('/api/admin/products', headers=self.auth)).json()['items']
        self.assertEqual(len(products), 2)
        for update in (
            {'format': 'Unknown'},
            {'price': 0},
            {'price': '20000'},
            {'name': ' '},
            {'product_type': 'email'},
        ):
            response = await self.client.patch(
                f'/api/admin/products/{product_id}', headers=self.auth, json={**changes, **update}
            )
            self.assertGreaterEqual(response.status_code, 400)
        self.assertEqual((await self.database.product(product_id))['price'], 20000)

    async def test_visibility_and_product_details_can_be_updated_independently(self):
        path = f'/api/admin/products/{self.product_id}'
        async with self.database.connect() as connection:
            await connection.execute('ALTER TABLE products ADD COLUMN cookie TEXT')
            await connection.execute(
                'UPDATE products SET cookie=? WHERE id=?', ('sample-cookie', self.product_id)
            )
            await connection.commit()
        original = dict(await self.database.product(self.product_id))
        self.assertEqual(original.pop('cookie'), 'sample-cookie')
        response = await self.client.get('/api/admin/products', headers=self.auth)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()['items'], [original])

        response = await self.client.patch(path, headers=self.auth, json={'active': False})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json(), {**original, 'active': 0})
        self.assertEqual(await self.database.products(), [])

        details = {'name': 'Renamed product', 'price': 30000, 'format': 'Email|Password'}
        response = await self.client.patch(path, headers=self.auth, json=details)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json(), {**original, **details, 'active': 0})

        for invalid in ({}, {'active': None}):
            response = await self.client.patch(path, headers=self.auth, json=invalid)
            self.assertEqual(response.status_code, 422, response.text)

        response = await self.client.patch(path, headers=self.auth, json={'active': True})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json(), {**original, **details, 'active': 1})
        self.assertEqual([row['id'] for row in await self.database.products()], [self.product_id])

    async def upload(self, content, format='Email|Password', headers=None):
        return await self.client.post(
            f'/api/admin/products/{self.product_id}/inventory',
            content=content,
            headers={**self.auth, 'X-Product-Format': format, **(headers or {})},
        )

    async def test_import_skips_duplicates_and_does_not_expose_credentials(self):
        response = await self.upload(
            b'a@example.com|secret\na@example.com|secret\nb@example.com|pass'
        )
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json(), {'added': 2, 'skipped': 1})
        self.assertEqual((await self.upload(b'a@example.com|secret')).json()['skipped'], 1)
        self.assertEqual((await self.database.product(self.product_id))['stock'], 2)
        overview = await self.client.get('/api/admin/overview', headers=self.auth)
        self.assertEqual(overview.json()['stats']['stock'], 2)
        self.assertNotIn('secret', overview.text)
        self.assertNotIn(self.configuration.bot_token, overview.text)
        self.assertNotIn(self.keys[999], overview.text)

    async def test_product_format_accepts_cookie_and_preserves_it_in_txt(self):
        path = f'/api/admin/products/{self.product_id}'
        product_format = (
            'Username|Password|TwoFA|Email|EmailPassword|RefreshToken|ClientId|EmailRecovery|Cookie'
        )
        response = await self.client.patch(path, headers=self.auth, json={'format': product_format})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()['format'], product_format)

        row = b'example|pw|123456|test@example.com|mail-pw|refresh|client|recovery@example.com|cookie=value\n'
        response = await self.upload(row, format=product_format)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json(), {'added': 1, 'skipped': 0})
        response = await self.client.get(f'{path}/inventory', headers=self.auth)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.content, row)

        full_format = product_format + '|PasswordRecovery'
        response = await self.client.patch(path, headers=self.auth, json={'format': full_format})
        self.assertEqual(response.status_code, 200, response.text)

    async def test_bad_import_is_atomic_and_stale_format_is_rejected(self):
        for content in (b'a@example.com|secret\nbad line', b'Email|Password', b'\xff', b''):
            response = await self.upload(content)
            self.assertGreaterEqual(response.status_code, 400)
            self.assertEqual((await self.database.product(self.product_id))['stock'], 0)
        await self.database.set_product(self.product_id, format='Email|Password|ClientId')
        response = await self.upload(b'a@example.com|secret')
        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.json()['error']['code'], 'format_changed')
        self.assertEqual((await self.database.product(self.product_id))['stock'], 0)

    async def test_unsold_inventory_can_be_exported_and_cleared_without_touching_sold_rows(self):
        empty = await self.client.get(
            f'/api/admin/products/{self.product_id}/inventory', headers=self.auth
        )
        self.assertEqual(empty.status_code, 422)
        self.assertEqual(empty.json()['error']['code'], 'empty_stock')
        self.assertEqual(
            (
                await self.client.delete(
                    f'/api/admin/products/{self.product_id}/inventory', headers=self.auth
                )
            ).status_code,
            422,
        )
        self.assertEqual(
            (
                await self.client.get('/api/admin/products/999/inventory', headers=self.auth)
            ).status_code,
            404,
        )
        stock_format = (
            'Username|Password|TwoFA|Email|EmailPassword|RefreshToken|ClientId|EmailRecovery'
        )
        await self.database.set_product(self.product_id, format=stock_format)
        response = await self.upload(
            b'|sold-secret||sold@example.com||||\n'
            b'| keep-secret ||keep@example.com||||\n'
            b'also|also-secret|001234|also@example.com|mail-pw|token|client|recover@example.com',
            format=stock_format,
        )
        self.assertEqual(response.status_code, 200, response.text)
        topup = await self.database.create_topup(1, 100000)
        await self.database.process_topup(topup['id'], 999, True)
        quote = await self.database.create_quote(1, self.product_id, 1)
        order = await self.database.checkout(1, quote['token'])
        response = await self.client.get(
            f'/api/admin/products/{self.product_id}/inventory', headers=self.auth
        )
        self.assertEqual(response.status_code, 200, response.text)
        self.assertIn('text/plain', response.headers['content-type'])
        self.assertIn('attachment', response.headers['content-disposition'])
        self.assertIn(f'kho-{self.product_id}.txt', response.headers['content-disposition'])
        self.assertIn('chua-ban.txt', response.headers['content-disposition'])
        self.assertEqual(
            response.content,
            b' keep-secret |keep@example.com\n'
            b'also|also-secret|001234|also@example.com|mail-pw|token|client|recover@example.com\n',
        )
        self.assertNotIn(b'sold-secret', response.content)
        self.assertEqual((await self.database.product(self.product_id))['stock'], 2)
        deleted = await self.client.delete(
            f'/api/admin/products/{self.product_id}/inventory', headers=self.auth
        )
        self.assertEqual(deleted.status_code, 200, deleted.text)
        self.assertEqual(deleted.json(), {'deleted': 2})
        self.assertEqual((await self.database.product(self.product_id))['stock'], 0)
        async with self.database.connect() as connection:
            remaining = await (
                await connection.execute(
                    'SELECT email, order_id FROM inventory WHERE product_id=?', (self.product_id,)
                )
            ).fetchall()
        self.assertEqual(len(remaining), 1)
        self.assertEqual(remaining[0]['email'], 'sold@example.com')
        self.assertEqual(remaining[0]['order_id'], order['id'])
        self.assertEqual(
            (
                await self.client.get(
                    f'/api/admin/products/{self.product_id}/inventory', headers=self.auth
                )
            ).status_code,
            422,
        )
        self.assertEqual(
            (
                await self.client.delete(
                    f'/api/admin/products/{self.product_id}/inventory', headers=self.auth
                )
            ).status_code,
            422,
        )
        await self.database.delete_product(self.product_id)
        self.assertEqual(
            (
                await self.client.get(
                    f'/api/admin/products/{self.product_id}/inventory', headers=self.auth
                )
            ).status_code,
            404,
        )

    async def test_clear_unsold_inventory_requires_csrf_header_for_cookie_session(self):
        await self.upload(b'keep@example.com|keep-secret')
        await self.client.post('/api/admin/auth/verify', headers=self.auth)
        path = f'/api/admin/products/{self.product_id}/inventory'
        self.assertEqual((await self.client.get(path)).status_code, 200)
        self.assertEqual((await self.client.delete(path)).status_code, 403)
        self.assertEqual(
            (
                await self.client.delete(
                    path,
                    headers={
                        'X-Bot-Manager-Request': '1',
                        'Origin': 'https://different.example',
                    },
                )
            ).status_code,
            403,
        )
        self.assertEqual((await self.database.product(self.product_id))['stock'], 1)
        self.assertEqual(
            (
                await self.client.delete(
                    path,
                    headers={
                        'X-Bot-Manager-Request': '1',
                        'Origin': 'http://test',
                    },
                )
            ).status_code,
            200,
        )
        self.assertEqual((await self.database.product(self.product_id))['stock'], 0)

    async def test_delete_preserves_purchased_orders_and_blocks_sales_and_imports(self):
        await self.upload(b'a@example.com|secret\nb@example.com|pass')
        topup = await self.database.create_topup(1, 100000)
        await self.database.process_topup(topup['id'], 999, True)
        quote = await self.database.create_quote(1, self.product_id, 1)
        order = await self.database.checkout(1, quote['token'])
        pending = await self.database.create_quote(1, self.product_id, 1)
        balance = (await self.database.user(1))['balance']
        before = await self.database.order(order['id'], 1)

        response = await self.client.delete(
            f'/api/admin/products/{self.product_id}', headers=self.auth
        )
        self.assertEqual(response.status_code, 204)
        self.assertEqual(response.content, b'')
        self.assertIsNone(await self.database.product(self.product_id))
        self.assertEqual(await self.database.products(False, limit=-1), [])
        self.assertEqual(await self.database.products(True, limit=-1), [])
        after = await self.database.order(order['id'], 1)
        self.assertEqual(dict(before[0]), dict(after[0]))
        self.assertEqual([tuple(row) for row in before[1]], [tuple(row) for row in after[1]])
        self.assertEqual((await self.database.checkout(1, quote['token']))['id'], order['id'])
        with self.assertRaises(ShopError):
            await self.database.checkout(1, pending['token'])
        with self.assertRaises(ShopError):
            await self.database.create_quote(1, self.product_id, 1)
        with self.assertRaises(ShopError):
            await self.database.set_product(self.product_id, active=True)
        self.assertGreaterEqual((await self.upload(b'new@example.com|pw')).status_code, 400)
        purchase = await self.client.get(
            '/api/buy',
            params={
                'api_key': self.keys[1],
                'product_id': self.product_id,
                'quantity': 1,
            },
        )
        self.assertEqual(purchase.status_code, 404)
        self.assertEqual((await self.database.user(1))['balance'], balance)
        stats = (await self.client.get('/api/admin/overview', headers=self.auth)).json()['stats']
        self.assertEqual((stats['products'], stats['active_products'], stats['stock']), (0, 0, 0))
        self.assertEqual((stats['orders'], stats['revenue']), (1, 25000))
        async with self.database.connect() as connection:
            self.assertEqual(
                (await (await connection.execute('SELECT COUNT(*) FROM inventory')).fetchone())[0],
                2,
            )
            self.assertEqual(
                await (await connection.execute('PRAGMA foreign_key_check')).fetchall(), []
            )
        self.assertEqual(
            (
                await self.client.delete(
                    f'/api/admin/products/{self.product_id}', headers=self.auth
                )
            ).status_code,
            404,
        )

    async def test_delete_requires_csrf_header_for_cookie_session(self):
        await self.client.post('/api/admin/auth/verify', headers=self.auth)
        path = f'/api/admin/products/{self.product_id}'
        self.assertEqual((await self.client.delete(path)).status_code, 403)
        self.assertEqual(
            (
                await self.client.delete(
                    path,
                    headers={
                        'X-Bot-Manager-Request': '1',
                        'Origin': 'https://different.example',
                    },
                )
            ).status_code,
            403,
        )
        self.assertIsNotNone(await self.database.product(self.product_id))
        self.assertEqual(
            (
                await self.client.delete(
                    path,
                    headers={
                        'X-Bot-Manager-Request': '1',
                        'Origin': 'http://test',
                    },
                )
            ).status_code,
            204,
        )

    async def test_existing_database_gains_deletion_field_without_losing_products(self):
        async with self.database.connect() as connection:
            await connection.execute('ALTER TABLE products DROP COLUMN deleted_at')
            await connection.commit()
        reopened = Database(self.database.path)
        await reopened.initialize()
        product = await reopened.product(self.product_id)
        self.assertEqual(product['name'], 'Mail')
        self.assertIsNone(product['deleted_at'])
        await reopened.delete_product(self.product_id)
        await reopened.initialize()
        self.assertIsNone(await reopened.product(self.product_id))

    async def test_import_file_size_limit_accepts_more_than_twenty_thousand_rows(self):
        setting_key = 'inventory_import_max_mb'
        self.assertEqual((await self.database.get_settings())[setting_key], '10')
        file_limit = 10 * 1024 * 1024
        account_count = 25_000
        row_width, longer_rows = divmod(file_limit, account_count)
        rows = []
        for index in range(account_count):
            prefix = f'account{index:05d}@example.com|'.encode()
            length = row_width + (index < longer_rows) - len(prefix) - 1
            rows.append(prefix + b'x' * length + b'\n')
        content = b''.join(rows)
        self.assertEqual(len(content), file_limit)

        async def oversized_file():
            yield content
            yield b'\n'

        response = await self.upload(oversized_file())
        self.assertEqual(response.status_code, 413, response.text)
        self.assertEqual(response.json()['error']['code'], 'file_too_large')

        await self.database.set_settings({setting_key: '5'})
        response = await self.upload(content)
        self.assertEqual(response.status_code, 413, response.text)
        self.assertIn('5 MB', response.json()['error']['message'])

        self.assertEqual((await self.database.product(self.product_id))['stock'], 0)

        await self.database.set_settings({setting_key: '10'})
        response = await self.upload(content)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json(), {'added': account_count, 'skipped': 0})
        self.assertEqual((await self.database.product(self.product_id))['stock'], account_count)

        await self.database.set_settings({setting_key: '11'})
        await self.database.initialize()
        overview = await self.client.get('/api/admin/overview', headers=self.auth)
        self.assertEqual(overview.json()['settings'][setting_key], 11)
        response = await self.upload(oversized_file())
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json(), {'added': 0, 'skipped': account_count})

        await self.database.set_settings({setting_key: 'invalid'})
        self.assertEqual(await self.database.inventory_import_max_mb(), 10)

    async def test_approve_twice_credits_once_and_records_admin(self):
        topup = await self.database.create_topup(1, 20000)
        responses = await asyncio.gather(
            *[
                self.client.post(
                    f'/api/admin/topups/{topup["id"]}/decision',
                    headers=self.auth,
                    json={'approve': True},
                )
                for _ in range(2)
            ]
        )
        self.assertEqual(sum(response.status_code == 200 for response in responses), 1)
        self.assertEqual((await self.database.user(1))['balance'], 20000)
        self.notifier.assert_awaited_once_with(1, 20000, topup['reference'], True)
        row = (await self.database.topups(user_id=1))[0]
        self.assertEqual(row['processed_by'], 999)
        self.assertEqual(row['status'], 'approved')

    async def test_reject_notifies_without_crediting_and_notification_failure_is_safe(self):
        topup = await self.database.create_topup(1, 20000)
        self.notifier.side_effect = RuntimeError('offline')
        response = await self.client.post(
            f'/api/admin/topups/{topup["id"]}/decision', headers=self.auth, json={'approve': False}
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual((await self.database.user(1))['balance'], 0)
        self.assertEqual((await self.database.topups(user_id=1))[0]['status'], 'rejected')
        self.notifier.assert_awaited_once_with(1, 20000, topup['reference'], False)

    async def test_topup_pagination_and_expiration(self):
        for user_id in range(10, 32):
            await self.database.ensure_user(user_id, '', 'Customer')
            await self.database.create_topup(user_id, 10000)
        first = (await self.client.get('/api/admin/topups', headers=self.auth)).json()
        second = (await self.client.get('/api/admin/topups?offset=20', headers=self.auth)).json()
        self.assertEqual(len(first['items']), 20)
        self.assertTrue(first['has_more'])
        self.assertEqual(len(second['items']), 2)
        self.assertFalse(second['has_more'])
        async with self.database.connect() as connection:
            await connection.execute('UPDATE topups SET expires_at=1')
            await connection.commit()
        self.assertEqual(
            (await self.client.get('/api/admin/topups', headers=self.auth)).json()['items'], []
        )
        self.assertEqual(
            (await self.client.get('/api/admin/overview', headers=self.auth)).json()['stats'][
                'pending_topups'
            ],
            0,
        )

    async def test_admin_routes_are_separate_from_customer_swagger(self):
        schema = (await self.client.get('/openapi.json')).json()
        self.assertFalse(any('/admin' in path for path in schema['paths']))
        frontend = Path(self.temp.name) / 'frontend'
        frontend.mkdir()
        with patch('app.api.admin_routes.ASSETS', frontend):
            self.assertEqual((await self.client.get('/admin')).status_code, 503)
            (frontend / 'index.html').write_text(
                '<html><script src="/admin/assets/index.js"></script></html>', encoding='utf-8'
            )
            response = await self.client.get('/admin')
            self.assertEqual(response.status_code, 200)
            self.assertIn('/admin/assets/', response.text)
            self.assertEqual(response.headers['cache-control'], 'no-store')

    async def test_overview_revenue_periods_and_invalid_period(self):
        for period, count in [('12months', 12), ('7days', 7), ('24hours', 24)]:
            response = await self.client.get(
                '/api/admin/overview', params={'period': period}, headers=self.auth
            )
            self.assertEqual(response.status_code, 200)
            body = response.json()
            self.assertEqual(body['chart']['period'], period)
            self.assertEqual(len(body['chart']['points']), count)
            self.assertEqual(len(body['daily']), 7)
        invalid = await self.client.get('/api/admin/overview?period=invalid', headers=self.auth)
        self.assertEqual(invalid.status_code, 422)

    async def test_admin_path_routes_serve_the_app_without_swallowing_assets_or_api(self):
        frontend = Path(self.temp.name) / 'frontend'
        frontend.mkdir()
        (frontend / 'index.html').write_text(
            '<html><script src="/admin/assets/index.js"></script></html>', encoding='utf-8'
        )
        with patch('app.api.admin_routes.ASSETS', frontend):
            for path in ('overview', 'products', 'inventory', 'orders', 'transactions', 'settings'):
                response = await self.client.get(f'/admin/{path}')
                self.assertEqual(response.status_code, 200)
                self.assertIn('/admin/assets/index.js', response.text)
                self.assertIn('text/html', response.headers['content-type'])
            self.assertEqual((await self.client.get('/admin/not-a-page')).status_code, 404)
            self.assertEqual((await self.client.get('/admin/assets/missing.js')).status_code, 404)
            protected = await self.client.get('/api/admin/products')
            self.assertEqual(protected.status_code, 401)

    async def test_http_only_session_restores_access_after_server_recreation(self):
        response = await self.client.post('/api/admin/auth/verify', headers=self.auth)
        cookie_header = response.headers['set-cookie']
        self.assertIn('HttpOnly', cookie_header)
        self.assertIn('SameSite=strict', cookie_header)
        self.assertIn('Max-Age=2592000', cookie_header)
        self.assertIn('Path=/api/admin', cookie_header)
        token = self.client.cookies['bot_manager_session']
        self.assertNotIn(self.keys[999], cookie_header)
        self.assertNotIn(token, response.text)
        async with self.database.connect() as connection:
            stored = await (await connection.execute('SELECT * FROM admin_web_sessions')).fetchone()
            self.assertNotEqual(stored['session_hash'], token)
            self.assertNotIn(self.keys[999], str(dict(stored)))
        restarted_database = Database(self.database.path)
        await restarted_database.initialize()
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(create_app(self.configuration, restarted_database)),
            base_url='http://test',
            cookies=self.client.cookies,
        ) as client:
            response = await client.get('/api/admin/auth/session')
            self.assertEqual(response.json(), {'verified': True, 'role': 'admin', 'admin_id': 999})
            self.assertEqual((await client.get('/api/admin/products')).status_code, 200)

    async def test_cookie_mutations_require_csrf_header_and_matching_origin(self):
        await self.client.post('/api/admin/auth/verify', headers=self.auth)
        body = {'name': 'New', 'price': 15000, 'format': 'Email|Password'}
        self.assertEqual(
            (await self.client.post('/api/admin/products', json=body)).status_code, 403
        )
        response = await self.client.post(
            '/api/admin/products',
            json=body,
            headers={
                'X-Bot-Manager-Request': '1',
                'Origin': 'https://evil.example',
            },
        )
        self.assertEqual(response.status_code, 403)
        response = await self.client.post(
            '/api/admin/products',
            json=body,
            headers={
                'X-Bot-Manager-Request': '1',
                'Origin': 'http://test',
            },
        )
        self.assertEqual(response.status_code, 201)
        response = await self.client.post(
            '/api/admin/auth/verify',
            headers={
                **self.auth,
                'Origin': 'https://evil.example',
            },
        )
        self.assertEqual(response.status_code, 403)

    async def test_cookie_session_expires_and_cannot_bypass_removed_admin(self):
        await self.client.post('/api/admin/auth/verify', headers=self.auth)
        app = create_app(replace(self.configuration, admin_ids=frozenset({123})), self.database)
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app), base_url='http://test', cookies=self.client.cookies
        ) as client:
            self.assertEqual((await client.get('/api/admin/auth/session')).status_code, 403)
        async with self.database.connect() as connection:
            await connection.execute('UPDATE admin_web_sessions SET expires_at=1')
            await connection.commit()
        self.assertEqual((await self.client.get('/api/admin/auth/session')).status_code, 401)

    async def test_logout_revokes_the_session_on_the_server(self):
        await self.client.post('/api/admin/auth/verify', headers=self.auth)
        old_cookie = self.client.cookies['bot_manager_session']
        self.assertEqual((await self.client.post('/api/admin/auth/logout')).status_code, 403)
        response = await self.client.post(
            '/api/admin/auth/logout', headers={'X-Bot-Manager-Request': '1'}
        )
        self.assertEqual(response.status_code, 204)
        self.assertNotIn('bot_manager_session', self.client.cookies)
        self.assertEqual((await self.client.get('/api/admin/auth/session')).status_code, 401)
        response = await self.client.get(
            '/api/admin/auth/session', headers={'Cookie': f'bot_manager_session={old_cookie}'}
        )
        self.assertEqual(response.status_code, 401)

    async def test_cookie_session_is_invalidated_by_api_key_revocation(self):
        await self.client.post('/api/admin/auth/verify', headers=self.auth)
        async with self.database.connect() as connection:
            await connection.execute('DELETE FROM api_keys WHERE user_id=999')
            await connection.commit()
        self.assertEqual((await self.client.get('/api/admin/auth/session')).status_code, 401)

    async def test_production_cookie_is_secure(self):
        configuration = replace(
            self.configuration,
            application_environment='production',
            api_base_url='https://shop.example.com',
        )
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(create_app(configuration, self.database)),
            base_url=configuration.api_base_url,
        ) as client:
            response = await client.post('/api/admin/auth/verify', headers=self.auth)
            self.assertEqual(response.status_code, 200)
            self.assertIn('Secure', response.headers['set-cookie'])
