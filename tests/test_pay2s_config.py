import os
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from app.config import Config, load_config


class Pay2SConfigurationTests(unittest.TestCase):
    def test_moving_modules_keeps_database_and_env_at_project_root(self):
        root = Path(__file__).resolve().parents[1]
        with patch.dict(os.environ, self.settings(DB_PATH='data/shop.db'), clear=True):
            with patch('app.config.load_dotenv') as load_dotenv:
                cfg = load_config()
        load_dotenv.assert_called_once_with(root / '.env')
        self.assertEqual(Path(cfg.db_path), root / 'data' / 'shop.db')
        self.assertEqual(Path(Config.db_path), root / 'bot.db')

    def test_retired_shopmail_database_name_is_normalized(self):
        with (
            patch.dict(os.environ, self.settings(DB_PATH='shopmail.db'), clear=True),
            patch('app.config.load_dotenv'),
            patch('app.config._read_persisted_settings', return_value={}),
        ):
            cfg = load_config()
        self.assertEqual(Path(cfg.db_path).name, 'bot.db')

    def settings(self, **changes):
        return {
            'BOT_TOKEN': '123456:FAKE_TEST_TOKEN',
            'ADMIN_IDS': '999',
            'PAY2S_WEBHOOK_ENABLED': 'true',
            'PAY2S_WEBHOOK_TOKEN': 'private-hook-token',
            'PAY2S_GATEWAY': 'acb',
            'BANK_NAME': 'ACB',
            'BANK_ACCOUNT': '0012345',
            'BANK_OWNER': 'SHOP',
            **changes,
        }

    def test_complete_configuration_keeps_account_as_string_and_enables_topups(self):
        with patch.dict(os.environ, self.settings(), clear=True), patch('app.config.load_dotenv'):
            cfg = load_config()
        self.assertTrue(cfg.topups_enabled)
        self.assertEqual(cfg.bank_account, '0012345')
        self.assertEqual(cfg.pay2s_gateway, 'ACB')
        self.assertFalse(cfg.manual_topups_enabled)

    def test_missing_token_bank_gateway_or_api_is_rejected(self):
        for changes in (
            {'PAY2S_WEBHOOK_TOKEN': ''},
            {'PAY2S_WEBHOOK_TOKEN': 'two words'},
            {'BANK_NAME': '', 'BANK_ACCOUNT': '', 'BANK_OWNER': ''},
            {'PAY2S_GATEWAY': ''},
        ):
            with (
                self.subTest(changes=changes),
                patch.dict(os.environ, self.settings(**changes), clear=True),
                patch('app.config.load_dotenv'),
                patch('app.config._read_persisted_settings', return_value={}),
                self.assertRaises(ValueError),
            ):
                load_config()

    def test_critical_settings_fall_back_to_database(self):
        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / 'settings.db'
            with closing(sqlite3.connect(database)) as conn:
                conn.execute('CREATE TABLE settings(key TEXT PRIMARY KEY, value TEXT NOT NULL)')
                conn.executemany(
                    'INSERT INTO settings(key, value) VALUES(?, ?)',
                    (
                        ('BOT_TOKEN', '123456:DB_TOKEN'),
                        ('ADMIN_IDS', '999'),
                        ('BANK_NAME', 'ACB'),
                        ('BANK_ACCOUNT', '0012345'),
                        ('BANK_OWNER', 'SHOP'),
                    ),
                )
                conn.commit()
            with (
                patch.dict(
                    os.environ,
                    {'DB_PATH': str(database), 'PAY2S_WEBHOOK_ENABLED': 'false'},
                    clear=True,
                ),
                patch('app.config.load_dotenv'),
            ):
                cfg = load_config()
            self.assertEqual(cfg.bot_token, '123456:DB_TOKEN')
            self.assertEqual(cfg.admin_ids, frozenset({999}))
            self.assertEqual(cfg.bank_account, '0012345')


if __name__ == '__main__':
    unittest.main()
