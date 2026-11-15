import asyncio
import re
import tempfile
import unittest
from dataclasses import replace
from datetime import datetime, timezone
from html import unescape
from pathlib import Path
from unittest.mock import AsyncMock, patch

import httpx
from aiogram import Bot
from aiogram.client.session.base import BaseSession
from aiogram.exceptions import TelegramBadRequest, TelegramNetworkError
from aiogram.methods import (
    AnswerCallbackQuery,
    DeleteMessage,
    EditMessageReplyMarkup,
    EditMessageText,
    SendDocument,
    SendMessage,
    SendPhoto,
    SetMyCommands,
)
from aiogram.types import CallbackQuery, Chat, Document, Message, MessageEntity, Update, User

from app.api.application import create_app
from app.api_keys import hash_api_key
from app.config import Config
from app.errors import ShopError
from app.inventory.models import InventoryAccount
from app.payments.qr import PaymentQRError
from app.storage.database import Database
from app.telegram.commands import setup_commands
from app.telegram.expiry import MessageExpiry
from app.telegram.shop import Shop
from app.telegram.states import ShopStates

NOW = datetime.now(timezone.utc)


class FakeTelegramSession(BaseSession):
    """Exercise aiogram routing without making network requests."""

    def __init__(self):
        super().__init__()
        self.calls = []
        self.messages = []
        self.document_contents = {}
        self.last_message_id = 0
        self.fail_next_document = False
        self.fail_next_delete = None
        self.fail_next_callback = None
        self.document_started = None
        self.release_document = None

    async def close(self):
        pass

    def new_message_id(self):
        self.last_message_id += 1
        return self.last_message_id

    async def make_request(self, bot, method, timeout=None):
        self.calls.append(method)
        if isinstance(method, AnswerCallbackQuery) and self.fail_next_callback:
            reason = self.fail_next_callback
            self.fail_next_callback = None
            raise TelegramBadRequest(method=method, message=reason)
        if isinstance(method, DeleteMessage) and self.fail_next_delete:
            reason = self.fail_next_delete
            self.fail_next_delete = None
            error = TelegramNetworkError if reason == 'offline' else TelegramBadRequest
            raise error(method=method, message=reason)
        if isinstance(
            method, (AnswerCallbackQuery, SetMyCommands, DeleteMessage, EditMessageReplyMarkup)
        ):
            return True
        if isinstance(method, SendDocument) and self.fail_next_document:
            self.fail_next_document = False
            raise TelegramNetworkError(method=method, message='Simulated offline')
        if isinstance(method, SendDocument):
            if self.document_started is not None:
                self.document_started.set()
                await self.release_document.wait()
            self.document_contents[method.document.filename] = b''.join(
                [chunk async for chunk in method.document.read(bot)]
            )
        if isinstance(method, (SendMessage, EditMessageText, SendDocument, SendPhoto)):
            message = Message(
                message_id=self.new_message_id(),
                date=NOW,
                chat=Chat(id=int(method.chat_id), type='private'),
                text=getattr(method, 'text', None),
                caption=getattr(method, 'caption', None),
                reply_markup=getattr(method, 'reply_markup', None),
                document=Document(
                    file_id='delivered-file',
                    file_unique_id='delivered-unique',
                    file_name=method.document.filename,
                )
                if isinstance(method, SendDocument)
                else None,
            )
            self.messages.append(message)
            return message
        raise AssertionError(f'Unexpected Telegram request: {type(method).__name__}')

    async def stream_content(
        self, url, headers=None, timeout=30, chunk_size=65536, raise_for_status=True
    ):
        raise AssertionError('Network downloads disabled in tests')
        yield b''


class TelegramTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.database = Database(str(Path(self.temp.name) / 'shop.db'))
        await self.database.initialize()
        self.configuration = Config(bot_token='123456:FAKE_TEST_TOKEN', admin_ids=frozenset({999}))
        self.shop = Shop(self.configuration, self.database)
        self.dp = self.shop.dispatcher()
        self.session = FakeTelegramSession()
        self.bot = Bot(self.configuration.bot_token, session=self.session)
        self.counter = 0

    async def asyncTearDown(self):
        await self.dp.storage.close()
        await self.bot.session.close()
        self.temp.cleanup()

    async def admin_request(self, method, path, **options):
        await self.database.ensure_user(999, 'admin', 'Administrator')
        key = await self.database.get_or_create_api_key(999)
        headers = {'Authorization': 'Bearer ' + key, **options.pop('headers', {})}
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(create_app(self.configuration, self.database)),
            base_url='http://test',
        ) as client:
            return await client.request(method, path, headers=headers, **options)

    def user(self, user_id):
        return User(id=user_id, is_bot=False, first_name='Khách <A>', username=f'user{user_id}')

    async def message(self, text, user_id=1, chat_type='private'):
        self.counter += 1
        entities = (
            [MessageEntity(type='bot_command', offset=0, length=len(text.split()[0]))]
            if text.startswith('/')
            else []
        )
        message = Message(
            message_id=self.session.new_message_id(),
            date=NOW,
            chat=Chat(id=user_id, type=chat_type),
            from_user=self.user(user_id),
            text=text,
            entities=entities,
        )
        await self.dp.feed_update(self.bot, Update(update_id=self.counter, message=message))
        return message

    async def callback(self, data, user_id=1, source=None):
        self.counter += 1
        message = source or Message(
            message_id=1, date=NOW, chat=Chat(id=user_id, type='private'), text='Menu'
        )
        call = CallbackQuery(
            id=str(self.counter),
            from_user=self.user(user_id),
            chat_instance='test',
            message=message,
            data=data,
        )
        await self.dp.feed_update(self.bot, Update(update_id=self.counter, callback_query=call))

    async def upload(self, content, name='inventory.txt', user_id=999):
        self.counter += 1
        message = Message(
            message_id=self.session.new_message_id(),
            date=NOW,
            chat=Chat(id=user_id, type='private'),
            from_user=self.user(user_id),
            document=Document(
                file_id='test-file',
                file_unique_id='unique',
                file_name=name,
                file_size=len(content),
                mime_type='text/plain',
            ),
        )

        async def download(document, destination):
            destination.write(content)

        with patch.object(Bot, 'download', side_effect=download) as mocked_download:
            await self.dp.feed_update(self.bot, Update(update_id=self.counter, message=message))
        return mocked_download

    def last_text(self):
        return next(
            method.text
            for method in reversed(self.session.calls)
            if isinstance(method, (SendMessage, EditMessageText))
        )

    async def _customer_ids(self):
        async with self.database.connect() as connection:
            rows = await (
                await connection.execute('SELECT user_id FROM telegram_customers')
            ).fetchall()
        return {row['user_id'] for row in rows}

    async def test_private_commands_register_customers_including_admins(self):
        await self.message('/balance')
        await self.message('/start', user_id=999)
        self.assertEqual(await self._customer_ids(), {1, 999})

    async def test_expired_callback_is_skipped_and_next_command_still_works(self):
        self.session.fail_next_callback = (
            'query is too old and response timeout expired or query ID is invalid'
        )
        await self.callback('menu:home')
        self.assertIsNone(await self.database.user(1))
        self.assertEqual(self.session.messages, [])
        await self.message('/start')
        self.assertTrue(self.session.messages)

    async def test_expired_group_callback_does_not_raise_or_create_user(self):
        source = Message(message_id=1, date=NOW, chat=Chat(id=-10, type='group'), text='Menu')
        self.session.fail_next_callback = 'query ID is invalid'
        await self.callback('menu:home', source=source)
        self.assertIsNone(await self.database.user(1))
        self.assertEqual(self.session.messages, [])

    async def test_expired_checkout_never_debits_or_delivers_and_valid_retry_works(self):
        await self.message('/start')
        topup = await self.database.create_topup(1, 10000)
        await self.database.process_topup(topup['id'], 999, True)
        product_id = await self.database.add_product('Mail', '', 100, format='Email')
        await self.database.add_inventory(product_id, [InventoryAccount(email='test@example.com')])
        quote = await self.database.create_quote(1, product_id, 1)
        self.session.fail_next_callback = 'query is too old and response timeout expired'
        await self.callback('checkout:' + quote['token'])
        self.assertEqual((await self.database.user(1))['balance'], 10000)
        self.assertEqual((await self.database.product(product_id))['stock'], 1)
        self.assertEqual(await self.database.history(1), [])
        self.assertFalse(any(isinstance(call, SendDocument) for call in self.session.calls))
        await self.callback('checkout:' + quote['token'])
        self.assertEqual((await self.database.user(1))['balance'], 9900)
        self.assertEqual(len(await self.database.history(1)), 1)

    async def test_expired_busy_alert_does_not_interrupt_the_active_order(self):
        await self.message('/start')
        async with self.shop.context.orders.operation(1):
            self.session.fail_next_callback = 'query ID is invalid'
            await self.callback('checkout:' + 'a' * 24)
            async with self.database.connect() as connection:
                count = await (
                    await connection.execute('SELECT COUNT(*) FROM order_processing')
                ).fetchone()
                self.assertEqual(count[0], 1)
        self.assertEqual(await self.database.history(1), [])

    async def test_new_page_deletes_previous_menu_before_sending(self):
        await self.message('/start')
        previous = self.session.messages[-1]
        before = len(self.session.calls)
        incoming = await self.message('/balance')
        calls = self.session.calls[before:]
        self.assertIsInstance(calls[0], DeleteMessage)
        self.assertEqual(calls[0].message_id, previous.message_id)
        self.assertIsInstance(calls[1], DeleteMessage)
        self.assertEqual(calls[1].message_id, incoming.message_id)
        self.assertIsInstance(calls[2], SendMessage)
        self.assertEqual(await self.database.ui_pages(1), [self.session.messages[-1].message_id])
        await self.callback('menu:language', source=self.session.messages[-1])
        self.assertEqual(await self.database.ui_pages(1), [self.session.messages[-1].message_id])

    async def test_cleanup_survives_restart_and_is_isolated_per_user(self):
        await self.message('/start')
        old = self.session.messages[-1]
        await self.message('/start', user_id=2)
        other = self.session.messages[-1]
        await self.dp.storage.close()
        self.database = Database(self.database.path)
        await self.database.initialize()
        self.shop = Shop(self.configuration, self.database)
        self.dp = self.shop.dispatcher()
        before = len(self.session.calls)
        incoming = await self.message('/balance')
        deleted = [call for call in self.session.calls[before:] if isinstance(call, DeleteMessage)]
        self.assertEqual(
            [(call.chat_id, call.message_id) for call in deleted],
            [(1, old.message_id), (1, incoming.message_id)],
        )
        self.assertEqual(await self.database.ui_pages(2), [other.message_id])

    async def test_processed_commands_quantities_and_amounts_are_deleted(self):
        command = await self.message('/start')
        product_id = await self.database.add_product('Mail', '', 100, format='Email')
        await self.database.add_inventory(
            product_id,
            [InventoryAccount(email=f'customer{index}@example.com') for index in range(5)],
        )
        await self.callback(f'quantity:{product_id}')
        quantity = await self.message('5')
        self.assertIn('Số lượng: 5', self.last_text())
        await self.callback(f'quantity:{product_id}')
        invalid = await self.message('abc')
        self.assertIn('Nhập số lượng', self.last_text())
        self.shop.configuration = replace(self.configuration, manual_topups_enabled=True)
        await self.callback('topup:custom')
        amount = await self.message('20000')
        self.assertEqual((await self.database.topups(1))[0]['amount'], 20000)
        deleted = {
            call.message_id for call in self.session.calls if isinstance(call, DeleteMessage)
        }
        self.assertTrue(
            {command.message_id, quantity.message_id, invalid.message_id, amount.message_id}
            <= deleted
        )

    async def test_input_delete_failure_is_retried_without_losing_the_response(self):
        self.session.fail_next_delete = 'offline'
        command = await self.message('/start')
        self.assertIn('Social Account Store', self.last_text())
        self.assertIn(command.message_id, await self.database.ui_pages(1))
        await self.message('/balance')
        self.assertIn('Số Dư Của Bạn', self.last_text())
        self.assertNotIn(command.message_id, await self.database.ui_pages(1))

    async def test_order_documents_are_preserved_even_when_using_their_back_button(self):
        await self.message('/start')
        topup = await self.database.create_topup(1, 10000)
        await self.database.process_topup(topup['id'], 999, True)
        product_id = await self.database.add_product('Mail', '', 100, format='Email')
        await self.database.add_inventory(
            product_id, [InventoryAccount(email='customer@example.com')]
        )
        await self.callback(f'quantity:{product_id}')
        await self.message('1')
        confirmation = self.session.messages[-1]
        checkout = confirmation.reply_markup.inline_keyboard[0][0].callback_data
        await self.callback(checkout, source=confirmation)
        receipt = self.session.messages[-1]
        self.assertIsNotNone(receipt.document)
        self.assertEqual(await self.database.ui_pages(1), [])
        before = len(self.session.calls)
        await self.callback('menu:home', source=receipt)
        await self.message('/balance')
        deleted = [
            call.message_id
            for call in self.session.calls[before:]
            if isinstance(call, DeleteMessage)
        ]
        self.assertNotIn(receipt.message_id, deleted)
        orders = await self.database.history(1)
        await self.callback(f'order:{orders[0]["id"]}')
        downloaded = self.session.messages[-1]
        await self.callback('menu:home', source=downloaded)
        deleted = [
            call.message_id for call in self.session.calls if isinstance(call, DeleteMessage)
        ]
        self.assertNotIn(downloaded.message_id, deleted)
        self.assertEqual(len(await self.database.history(1)), 1)

    async def test_undeletable_menu_loses_buttons_and_network_failure_is_retried(self):
        await self.message('/start')
        old = self.session.messages[-1]
        self.session.fail_next_delete = "message can't be deleted"
        await self.message('/balance')
        edits = [call for call in self.session.calls if isinstance(call, EditMessageReplyMarkup)]
        self.assertEqual(edits[-1].message_id, old.message_id)
        self.assertIsNone(edits[-1].reply_markup)
        self.assertNotIn(old.message_id, await self.database.ui_pages(1))
        previous = self.session.messages[-1]
        self.session.fail_next_delete = 'offline'
        await self.message('/start')
        self.assertIn(previous.message_id, await self.database.ui_pages(1))
        await self.message('/balance')
        self.assertNotIn(previous.message_id, await self.database.ui_pages(1))

    async def test_old_untracked_menu_is_deleted_when_clicked(self):
        await self.message('/start')
        source = self.session.messages[-1].model_copy(update={'message_id': 9999})
        await self.callback('menu:balance', source=source)
        deleted = [
            call.message_id for call in self.session.calls if isinstance(call, DeleteMessage)
        ]
        self.assertIn(9999, deleted)

    @patch('app.telegram.handlers.payments.generate_bank_qr', new_callable=AsyncMock)
    async def test_topup_qr_is_deleted_on_navigation(self, generate_qr):
        generate_qr.return_value = b'fake-png'
        self.shop.configuration = replace(
            self.configuration,
            manual_topups_enabled=True,
            bank_name='ACB',
            bank_account='123',
            bank_owner='SHOP',
        )
        await self.callback('topup:10000')
        photo = self.session.messages[-1]
        self.assertIn(photo.message_id, await self.database.ui_pages(1))
        await self.message('/start')
        deleted = [
            call.message_id for call in self.session.calls if isinstance(call, DeleteMessage)
        ]
        self.assertIn(photo.message_id, deleted)

    async def test_admin_key_page_is_removed_on_next_navigation(self):
        await self.message('/admin', user_id=999)
        pages = await self.database.ui_pages(999)
        self.assertEqual(len(pages), 1)
        await self.message('/products', user_id=999)
        deleted = [
            call.message_id for call in self.session.calls if isinstance(call, DeleteMessage)
        ]
        self.assertTrue(set(pages) <= set(deleted))
        self.assertNotIn('sk_', self.last_text())

    async def test_admin_returns_key_only_to_admin_in_private_chat(self):
        await self.message('/admin', user_id=1)
        self.assertNotIn('sk_', self.last_text())
        await self.message('/admin', user_id=999)
        key = await self.database.get_or_create_api_key(999)
        self.assertIn(key, self.last_text())
        self.assertIn('/admin', self.last_text())
        self.assertIn('60', self.last_text())
        self.assertTrue(self.session.calls[-1].protect_content)
        count = len(self.session.messages)
        await self.message('/admin', user_id=999, chat_type='group')
        self.assertEqual(len(self.session.messages), count)
        await self.message('/webadmin', user_id=999)
        self.assertNotIn(key, self.last_text())

    async def test_command_menus_follow_admin_ids_and_sync_once_per_chat(self):
        await self.message('/start')
        await self.message('/balance')
        await self.message('/start', user_id=999)
        menus = [call for call in self.session.calls if isinstance(call, SetMyCommands)]
        self.assertEqual(len(menus), 2)
        self.assertEqual(menus[0].scope.chat_id, 1)
        self.assertEqual(menus[1].scope.chat_id, 999)
        user_commands = {command.command for command in menus[0].commands}
        admin_commands = {command.command for command in menus[1].commands}
        self.assertNotIn('admin', user_commands)
        self.assertNotIn('id', user_commands)
        self.assertEqual(user_commands & admin_commands, set())
        self.assertEqual(admin_commands, {'admin'})

    async def test_user_cannot_run_admin_commands_manually(self):
        await self.message('/admin')
        self.assertIn('Chức năng chỉ dành cho quản trị viên.', self.last_text())
        await self.message('/addproduct Test|Description|100')
        self.assertNotIn('sk_', self.last_text())
        self.assertEqual(await self.database.products(False), [])

    async def test_language_picker_defaults_to_vietnamese_and_matches_layout(self):
        await self.message('/start')
        self.assertEqual((await self.database.user(1))['language'], 'vi')
        menu = self.session.calls[-1].reply_markup.inline_keyboard
        self.assertEqual(menu[-1][0].callback_data, 'menu:language')
        await self.callback('menu:language')
        self.assertEqual(self.last_text(), '🌐 Chọn ngôn ngữ / Choose language')
        rows = self.session.calls[-1].reply_markup.inline_keyboard
        self.assertEqual([len(row) for row in rows], [2, 1])
        self.assertEqual([button.text for button in rows[0]], ['🇻🇳 Tiếng Việt', '🇺🇸 English'])
        self.assertEqual(rows[1][0].callback_data, 'menu:home')

    async def test_language_switch_persists_and_does_not_affect_other_users(self):
        await self.callback('language:en')
        self.assertIn('English selected', self.last_text())
        self.assertEqual((await self.database.user(1))['language'], 'en')
        menus = [call for call in self.session.calls if isinstance(call, SetMyCommands)]
        self.assertEqual(menus[-1].commands[0].description, 'Open Main Menu')
        await self.message('/balance')
        self.assertIn('Your Balance', self.last_text())
        self.assertNotIn('đ', self.last_text())
        await self.message('/start', user_id=2)
        self.assertIn('Chào ', self.last_text())
        await self.dp.storage.close()
        # Recreate both storage access and dispatcher as on a bot restart.
        self.database = Database(self.database.path)
        await self.database.initialize()
        self.shop = Shop(self.configuration, self.database)
        self.dp = self.shop.dispatcher()
        await self.message('/start')
        self.assertIn('Hello Khách &lt;A&gt;', self.last_text())
        rows = self.session.calls[-1].reply_markup.inline_keyboard
        self.assertEqual(rows[0][0].text, '🛍 Products')
        await self.callback('language:vi')
        await self.message('/balance')
        self.assertIn('Số Dư Của Bạn', self.last_text())

    async def test_admin_has_one_command_in_both_languages(self):
        await self.message('/admin', user_id=999)
        await self.database.set_language(999, 'en')
        await self.message('/admin', user_id=999)
        menus = [call for call in self.session.calls if isinstance(call, SetMyCommands)]
        commands = {command.command: command.description for command in menus[-1].commands}
        self.assertEqual(commands, {'admin': 'Get Web Admin Key'})
        self.assertIn('automatically deleted after 60 seconds', self.last_text())

    async def test_language_picker_clears_input_and_rejects_unsupported_language(self):
        product_id = await self.database.add_product('Mail', '', 100)
        await self.database.add_inventory(product_id, [InventoryAccount(email='test@example.com')])
        await self.callback(f'quantity:{product_id}')
        state = self.dp.fsm.get_context(bot=self.bot, chat_id=1, user_id=1)
        self.assertEqual(await state.get_state(), ShopStates.quantity.state)
        await self.message('/language')
        self.assertIsNone(await state.get_state())
        await self.callback('language:fr')
        self.assertEqual((await self.database.user(1))['language'], 'vi')

    async def test_english_purchase_flow_errors_and_delivery(self):
        self.shop.configuration = replace(self.configuration, support_username='shop_support')
        support = '<a href="https://t.me/shop_support">https://t.me/shop_support</a>'
        await self.callback('language:en')
        product_id = await self.database.add_product(
            'Mail Tiếng Việt', 'Mô tả gốc', 100, format='Email'
        )
        await self.database.add_inventory(product_id, [InventoryAccount(email='test@example.com')])
        await self.message('/buy')
        self.assertIn('Choose a product', self.last_text())
        await self.callback(f'product:{product_id}')
        self.assertIn('Mail Tiếng Việt', self.last_text())
        self.assertIn('Mô tả gốc', self.last_text())
        await self.callback(f'quantity:{product_id}')
        await self.message('2')
        self.assertIn('Only 1 accounts remain', self.last_text())
        await self.message('1')
        self.assertIn('Confirm Purchase', self.last_text())
        checkout = self.session.calls[-1].reply_markup.inline_keyboard[0][0].callback_data
        await self.callback(checkout)
        self.assertIn('Insufficient balance', self.last_text())
        self.assertIn('Contact admin: ' + support, self.last_text())
        topup = await self.database.create_topup(1, 10000)
        await self.database.process_topup(topup['id'], 999, True)
        await self.callback(checkout)
        document = next(
            call for call in reversed(self.session.calls) if isinstance(call, SendDocument)
        )
        self.assertIn('Purchase Successful', document.caption)
        self.assertIn('Mail Tiếng Việt', document.caption)
        self.assertIn('Contact admin: ' + support, document.caption)
        await self.message('/apidocs')
        self.assertIn('API Purchase Guide', self.last_text())
        self.assertIn(support, self.last_text())
        await self.message('/topup')
        self.assertIn('Add Funds To Wallet', self.last_text())
        self.assertIn(support, self.last_text())
        await self.message('/admin')
        self.assertIn('administrators only', self.last_text())

    async def test_manual_topup_is_processed_only_through_web(self):
        await self.message('/start')
        topup = await self.database.create_topup(1, 10000)
        await self.message(f'/approve {topup["id"]}', user_id=999)
        self.assertEqual((await self.database.user(1))['balance'], 0)
        response = await self.admin_request(
            'POST', f'/api/admin/topups/{topup["id"]}/decision', json={'approve': True}
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual((await self.database.user(1))['balance'], 10000)

    async def test_web_txt_import_uses_product_format_and_skips_duplicates(self):
        product_format = 'Email|Password|RefreshToken|ClientId|EmailRecovery|PasswordRecovery'
        product_id = await self.database.add_product('Hotmail', '', 150, format=product_format)
        raw = b'mail@example.com| pw |refresh|client|recovery@example.com|\nMAIL@example.com|duplicate|refresh|client|recovery@example.com|\n'
        response = await self.admin_request(
            'POST',
            f'/api/admin/products/{product_id}/inventory',
            content=raw,
            headers={'X-Product-Format': product_format},
        )
        self.assertEqual(response.json(), {'added': 1, 'skipped': 1})
        async with self.database.connect() as connection:
            row = await (
                await connection.execute(
                    'SELECT * FROM inventory WHERE product_id=?', (product_id,)
                )
            ).fetchone()
        self.assertEqual(row['email'], 'mail@example.com')
        self.assertEqual(row['password'], ' pw ')
        self.assertIsNone(row['recovery_password'])

    async def test_restock_notification_buy_button_opens_quantity_for_its_product(self):
        from app.telegram.restocks import RestockNotifier

        await self.message('/start')
        product_id = await self.database.add_product(
            'Hotmail Trust', '', 120, format='Email|Password'
        )
        content = '\n'.join(f'mail{index}@example.com|secret' for index in range(1001)).encode()
        response = await self.admin_request(
            'POST',
            f'/api/admin/products/{product_id}/inventory',
            content=content,
            headers={'X-Product-Format': 'Email|Password'},
        )
        self.assertEqual(response.status_code, 200)
        await RestockNotifier(self.database, self.configuration.admin_ids).deliver_next(self.bot)
        announcement = self.session.messages[-1]
        self.assertIn('Thêm: <b>1,001</b>', announcement.text)
        request = next(
            call for call in reversed(self.session.calls) if isinstance(call, SendMessage)
        )
        callback_data = request.reply_markup.inline_keyboard[0][0].callback_data
        self.assertEqual(callback_data, f'quantity:{product_id}')
        await self.callback(callback_data, source=announcement)
        state = self.dp.fsm.get_context(bot=self.bot, chat_id=1, user_id=1)
        self.assertEqual(await state.get_state(), ShopStates.quantity.state)
        self.assertIn('Hotmail Trust', self.last_text())

    async def test_telegram_attachments_cannot_import_stock(self):
        product_id = await self.database.add_product('Mail', '', 150, format='Email|Password')
        await self.message(f'/import {product_id}', user_id=999)
        download = await self.upload(b'mail@example.com|pw\n')
        download.assert_not_called()
        self.assertEqual((await self.database.product(product_id))['stock'], 0)
        response = await self.admin_request(
            'POST',
            f'/api/admin/products/{product_id}/inventory',
            content=b'mail@example.com|pw\nbroken-line\n',
            headers={'X-Product-Format': 'Email|Password'},
        )
        self.assertGreaterEqual(response.status_code, 400)
        self.assertEqual((await self.database.product(product_id))['stock'], 0)

    async def test_web_import_rejects_product_format_changed_after_prompt(self):
        product_id = await self.database.add_product('Mail', '', 150, format='Email|Password')
        await self.database.set_product(product_id, format='Username|Password')
        response = await self.admin_request(
            'POST',
            f'/api/admin/products/{product_id}/inventory',
            content=b'mail@example.com|pw\n',
            headers={'X-Product-Format': 'Email|Password'},
        )
        self.assertEqual(response.status_code, 409)
        self.assertEqual((await self.database.product(product_id))['stock'], 0)

    async def test_start_and_callback_without_start(self):
        await self.message('/start')
        self.assertIn('Social Account Store', self.last_text())
        self.assertIn('Khách &lt;A&gt;', self.last_text())
        await self.callback('menu:balance', user_id=2)
        self.assertIn('Hiện có: <b>0</b>', self.last_text())
        self.assertIn('Tổng đã nạp: 0\nTổng đã mua: 0', self.last_text())
        self.assertIsNotNone(await self.database.user(2))

    async def test_product_detail_actions_return_to_selected_product(self):
        self.shop.configuration = replace(self.configuration, support_username='shop_support')
        await self.message('/start')
        await self.database.add_product('Other product', '', 1)
        product_format = 'Email|Password|RefreshToken|ClientId'
        product_id = await self.database.add_product(
            'Hotmail Trusted Graph API', 'Format: ' + product_format, 150, format=product_format
        )
        await self.database.add_inventory(
            product_id,
            [
                InventoryAccount(email=f'mail{index}@example.com', password='pw')
                for index in range(2)
            ],
        )
        await self.callback(f'product:{product_id}')
        self.assertIn('Hotmail Trusted Graph API', self.last_text())
        self.assertIn('150', self.last_text())
        self.assertIn(
            '<a href="https://t.me/shop_support">https://t.me/shop_support</a>', self.last_text()
        )
        self.assertEqual(self.last_text().count(product_format), 1)
        rows = self.session.calls[-1].reply_markup.inline_keyboard
        self.assertEqual([len(row) for row in rows], [2, 2, 1])
        await self.callback(rows[0][0].callback_data)
        self.assertIn('file TXT', self.last_text())
        self.assertEqual(
            self.session.calls[-1].reply_markup.inline_keyboard[0][0].callback_data,
            f'product:{product_id}',
        )
        await self.callback(f'product:{product_id}')
        await self.callback(self.session.calls[-1].reply_markup.inline_keyboard[0][1].callback_data)
        self.assertIn(self.configuration.warranty_text, self.last_text())
        self.assertIn('Hotmail Trusted Graph API', self.last_text())
        await self.callback(f'product:{product_id}')
        await self.callback(self.session.calls[-1].reply_markup.inline_keyboard[1][1].callback_data)
        self.assertIn(f'product_id={product_id}&quantity=1', unescape(self.last_text()))
        key = await self.database.get_or_create_api_key(1)
        self.assertIn(key, self.last_text())
        self.assertEqual(
            self.session.calls[-1].reply_markup.inline_keyboard[0][0].callback_data,
            f'product:{product_id}',
        )
        await self.callback(f'product:{product_id}')
        await self.callback(self.session.calls[-1].reply_markup.inline_keyboard[1][0].callback_data)
        context = self.dp.fsm.get_context(bot=self.bot, chat_id=1, user_id=1)
        self.assertEqual(await context.get_state(), ShopStates.quantity.state)
        self.assertIn('1–2', self.last_text())
        back = next(
            button
            for row in self.session.calls[-1].reply_markup.inline_keyboard
            for button in row
            if button.callback_data == f'product:{product_id}'
        )
        await self.callback(back.callback_data)
        self.assertIsNone(await context.get_state())
        self.assertEqual(await self.database.history(1), [])

    async def test_out_of_stock_product_has_actions_but_cannot_be_bought(self):
        product_id = await self.database.add_product('Sold out', '', 150)
        await self.callback(f'product:{product_id}')
        self.assertIn('Tạm hết hàng', self.last_text())
        await self.callback(self.session.calls[-1].reply_markup.inline_keyboard[1][0].callback_data)
        self.assertIn('hết hàng', self.last_text())
        self.assertEqual(await self.database.history(1), [])
        await self.database.set_product(product_id, active=0)
        await self.callback(f'product_action:{product_id}:api')
        self.assertIn('không còn được bán', self.last_text())

    async def test_start_assigns_fixed_key_and_api_screen_only_displays_it(self):
        await self.message('/start')
        key = await self.database.get_or_create_api_key(1)
        self.assertRegex(key, r'^sk_[A-Za-z0-9_-]{43}$')
        self.assertFalse(key.startswith('sk_live_'))
        self.assertTrue(
            any(
                button.callback_data == 'menu:api'
                for row in self.session.calls[-1].reply_markup.inline_keyboard
                for button in row
            )
        )
        await self.callback('menu:api')
        displayed = re.search(r'<code>(sk_[^<]+)</code>', self.last_text()).group(1)
        self.assertEqual(displayed, key)
        self.assertTrue(self.session.calls[-1].protect_content)
        buttons = [
            button for row in self.session.calls[-1].reply_markup.inline_keyboard for button in row
        ]
        self.assertFalse(
            any(
                button.callback_data == 'api:reset' or 'Lấy API' in button.text
                for button in buttons
            )
        )
        self.assertEqual((await self.database.api_user(hash_api_key(key)))['user_id'], 1)
        before = len(self.session.calls)
        await self.callback('api:docs')
        docs = self.last_text()
        self.assertIn('GET ' + self.configuration.api_base_url + '/api/buy?api_key=' + key, docs)
        self.assertEqual(docs.count('?api_key=' + key), 6)
        self.assertNotIn('Authorization:', docs)
        self.assertIn('/api/stock?api_key=' + key, docs)
        self.assertNotIn('/public', docs)
        self.assertTrue(self.session.calls[-1].protect_content)
        self.assertEqual(
            sum(isinstance(message, SendMessage) for message in self.session.calls[before:]), 1
        )
        buttons = [
            button for row in self.session.calls[-1].reply_markup.inline_keyboard for button in row
        ]
        self.assertFalse(
            any((button.callback_data or '').startswith('guide:') for button in buttons)
        )
        await self.callback('guide:buy')
        self.assertNotIn('Idempotency-Key', self.last_text())
        self.assertNotIn('YOUR_API_KEY', self.last_text())
        self.assertIn(key, self.last_text())
        # Repeated starts, API visits and even a stale reset button must keep the key.
        self.assertEqual((await self.database.api_user(hash_api_key(key)))['user_id'], 1)
        for callback in ('api:reset', 'menu:api'):
            await self.callback(callback)
            self.assertIn(key, self.last_text())
        await self.message('/start')
        await self.message('/api')
        self.assertIn(key, self.last_text())
        self.assertEqual((await self.database.api_user(hash_api_key(key)))['user_id'], 1)
        await self.message('/start', user_id=2)
        other_key = await self.database.get_or_create_api_key(2)
        self.assertNotEqual(other_key, key)
        await self.message('/apidocs', user_id=2)
        self.assertIn(other_key, self.last_text())
        self.assertNotIn(key, self.last_text())

    async def test_payment_disabled_does_not_create_requests(self):
        for command in ('/topup', '/nap'):
            await self.message(command)
            self.assertIn('10.000', self.last_text())
        await self.callback('topup:20000')
        self.assertIn('Nạp tiền chưa mở', self.last_text())
        await self.message('20000')
        self.assertEqual(await self.database.topups(1), [])

    async def test_purchase_replay_history_and_file_recovery(self):
        await self.message('/start')
        topup = await self.database.create_topup(1, 20000)
        await self.database.process_topup(topup['id'], 999, True)
        output_format = 'Email|Password|RefreshToken|ClientId|EmailRecovery|PasswordRecovery'
        product_id = await self.database.add_product(
            'Hotmail <Test>', 'Description', 120, format=output_format
        )
        account = InventoryAccount(
            'user1',
            'pass,word',
            '001234',
            'one@example.com',
            'email-pw',
            'refresh-token',
            'client-id',
            'recovery@example.com',
            'recovery-pw',
        )
        await self.database.add_inventory(product_id, [account])
        for command in ('/buy', '/menu', '/mua'):
            await self.message(command)
            self.assertIn('Chọn sản phẩm muốn mua', self.last_text())
            self.assertIn(
                'Hotmail <Test>', self.session.calls[-1].reply_markup.inline_keyboard[0][0].text
            )
        await self.callback(f'product:{product_id}')
        await self.callback(f'quantity:{product_id}')
        await self.message('1')
        quote_method = self.session.calls[-1]
        token = quote_method.reply_markup.inline_keyboard[0][0].callback_data
        self.assertTrue(token.startswith('checkout:'))
        self.session.fail_next_document = True
        await self.callback(token)
        orders = await self.database.history(1)
        self.assertEqual(len(orders), 1)
        self.assertIsNone(orders[0]['delivered_at'])
        # Re-downloading must use the purchased format, even after the shop edits it.
        await self.database.set_product(product_id, format='Username|Password')
        await self.message('/history')
        await self.callback(f'order:{orders[0]["id"]}')
        docs = [message for message in self.session.calls if isinstance(message, SendDocument)]
        self.assertEqual(docs[-1].document.filename, orders[0]['order_id'] + '.txt')
        self.assertIn(orders[0]['order_id'], docs[-1].caption)
        self.assertIn(output_format, docs[-1].caption)
        self.assertIn('Mua Thành Công!', docs[-1].caption)
        self.assertIn('Hotmail &lt;Test&gt;', docs[-1].caption)
        self.assertIn('120', docs[-1].caption)
        self.assertIn(self.configuration.warranty_text, docs[-1].caption)
        self.assertNotIn('Số dư', docs[-1].caption)
        self.assertNotIn('Đơn lớn', docs[-1].caption)
        self.assertEqual(docs[-1].reply_markup.inline_keyboard[0][0].callback_data, 'menu:home')
        self.assertEqual(
            self.session.document_contents[docs[-1].document.filename].decode('utf-8'),
            'one@example.com|pass,word|refresh-token|client-id|recovery@example.com|recovery-pw\n',
        )
        self.assertIsNotNone((await self.database.history(1))[0]['delivered_at'])
        await self.callback(token)
        self.assertEqual((await self.database.user(1))['balance'], 19880)
        count = sum(isinstance(message, SendDocument) for message in self.session.calls)
        await self.callback(f'order:{orders[0]["id"]}', user_id=2)
        self.assertEqual(
            sum(isinstance(message, SendDocument) for message in self.session.calls), count
        )
        self.assertIn('Không tìm thấy', self.last_text())

    async def test_manual_topup_and_admin_permissions(self):
        await self.dp.storage.close()
        self.shop = Shop(replace(self.configuration, manual_topups_enabled=True), self.database)
        self.dp = self.shop.dispatcher()
        await self.callback('topup:custom')
        await self.message('abc')
        self.assertIn('Nhập số tiền', self.last_text())
        await self.message('30000')
        topups = await self.database.topups(1)
        self.assertEqual(len(topups), 1)
        topup_id = topups[0]['id']
        await self.message(f'/approve {topup_id}', user_id=1)
        self.assertEqual((await self.database.user(1))['balance'], 0)
        await self.message(f'/approve {topup_id}', user_id=999)
        self.assertEqual((await self.database.user(1))['balance'], 0)
        response = await self.admin_request(
            'POST', f'/api/admin/topups/{topup_id}/decision', json={'approve': True}
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual((await self.database.user(1))['balance'], 30000)
        await self.message(f'/approve {topup_id}', user_id=999)
        self.assertEqual((await self.database.user(1))['balance'], 30000)

    @patch(
        'app.telegram.handlers.payments.generate_bank_qr',
        new_callable=AsyncMock,
        return_value=b'png-from-pay2s',
    )
    async def test_pay2s_enables_topup_request_without_manual_mode(self, generate_qr):
        self.shop.configuration = replace(
            self.configuration,
            pay2s_webhook_enabled=True,
            manual_topups_enabled=False,
            bank_name='ACB',
            bank_account='0012345',
            bank_owner='SHOP',
        )
        await self.callback('menu:topup')
        menu_rows = self.session.calls[-1].reply_markup.inline_keyboard
        self.assertEqual(
            [[button.text for button in row] for row in menu_rows[:2]],
            [['10.000', '50.000', '100.000'], ['200.000', '500.000', '✏️ Số Khác']],
        )
        await self.callback('topup:10000')
        topups = await self.database.topups(1)
        self.assertEqual(len(topups), 1)
        self.assertEqual((await self.database.user(1))['balance'], 0)
        self.assertRegex(topups[0]['reference'], r'^[A-Z0-9]{13}$')
        photo = next(method for method in self.session.calls if isinstance(method, SendPhoto))
        self.assertEqual(photo.chat_id, 1)
        self.assertEqual(photo.photo.data, b'png-from-pay2s')
        self.assertIn('0012345', photo.caption)
        self.assertIn(topups[0]['reference'], photo.caption)
        self.assertIn('5 phút', photo.caption)
        self.assertIn('Yêu Cầu Nạp 10.000', photo.caption)
        self.assertIn('<b>STK:</b>', photo.caption)
        self.assertIn('<b>ACB ( Ngân hàng Á Châu )</b>', photo.caption)
        buttons = [button for row in photo.reply_markup.inline_keyboard for button in row]
        self.assertEqual(len(buttons), 1)
        self.assertEqual(buttons[0].callback_data, 'menu:home')
        self.assertIsNone(buttons[0].url)
        generate_qr.assert_awaited_once_with(
            '0012345', 'SHOP', 'ACB', 10000, topups[0]['reference']
        )

    @patch(
        'app.telegram.handlers.payments.generate_bank_qr',
        new_callable=AsyncMock,
        side_effect=PaymentQRError('Pay2S lỗi. Thử lại.'),
    )
    async def test_qr_failure_does_not_credit_and_retry_keeps_reference(self, generate_qr):
        self.shop.configuration = replace(
            self.configuration,
            pay2s_webhook_enabled=True,
            pay2s_gateway='ACB',
            bank_name='ACB',
            bank_account='0012345',
            bank_owner='SHOP',
        )
        await self.callback('topup:10000')
        row = (await self.database.topups(1))[0]
        self.assertIn('Thử lại', self.last_text())
        self.assertFalse(any(isinstance(call, SendPhoto) for call in self.session.calls))
        generate_qr.side_effect = None
        generate_qr.return_value = b'png-from-pay2s'
        await self.callback('topup:10000')
        retried = (await self.database.topups(1))[0]
        self.assertEqual(
            (row['reference'], row['expires_at']), (retried['reference'], retried['expires_at'])
        )
        self.assertEqual((await self.database.user(1))['balance'], 0)

    async def test_group_messages_ignored(self):
        await self.message('/start', user_id=10, chat_type='group')
        self.assertEqual(self.session.calls, [])
        self.assertIsNone(await self.database.user(10))

    @patch(
        'app.telegram.handlers.payments.generate_bank_qr',
        new_callable=AsyncMock,
        return_value=b'png',
    )
    async def test_bank_topup_uses_web_settings_and_respects_disable_switch(self, generate_qr):
        await self.database.set_settings(
            {
                'bank_name': 'MB Bank',
                'bank_account': '0099999',
                'bank_owner': 'WEB OWNER',
                'pay2s_gateway': 'MB',
                'bank_topups_enabled': 'true',
            }
        )
        await self.callback('topup:10000')
        topup = (await self.database.topups(1))[0]
        generate_qr.assert_awaited_once_with(
            '0099999', 'WEB OWNER', 'MB', 10000, topup['reference']
        )
        self.assertIn('0099999', self.session.messages[-1].caption)
        self.assertEqual(topup['bank_account'], '0099999')
        self.assertEqual(topup['bank_gateway'], 'MB')
        await self.database.set_settings({'bank_topups_enabled': 'false'})
        await self.callback('topup:50000')
        self.assertEqual(len(await self.database.topups(1)), 1)

    async def test_quantity_prompt_shows_details_and_accepts_chat_input(self):
        product_id = await self.database.add_product('Hotmail <Trusted>', '', 120)
        await self.database.add_inventory(
            product_id, [InventoryAccount(email=f'prompt{index}@example.com') for index in range(5)]
        )
        await self.callback(f'quantity:{product_id}')
        message = self.session.messages[-1]
        self.assertIn('Hotmail &lt;Trusted&gt;', message.text)
        self.assertIn('Đơn giá', message.text)
        self.assertIn('Tồn kho', message.text)
        self.assertIn('Số dư ví', message.text)
        self.assertIn('1–5', message.text)
        self.assertIn('<code>5</code>', message.text)
        self.assertIn('/cancel', message.text)
        self.assertEqual(
            [
                [button.callback_data for button in row]
                for row in message.reply_markup.inline_keyboard
            ],
            [[f'product:{product_id}']],
        )
        await self.message('3')
        self.assertIn('Số lượng: 3', self.last_text())
        self.assertIn('360', self.last_text())
        self.assertEqual((await self.database.user(1))['balance'], 0)
        self.assertEqual(await self.database.history(1), [])

    async def test_bank_topup_text_is_deleted_at_deadline_after_restart(self):
        self.shop.configuration = replace(self.configuration, manual_topups_enabled=True)
        await self.callback('topup:10000')
        message = self.session.messages[-1]
        topup = (await self.database.topups(1))[0]
        scheduled = await self.database.expiring_messages(2**40)
        self.assertEqual(len(scheduled), 1)
        self.assertEqual(scheduled[0]['message_id'], message.message_id)
        self.assertEqual(scheduled[0]['delete_at'], topup['expires_at'])
        restarted = Database(self.database.path)
        expiry = MessageExpiry(restarted)
        before = len(self.session.calls)
        await expiry.delete_due(self.bot, topup['expires_at'] - 1)
        self.assertEqual(len(self.session.calls), before)
        await expiry.delete_due(self.bot, topup['expires_at'])
        self.assertTrue(
            any(
                isinstance(call, DeleteMessage) and call.message_id == message.message_id
                for call in self.session.calls[before:]
            )
        )
        self.assertEqual(await restarted.expiring_messages(2**40), [])
        self.assertEqual(await restarted.ui_pages(1), [])
        self.assertEqual((await restarted.topups(1))[0]['id'], topup['id'])

    @patch(
        'app.telegram.handlers.payments.generate_bank_qr',
        new_callable=AsyncMock,
        return_value=b'png',
    )
    async def test_bank_topup_photo_is_scheduled_at_original_deadline(self, generate_qr):
        self.shop.configuration = replace(
            self.configuration,
            manual_topups_enabled=True,
            bank_name='ACB',
            bank_account='0012345',
            bank_owner='SHOP',
        )
        await self.callback('topup:10000')
        original = (await self.database.topups(1))[0]
        with patch(
            'app.telegram.handlers.payments.time.time', return_value=original['created_at'] + 60
        ):
            await self.callback('topup:10000')
        messages = [call for call in self.session.calls if isinstance(call, SendPhoto)]
        self.assertEqual(len(messages), 2)
        scheduled = await self.database.expiring_messages(2**40)
        self.assertEqual(len(scheduled), 2)
        self.assertEqual({row['delete_at'] for row in scheduled}, {original['expires_at']})
        self.assertEqual(len(await self.database.topups(1)), 1)

    @patch(
        'app.telegram.handlers.payments.generate_usdt_qr',
        new_callable=AsyncMock,
        return_value=b'png',
    )
    async def test_usdt_topup_photo_expires_and_delete_failure_is_retried(self, generate_qr):
        self.shop.configuration = replace(
            self.configuration,
            usdt_bep20_enabled=True,
            usdt_bep20_wallet='0x' + '1' * 40,
        )
        await self.callback('topup_usdt:10000')
        message = self.session.messages[-1]
        self.assertIn('USDT BEP-20', message.caption)
        topup = (await self.database.topups(1))[0]
        scheduled = (await self.database.expiring_messages(2**40))[0]
        self.assertEqual(scheduled['message_id'], message.message_id)
        self.assertEqual(scheduled['delete_at'], topup['expires_at'])
        self.session.fail_next_delete = 'offline'
        await self.shop.admin.expiry.delete_due(self.bot, topup['expires_at'])
        pending = await self.database.expiring_messages(2**40)
        self.assertEqual(len(pending), 1)
        self.assertEqual(pending[0]['delete_at'], topup['expires_at'] + 5)
        await self.shop.admin.expiry.delete_due(self.bot, topup['expires_at'] + 5)
        self.assertEqual(await self.database.expiring_messages(2**40), [])
        self.assertEqual((await self.database.user(1))['balance'], 0)
        self.assertEqual((await self.database.topups(1))[0]['id'], topup['id'])

    async def test_cancel_clears_quantity_and_bare_numbers_do_not_topup(self):
        await self.message('/start')
        product_id = await self.database.add_product('Mail', '', 120)
        await self.database.add_inventory(
            product_id, [InventoryAccount(email='one@example.com', password='pw')]
        )
        await self.callback(f'quantity:{product_id}')
        context = self.dp.fsm.get_context(bot=self.bot, chat_id=1, user_id=1)
        self.assertEqual(await context.get_state(), ShopStates.quantity.state)
        await self.message('/cancel')
        self.assertIsNone(await context.get_state())
        await self.message('20000')
        self.assertEqual(await self.database.topups(1), [])
        self.assertEqual(await self.database.history(1), [])

    async def test_bot_limit_is_20000_and_rejects_oversized_pending_quotes(self):
        await self.message('/start')
        topup = await self.database.create_topup(1, 20000)
        await self.database.process_topup(topup['id'], 999, True)
        product_id = await self.database.add_product('Bulk', '', 1, format='Email')
        await self.database.add_inventory(
            product_id, [InventoryAccount(email=f'm{index}@example.com') for index in range(20001)]
        )
        await self.callback(f'quantity:{product_id}')
        self.assertIn('1–20000', self.last_text())
        await self.message('20001')
        self.assertIn('tối đa 20.000', self.last_text())
        self.assertEqual(await self.database.history(1), [])
        with self.assertRaisesRegex(ShopError, '20.000'):
            await self.database.create_quote(1, product_id, 20001)
        valid = await self.database.create_quote(1, product_id, 20000)
        async with self.database.connect() as connection:
            await connection.execute(
                'UPDATE quotes SET quantity=20001 WHERE token=?', (valid['token'],)
            )
            await connection.commit()
        await self.callback('checkout:' + valid['token'])
        self.assertEqual((await self.database.user(1))['balance'], 20000)
        await self.message('20000')
        token = self.session.messages[-1].reply_markup.inline_keyboard[0][0].callback_data
        await self.callback(token)
        orders = await self.database.history(1)
        self.assertEqual([row['quantity'] for row in orders], [20000])
        document = next(
            call for call in reversed(self.session.calls) if isinstance(call, SendDocument)
        )
        self.assertEqual(
            len(self.session.document_contents[document.document.filename].splitlines()), 20000
        )
        self.assertFalse(Path(document.document.path).exists())

    async def test_inflight_upload_blocks_parallel_bot_and_api_orders(self):
        await self.message('/start')
        topup = await self.database.create_topup(1, 10000)
        await self.database.process_topup(topup['id'], 999, True)
        product_id = await self.database.add_product('Mail', '', 100, format='Email')
        await self.database.add_inventory(
            product_id, [InventoryAccount(email=f'{index}@example.com') for index in range(3)]
        )
        first = await self.database.create_quote(1, product_id, 1)
        second = await self.database.create_quote(1, product_id, 1)
        self.session.document_started = asyncio.Event()
        self.session.release_document = asyncio.Event()
        task = asyncio.create_task(self.callback('checkout:' + first['token']))
        try:
            await asyncio.wait_for(self.session.document_started.wait(), timeout=5)
            await asyncio.wait_for(self.callback('checkout:' + second['token']), timeout=1)
            alerts = [
                call
                for call in self.session.calls
                if isinstance(call, AnswerCallbackQuery) and call.show_alert
            ]
            self.assertIn('đang có đơn hàng', alerts[-1].text)
            app = create_app(self.configuration, self.database)
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app), base_url='http://test'
            ) as client:
                key = await self.database.get_or_create_api_key(1)
                response = await client.get(
                    '/api/buy', params={'api_key': key, 'product_id': product_id, 'quantity': 1}
                )
                self.assertEqual(response.status_code, 409)
                self.assertEqual(response.json()['error']['code'], 'order_in_progress')
                await self.database.ensure_user(2, None, 'Other')
                key2 = await self.database.get_or_create_api_key(2)
                response = await client.get(
                    '/api/buy', params={'api_key': key2, 'product_id': product_id, 'quantity': 1}
                )
                self.assertEqual(response.status_code, 503)
            self.assertEqual(len(await self.database.history(1)), 1)
        finally:
            self.session.release_document.set()
            await asyncio.wait_for(task, timeout=5)
        await self.callback('checkout:' + second['token'])
        self.assertEqual(len(await self.database.history(1)), 2)
        self.assertEqual(sum(isinstance(call, SendDocument) for call in self.session.calls), 2)

    async def test_bot_can_buy_all_stock_above_100_and_accept_four_digit_quantity(self):
        await self.message('/start')
        topup = await self.database.create_topup(1, 20000)
        await self.database.process_topup(topup['id'], 999, True)
        product_id = await self.database.add_product('Bulk mail', '', 1)
        await self.database.add_inventory(
            product_id,
            [InventoryAccount(username=f'bulk{index}', password='pw') for index in range(1001)],
        )
        await self.callback(f'quantity:{product_id}')
        self.assertIn('1–1001', self.last_text())
        await self.message('0')
        self.assertEqual(await self.database.history(1), [])
        await self.message('1002')
        self.assertIn('1001', self.last_text())
        self.assertEqual((await self.database.user(1))['balance'], 20000)
        await self.message('1001')
        confirmation = self.session.calls[-1]
        token = confirmation.reply_markup.inline_keyboard[0][0].callback_data
        self.assertTrue(token.startswith('checkout:'))
        await self.callback(token)
        orders = await self.database.history(1)
        self.assertEqual(len(orders), 1)
        self.assertEqual(orders[0]['quantity'], 1001)
        self.assertEqual((await self.database.product(product_id))['stock'], 0)
        self.assertEqual((await self.database.user(1))['balance'], 18999)
        document = next(
            method for method in reversed(self.session.calls) if isinstance(method, SendDocument)
        )
        self.assertTrue(document.document.filename.endswith('.txt'))
        rows = (
            self.session.document_contents[document.document.filename].decode('utf-8').splitlines()
        )
        self.assertEqual(len(rows), 1001)

    async def test_retired_admin_commands_and_old_buttons_cannot_manage_shop(self):
        product_id = await self.database.add_product('Mail', '', 100, format='Email|Password')
        await self.database.ensure_user(1, '', 'Customer')
        topup = await self.database.create_topup(1, 10000)
        for command in (
            '/addproduct New|Description|100',
            '/products',
            '/stock',
            f'/import {product_id}',
            f'/format {product_id} Username|Password',
            f'/type {product_id} changed',
            f'/price {product_id} 999',
            f'/active {product_id} 0',
            '/pending',
            f'/approve {topup["id"]}',
            f'/reject {topup["id"]}',
            '/paymentissues',
            '/webadmin',
            '/api',
            '/apidocs',
            '/language',
            '/start',
        ):
            await self.message(command, user_id=999)
            self.assertIn('/admin', self.last_text())
            self.assertNotIn('sk_', self.last_text())
        for callback in ('menu:api', 'api:reset', 'language:en', 'checkout:' + 'a' * 24):
            await self.callback(callback, user_id=999)
            self.assertNotIn('sk_', self.last_text())
        product = await self.database.product(product_id)
        self.assertEqual(
            (product['price'], product['active'], product['format'], product['product_type']),
            (100, 1, 'Email|Password', 'default'),
        )
        self.assertEqual(len(await self.database.products(False, limit=-1)), 1)
        self.assertEqual((await self.database.user(1))['balance'], 0)
        self.assertEqual((await self.database.topups(user_id=1))[0]['status'], 'pending')

    async def test_admin_key_is_deleted_at_60_seconds_without_another_update(self):
        await self.message('/admin', user_id=999)
        key_message = self.session.messages[-1]
        scheduled = await self.database.expiring_messages(2**40)
        self.assertEqual(len(scheduled), 1)
        self.assertEqual(scheduled[0]['message_id'], key_message.message_id)
        deadline = scheduled[0]['delete_at']
        import time

        self.assertLessEqual(abs(deadline - int(time.time()) - 60), 1)
        await self.shop.admin.expiry.delete_due(self.bot, deadline - 1)
        self.assertIn(key_message.message_id, await self.database.ui_pages(999))
        await self.shop.admin.expiry.delete_due(self.bot, deadline)
        self.assertEqual(await self.database.ui_pages(999), [])
        self.assertEqual(await self.database.expiring_messages(2**40), [])
        self.assertTrue(
            any(
                isinstance(call, DeleteMessage) and call.message_id == key_message.message_id
                for call in self.session.calls
            )
        )

    async def test_admin_key_cleanup_survives_restart_and_already_deleted_message(self):
        await self.message('/admin', user_id=999)
        restarted_database = Database(self.database.path)
        await restarted_database.initialize()
        expiry = MessageExpiry(restarted_database)
        self.session.fail_next_delete = 'message to delete not found'
        await expiry.delete_due(self.bot, 2**40)
        self.assertEqual(await restarted_database.expiring_messages(2**40), [])

    async def test_admin_key_cleanup_retries_telegram_failure(self):
        await self.message('/admin', user_id=999)
        scheduled = (await self.database.expiring_messages(2**40))[0]
        deadline = scheduled['delete_at']
        self.session.fail_next_delete = 'offline'
        await self.shop.admin.expiry.delete_due(self.bot, deadline)
        pending = await self.database.expiring_messages(deadline + 5)
        self.assertEqual(len(pending), 1)
        self.assertEqual(pending[0]['delete_at'], deadline + 5)
        await self.shop.admin.expiry.delete_due(self.bot, deadline + 5)
        self.assertEqual(await self.database.expiring_messages(2**40), [])

    async def test_expiry_worker_follows_dispatcher_lifecycle(self):
        await self.dp.emit_startup(bot=self.bot)
        try:
            self.assertIsNotNone(self.shop.admin.expiry.task)
            self.assertFalse(self.shop.admin.expiry.task.done())
        finally:
            await self.dp.emit_shutdown(bot=self.bot)
        self.assertIsNone(self.shop.admin.expiry.task)

    async def test_startup_replaces_old_admin_command_menu(self):
        await setup_commands(self.bot, self.configuration.admin_ids)
        menus = [call for call in self.session.calls if isinstance(call, SetMyCommands)]
        admin_menu = next(call for call in menus if getattr(call.scope, 'chat_id', None) == 999)
        self.assertEqual([command.command for command in admin_menu.commands], ['admin'])

    async def test_admin_key_is_deleted_immediately_when_scheduling_fails(self):
        with patch.object(
            self.database, 'schedule_message_deletion', new_callable=AsyncMock
        ) as schedule:
            schedule.side_effect = RuntimeError('storage unavailable')
            await self.message('/admin', user_id=999)
        key_message = next(
            message for message in self.session.messages if 'sk_' in (message.text or '')
        )
        self.assertTrue(
            any(
                isinstance(call, DeleteMessage) and call.message_id == key_message.message_id
                for call in self.session.calls
            )
        )
        self.assertNotIn('sk_', self.last_text())


if __name__ == '__main__':
    unittest.main()
