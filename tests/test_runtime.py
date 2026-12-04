import asyncio
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

import httpx
import uvicorn
from aiogram import Bot
from aiogram.types import Chat, Message

from app.core.config import Config
from app.core.runtime import start_services
from app.storage.database import Database
from app.telegram.bot_app import Shop


class RuntimeTests(unittest.IsolatedAsyncioTestCase):
    async def test_bot_and_real_http_server_start_and_stop_together(self):
        await self.check_services('development')

    async def test_production_serves_public_hostname_on_automatic_internal_binding(self):
        await self.check_services('production')

    async def check_services(self, environment):
        with tempfile.TemporaryDirectory() as temp:
            configuration = Config(
                bot_token='123456:FAKE_TEST_TOKEN',
                admin_ids=frozenset({999}),
                database_path=str(Path(temp) / 'shop.db'),
                api_port=0,
                application_environment=environment,
                platform_port=0,
                api_base_url='https://api.example.com',
                pay2s_webhook_enabled=True,
                pay2s_webhook_token='runtime-hook-token',
                pay2s_gateway='ACB',
                bank_account='0012345',
                bank_name='ACB',
                bank_owner='SHOP',
            )
            database = Database(configuration.database_path)
            await database.initialize()
            await database.ensure_user(1, None, 'Customer')
            await database.set_language(1, 'en')
            topup = await database.create_topup(1, 20000)
            shop = Shop(configuration, database)
            real_server_class = uvicorn.Server
            servers = []
            checks = []

            def capture_server(config):
                config.log_level = 'critical'
                server = real_server_class(config)
                servers.append(server)
                return server

            class FakePolling:
                storage = type('Storage', (), {'close': AsyncMock()})()

                async def start_polling(self, bot, **options):
                    self.options = options
                    # The runtime must wait for HTTP readiness before polling.
                    server = servers[0]
                    port = server.servers[0].sockets[0].getsockname()[1]
                    async with httpx.AsyncClient(
                        base_url=f'http://127.0.0.1:{port}',
                        trust_env=False,
                        headers={'Host': 'api.example.com'},
                    ) as client:
                        checks.append((await client.get('/health')).json())
                        checks.append((await client.get('/docs')).status_code)
                        checks.append((await client.get('/api/balance')).status_code)
                        response = await client.post(
                            '/api/webhooks/pay2s',
                            headers={
                                'Authorization': 'Bearer ' + configuration.pay2s_webhook_token,
                            },
                            json={
                                'transactions': [
                                    {
                                        'id': 999,
                                        'gateway': 'ACB',
                                        'transactionNumber': 'RUNTIME-999',
                                        'accountNumber': configuration.bank_account,
                                        'transferAmount': 20000,
                                        'transferType': 'IN',
                                        'content': f'{topup["reference"]}',
                                    }
                                ]
                            },
                        )
                        checks.append(response.json())

            polling = FakePolling()
            with (
                patch.object(shop, 'dispatcher', return_value=polling),
                patch('uvicorn.Server', side_effect=capture_server),
            ):
                async with Bot(configuration.bot_token) as bot:
                    with patch.object(bot, 'send_message', new_callable=AsyncMock) as notification:
                        notification.return_value = Message(
                            message_id=100, date=1, chat=Chat(id=1, type='private')
                        )
                        await asyncio.wait_for(start_services(bot, shop), timeout=15)
                        notification.assert_awaited_once()
                        self.assertEqual(notification.call_args.args[0], 1)
                        self.assertIn('Topup successful', notification.call_args.args[1])
            self.assertEqual(checks, [{'status': 'ok'}, 200, 401, {'success': True}])
            self.assertEqual((await database.user(1))['balance'], 20000)
            self.assertFalse(polling.options['handle_signals'])
            self.assertFalse(polling.options['close_bot_session'])
            self.assertTrue(servers[0].should_exit)
            self.assertEqual(
                servers[0].config.host, '0.0.0.0' if configuration.is_production else '127.0.0.1'
            )
            polling.storage.close.assert_awaited_once()


if __name__ == '__main__':
    unittest.main()
