import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

import httpx

from app.api.app_factory import create_app
from app.core.config import Config
from app.payments.usdt_rate import UsdtRateError, calculate_usdt_vnd_rate
from app.storage.database import Database


def _offer(price: str, min_vnd: str = '150000', max_vnd: str = '300000') -> dict:
    return {
        'adv': {
            'price': price,
            'minSingleTransAmount': min_vnd,
            'dynamicMaxSingleTransAmount': max_vnd,
        }
    }


class UsdtRateTests(unittest.IsolatedAsyncioTestCase):
    def test_top_five_in_150k_300k_band_averages_and_floors_to_hundred(self):
        entries = [
            _offer('27000', '5000000', '50000000'),  # outside 150k-300k (min > 300k)
            _offer('26490', '150000', '300000'),
            _offer('26485', '150000', '250000'),
            _offer('26480', '150000', '200000'),
            _offer('26350', '150000', '200000'),
            _offer('26300', '150000', '50000000'),
            _offer('25000', '150000', '300000'),  # 6th matching -> ignored
        ]
        rate, prices = calculate_usdt_vnd_rate(entries)
        self.assertEqual(prices, [26490, 26485, 26480, 26350, 26300])
        self.assertEqual(rate, 26400)

        # Always floors down to nearest 100 (never rounds up)
        floor_rate, _ = calculate_usdt_vnd_rate([_offer('26499')] * 5)
        self.assertEqual(floor_rate, 26400)

    def test_empty_or_unmatched_offers_raise_error(self):
        with self.assertRaises(UsdtRateError):
            calculate_usdt_vnd_rate([_offer('26400', '500000', '1000000')])
        with self.assertRaises(UsdtRateError):
            calculate_usdt_vnd_rate([])

    async def test_admin_sync_endpoint_persists_computed_rate(self):
        with tempfile.TemporaryDirectory() as directory:
            database = Database(str(Path(directory) / 'shop.db'))
            await database.initialize()
            configuration = Config(bot_token='123456:TEST', admin_ids=frozenset({999}))
            await database.ensure_user(999, 'boss', 'Admin Boss')
            key = await database.get_or_create_api_key(999)
            app = create_app(configuration, database)
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app),
                base_url='http://127.0.0.1:8000',
                headers={'Authorization': f'Bearer {key}'},
            ) as client:
                with patch(
                    'app.api.admin_routes.fetch_binance_p2p_usdt_rate',
                    new=AsyncMock(return_value=(26400, [26490, 26485, 26480, 26350, 26300])),
                ):
                    response = await client.post('/api/admin/settings/usdt-rate/sync')
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.json()['rate'], 26400)
            settings = await database.payment_settings(configuration)
            self.assertEqual(settings['usdt_vnd_rate'], 26400)
