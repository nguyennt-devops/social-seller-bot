import os
import sqlite3
import unittest
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from app.core.config import load_config


class ApiEnvironmentTests(unittest.TestCase):
    def config(self, **settings):
        with TemporaryDirectory() as directory:
            env = {
                'BOT_TOKEN': '123456:FAKE_TEST_TOKEN',
                'ADMIN_IDS': '999',
                'DB_PATH': str(Path(directory) / 'shop.db'),
                **settings,
            }
            with patch.dict(os.environ, env, clear=True), patch('app.core.config.load_dotenv'):
                return load_config()

    def test_development_keeps_custom_host_port_and_local_base_url(self):
        configuration = self.config(API_HOST='127.0.0.2', API_PORT='8123', SERVER_PORT='25010')
        self.assertFalse(configuration.is_production)
        self.assertEqual(
            (configuration.api_bind_host, configuration.api_bind_port), ('127.0.0.2', 8123)
        )
        self.assertEqual(configuration.api_base_url, 'http://127.0.0.1:8000')

    def test_production_uses_platform_port_and_ignores_development_settings(self):
        configuration = self.config(
            APP_ENV='production',
            API_BASE_URL='https://api.example.com/',
            SERVER_PORT='25010',
            PORT='9999',
            API_HOST='invalid host',
            API_PORT='invalid port',
        )
        self.assertEqual(
            (configuration.api_bind_host, configuration.api_bind_port), ('0.0.0.0', 25010)
        )
        self.assertEqual(configuration.api_base_url, 'https://api.example.com')

    def test_production_port_fallbacks(self):
        for settings, expected in (
            ({'PORT': '9000'}, 9000),
            ({'SERVER_PORT': '', 'PORT': '9001'}, 9001),
            ({}, 8000),
        ):
            with self.subTest(settings=settings):
                configuration = self.config(
                    APP_ENV='production', API_BASE_URL='https://api.example.com', **settings
                )
                self.assertEqual(configuration.api_bind_port, expected)

    def test_production_requires_public_https_base_url(self):
        for url in (
            '',
            'http://api.example.com',
            'https://127.0.0.1',
            'https://localhost',
            'https://0.0.0.0',
            'https://[::1]',
            'https://api.example.com:25010',
            'https://api.example.com/api',
            'https://api.example.com:invalid',
            'https://user:password@api.example.com',
        ):
            with self.subTest(url=url), self.assertRaises(ValueError):
                self.config(APP_ENV='production', API_BASE_URL=url)

    def test_invalid_environment_or_platform_port_is_rejected(self):
        for settings in (
            {'APP_ENV': 'unknown'},
            {'APP_ENV': 'production', 'SERVER_PORT': 'invalid'},
            {'APP_ENV': 'production', 'SERVER_PORT': '0'},
            {'APP_ENV': 'production', 'PORT': '65536'},
        ):
            with self.subTest(settings=settings), self.assertRaises(ValueError):
                self.config(API_BASE_URL='https://api.example.com', **settings)

    def test_database_settings_take_precedence_over_environment(self):
        with TemporaryDirectory() as directory:
            database_path = str(Path(directory) / 'shop.db')
            with closing(sqlite3.connect(database_path)) as connection, connection:
                connection.execute('CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT)')
                connection.executemany(
                    'INSERT INTO settings VALUES (?, ?)',
                    (
                        ('config.shop_name', 'Database shop'),
                        ('config.bank_name', 'Database bank'),
                        ('config.bank_account', '1234'),
                        ('config.bank_owner', 'Test owner'),
                        ('config.pay2s_gateway', 'test-bank'),
                        ('config.pay2s_webhook_enabled', 'true'),
                        ('config.api_enabled', 'true'),
                        ('config.api_base_url', 'https://database.example.com'),
                        ('config.api_host', '127.0.0.2'),
                        ('config.api_port', '8123'),
                        ('config.tunnel_transport_protocol', 'quic'),
                        ('config.order_max_export_mb', '32'),
                        ('config.order_processing_timeout', '180'),
                        ('config.max_concurrent_orders', '3'),
                        ('config.order_zip_threshold_mb', '8'),
                        ('config.usdt_poll_interval', '12'),
                        ('usdt_vnd_rate', '26100'),
                        ('usdt_bep20_enabled', 'false'),
                        ('usdt_bep20_wallet', ''),
                        ('config.bot_token', 'ignored-token'),
                        ('bank_account', '9876'),
                    ),
                )
            configuration = self.config(
                DB_PATH=database_path,
                SHOP_NAME='Environment shop',
                ORDER_MAX_EXPORT_MB='40',
                USDT_POLL_INTERVAL='5',
                USDT_VND_RATE='25500',
                USDT_BEP20_ENABLED='true',
                USDT_BEP20_WALLET='ignored',
                PAY2S_WEBHOOK_ENABLED='false',
                PAY2S_WEBHOOK_TOKEN='test-webhook',
                API_ENABLED='false',
                API_BASE_URL='https://env.example.com',
                TUNNEL_TRANSPORT_PROTOCOL='http2',
            )
            self.assertEqual(configuration.shop_name, 'Database shop')
            self.assertEqual(configuration.bot_token, '123456:FAKE_TEST_TOKEN')
            self.assertEqual(configuration.bank_account, '9876')
            self.assertEqual(configuration.pay2s_gateway, 'TEST-BANK')
            self.assertEqual(configuration.order_max_export_mb, 32)
            self.assertEqual(configuration.order_processing_timeout, 180)
            self.assertEqual(configuration.max_concurrent_orders, 3)
            self.assertEqual(configuration.order_zip_threshold_mb, 8)
            self.assertEqual(configuration.usdt_poll_interval, 12)
            self.assertEqual(configuration.usdt_vnd_rate, 26100)
            self.assertFalse(configuration.usdt_bep20_enabled)
            self.assertEqual(configuration.usdt_bep20_wallet, '')
            self.assertTrue(configuration.pay2s_webhook_enabled)
            self.assertTrue(configuration.api_enabled)
            self.assertEqual(configuration.api_base_url, 'https://database.example.com')
            self.assertEqual(
                (configuration.api_bind_host, configuration.api_bind_port), ('127.0.0.2', 8123)
            )
            self.assertEqual(configuration.tunnel_transport_protocol, 'quic')
