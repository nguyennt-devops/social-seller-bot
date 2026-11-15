import os
import unittest
from unittest.mock import patch

from app.config import load_config


class ApiEnvironmentTests(unittest.TestCase):
    def config(self, **settings):
        env = {'BOT_TOKEN': '123456:FAKE_TEST_TOKEN', 'ADMIN_IDS': '999', **settings}
        with patch.dict(os.environ, env, clear=True), patch('app.config.load_dotenv'):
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
