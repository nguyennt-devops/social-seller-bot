import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from app.core.config import Config, load_config


class Pay2SConfigurationTests(unittest.TestCase):
    def setUp(self):
        directory = self.enterContext(TemporaryDirectory())
        self.database_path = str(Path(directory) / 'shop.db')

    def test_moving_modules_keeps_database_and_env_at_project_root(self):
        root = Path(__file__).resolve().parents[1]
        with patch.dict(os.environ, self.settings(DB_PATH='data/shop.db'), clear=True):
            with patch('app.core.config.load_dotenv') as load_dotenv:
                configuration = load_config()
        load_dotenv.assert_called_once_with(root / '.env')
        self.assertEqual(Path(configuration.database_path), root / 'data' / 'shop.db')
        self.assertEqual(Path(Config.database_path), root / 'shopmail.db')

    def settings(self, **changes):
        return {
            'BOT_TOKEN': '123456:FAKE_TEST_TOKEN',
            'ADMIN_IDS': '999',
            'DB_PATH': self.database_path,
            'API_ENABLED': 'true',
            'PAY2S_WEBHOOK_ENABLED': 'true',
            'PAY2S_WEBHOOK_TOKEN': 'private-hook-token',
            'PAY2S_GATEWAY': 'acb',
            'BANK_NAME': 'ACB',
            'BANK_ACCOUNT': '0012345',
            'BANK_OWNER': 'SHOP',
            **changes,
        }

    def test_complete_configuration_keeps_account_as_string_and_enables_topups(self):
        with (
            patch.dict(os.environ, self.settings(), clear=True),
            patch('app.core.config.load_dotenv'),
        ):
            configuration = load_config()
        self.assertTrue(configuration.topups_enabled)
        self.assertEqual(configuration.bank_account, '0012345')
        self.assertEqual(configuration.pay2s_gateway, 'ACB')
        self.assertFalse(configuration.manual_topups_enabled)

    def test_missing_token_bank_gateway_or_api_is_rejected(self):
        for changes in (
            {'PAY2S_WEBHOOK_TOKEN': ''},
            {'PAY2S_WEBHOOK_TOKEN': 'two words'},
            {'BANK_NAME': '', 'BANK_ACCOUNT': '', 'BANK_OWNER': ''},
            {'PAY2S_GATEWAY': ''},
            {'API_ENABLED': 'false'},
        ):
            with (
                self.subTest(changes=changes),
                patch.dict(os.environ, self.settings(**changes), clear=True),
                patch('app.core.config.load_dotenv'),
                self.assertRaises(ValueError),
            ):
                load_config()


if __name__ == '__main__':
    unittest.main()
