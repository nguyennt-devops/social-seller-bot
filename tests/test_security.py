import tempfile
import unittest
from pathlib import Path

import httpx

from app.api.app_factory import create_app
from app.api.security import AUTH_VERIFY_LIMIT, RateLimiter
from app.core.config import Config
from app.storage.database import Database


class SecurityHardeningTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.database = Database(str(Path(self.directory.name) / 'shop.db'))
        await self.database.initialize()

    async def asyncTearDown(self):
        self.directory.cleanup()

    async def test_security_headers_and_hsts_in_production_only(self):
        dev_app = create_app(
            Config(bot_token='123456:TEST', admin_ids=frozenset({1})), self.database
        )
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(dev_app), base_url='http://127.0.0.1:8000'
        ) as client:
            health = await client.get('/health')
            self.assertEqual(health.status_code, 200)
            self.assertEqual(health.headers['x-frame-options'], 'DENY')
            self.assertEqual(health.headers['x-content-type-options'], 'nosniff')
            self.assertEqual(health.headers['referrer-policy'], 'no-referrer')
            self.assertEqual(health.headers['cache-control'], 'no-store')
            self.assertIn("frame-ancestors 'none'", health.headers['content-security-policy'])
            self.assertIn('camera=()', health.headers['permissions-policy'])
            self.assertNotIn('strict-transport-security', health.headers)

            docs = await client.get('/docs')
            self.assertEqual(docs.status_code, 200)
            self.assertNotIn('content-security-policy', docs.headers)

        prod_app = create_app(
            Config(
                bot_token='123456:TEST',
                admin_ids=frozenset({1}),
                application_environment='production',
                api_base_url='https://api.example.com',
            ),
            self.database,
        )
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(prod_app), base_url='https://api.example.com'
        ) as client:
            health = await client.get('/health')
            self.assertEqual(health.status_code, 200)
            self.assertIn('max-age=31536000', health.headers['strict-transport-security'])

    async def test_admin_auth_verify_is_rate_limited_per_client_ip(self):
        app = create_app(Config(bot_token='123456:TEST', admin_ids=frozenset({1})), self.database)
        limit, _ = AUTH_VERIFY_LIMIT
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app), base_url='http://127.0.0.1:8000'
        ) as client:
            for _ in range(limit):
                response = await client.post(
                    '/api/admin/auth/verify',
                    headers={'CF-Connecting-IP': '203.0.113.10', 'Authorization': 'Bearer bad'},
                )
                self.assertEqual(response.status_code, 401)
            blocked = await client.post(
                '/api/admin/auth/verify',
                headers={'CF-Connecting-IP': '203.0.113.10', 'Authorization': 'Bearer bad'},
            )
            self.assertEqual(blocked.status_code, 429)
            self.assertEqual(blocked.json()['error']['code'], 'rate_limited')
            self.assertGreaterEqual(int(blocked.headers['retry-after']), 1)
            self.assertEqual(blocked.headers['x-frame-options'], 'DENY')

            other_ip = await client.post(
                '/api/admin/auth/verify',
                headers={'CF-Connecting-IP': '203.0.113.11', 'Authorization': 'Bearer bad'},
            )
            self.assertEqual(other_ip.status_code, 401)

    def test_rate_limiter_bounds_memory_under_unique_ip_flood(self):
        limiter = RateLimiter(max_entries=10)
        for index in range(50):
            self.assertIsNone(
                limiter.check('api', f'198.51.100.{index}', limit=5, window_seconds=60)
            )
        self.assertLessEqual(len(limiter._buckets), 10)
