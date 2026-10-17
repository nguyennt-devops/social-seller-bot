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
        self.document_started = None
        self.release_document = None

    async def close(self):
        pass

    def new_message_id(self):
        self.last_message_id += 1
        return self.last_message_id

    async def make_request(self, bot, method, timeout=None):
        self.calls.append(method)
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
        self.db = Database(str(Path(self.temp.name) / 'shop.db'))
        await self.db.init()
        self.cfg = Config(bot_token='123456:FAKE_TEST_TOKEN', admin_ids=frozenset({999}))
        self.shop = Shop(self.cfg, self.db)
        self.dp = self.shop.dispatcher()
        self.session = FakeTelegramSession()
        self.bot = Bot(self.cfg.bot_token, session=self.session)
        self.counter = 0

    async def asyncTearDown(self):
        await self.dp.storage.close()
        await self.bot.session.close()
        self.temp.cleanup()

    def user(self, uid):
        return User(id=uid, is_bot=False, first_name='Khách <A>', username=f'user{uid}')

    async def message(self, text, uid=1, chat_type='private'):
        self.counter += 1
        entities = (
            [MessageEntity(type='bot_command', offset=0, length=len(text.split()[0]))]
            if text.startswith('/')
            else []
        )
        m = Message(
            message_id=self.session.new_message_id(),
            date=NOW,
            chat=Chat(id=uid, type=chat_type),
            from_user=self.user(uid),
            text=text,
            entities=entities,
        )
        await self.dp.feed_update(self.bot, Update(update_id=self.counter, message=m))
        return m

    async def callback(self, data, uid=1, source=None):
        self.counter += 1
        m = source or Message(
            message_id=1, date=NOW, chat=Chat(id=uid, type='private'), text='Menu'
        )
        call = CallbackQuery(
            id=str(self.counter),
            from_user=self.user(uid),
            chat_instance='test',
            message=m,
            data=data,
        )
        await self.dp.feed_update(self.bot, Update(update_id=self.counter, callback_query=call))

    async def upload(self, content, name='inventory.txt', uid=999):
        self.counter += 1
        message = Message(
            message_id=self.session.new_message_id(),
            date=NOW,
            chat=Chat(id=uid, type='private'),
            from_user=self.user(uid),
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
        self.assertEqual(await self.db.ui_pages(1), [self.session.messages[-1].message_id])
        await self.callback('menu:language', source=self.session.messages[-1])
        self.assertEqual(await self.db.ui_pages(1), [self.session.messages[-1].message_id])

    async def test_cleanup_survives_restart_and_is_isolated_per_user(self):
        await self.message('/start')
        old = self.session.messages[-1]
        await self.message('/start', uid=2)
        other = self.session.messages[-1]
        await self.dp.storage.close()
        self.db = Database(self.db.path)
        await self.db.init()
        self.shop = Shop(self.cfg, self.db)
        self.dp = self.shop.dispatcher()
        before = len(self.session.calls)
        incoming = await self.message('/balance')
        deleted = [call for call in self.session.calls[before:] if isinstance(call, DeleteMessage)]
        self.assertEqual(
            [(call.chat_id, call.message_id) for call in deleted],
            [(1, old.message_id), (1, incoming.message_id)],
        )
        self.assertEqual(await self.db.ui_pages(2), [other.message_id])

    async def test_processed_commands_quantities_and_amounts_are_deleted(self):
        command = await self.message('/start')
        pid = await self.db.add_product('Mail', '', 100, format='Email')
        await self.db.add_inventory(
            pid, [InventoryAccount(email=f'customer{i}@example.com') for i in range(5)]
        )
        await self.callback(f'quantity:{pid}')
        quantity = await self.message('5')
        self.assertIn('Số lượng: 5', self.last_text())
        await self.callback(f'quantity:{pid}')
        invalid = await self.message('abc')
        self.assertIn('Nhập số lượng', self.last_text())
        self.shop.cfg = replace(self.cfg, manual_topups_enabled=True)
        await self.callback('topup:custom')
        amount = await self.message('20000')
        self.assertEqual((await self.db.topups(1))[0]['amount'], 20000)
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
        self.assertIn(command.message_id, await self.db.ui_pages(1))
        await self.message('/balance')
        self.assertIn('Số Dư Của Bạn', self.last_text())
        self.assertNotIn(command.message_id, await self.db.ui_pages(1))

    async def test_order_documents_are_preserved_even_when_using_their_back_button(self):
        await self.message('/start')
        topup = await self.db.create_topup(1, 10000)
        await self.db.process_topup(topup['id'], 999, True)
        pid = await self.db.add_product('Mail', '', 100, format='Email')
        await self.db.add_inventory(pid, [InventoryAccount(email='customer@example.com')])
        await self.callback(f'quantity:{pid}')
        await self.message('1')
        confirmation = self.session.messages[-1]
        checkout = confirmation.reply_markup.inline_keyboard[0][0].callback_data
        await self.callback(checkout, source=confirmation)
        receipt = self.session.messages[-1]
        self.assertIsNotNone(receipt.document)
        self.assertEqual(await self.db.ui_pages(1), [])
        before = len(self.session.calls)
        await self.callback('menu:home', source=receipt)
        await self.message('/balance')
        deleted = [
            call.message_id
            for call in self.session.calls[before:]
            if isinstance(call, DeleteMessage)
        ]
        self.assertNotIn(receipt.message_id, deleted)
        orders = await self.db.history(1)
        await self.callback(f'order:{orders[0]["id"]}')
        downloaded = self.session.messages[-1]
        await self.callback('menu:home', source=downloaded)
        deleted = [
            call.message_id for call in self.session.calls if isinstance(call, DeleteMessage)
        ]
        self.assertNotIn(downloaded.message_id, deleted)
        self.assertEqual(len(await self.db.history(1)), 1)

    async def test_undeletable_menu_loses_buttons_and_network_failure_is_retried(self):
        await self.message('/start')
        old = self.session.messages[-1]
        self.session.fail_next_delete = "message can't be deleted"
        await self.message('/balance')
        edits = [call for call in self.session.calls if isinstance(call, EditMessageReplyMarkup)]
        self.assertEqual(edits[-1].message_id, old.message_id)
        self.assertIsNone(edits[-1].reply_markup)
        self.assertNotIn(old.message_id, await self.db.ui_pages(1))
        previous = self.session.messages[-1]
        self.session.fail_next_delete = 'offline'
        await self.message('/start')
        self.assertIn(previous.message_id, await self.db.ui_pages(1))
        await self.message('/balance')
        self.assertNotIn(previous.message_id, await self.db.ui_pages(1))

    async def test_old_untracked_menu_is_deleted_when_clicked(self):
        await self.message('/start')
        source = self.session.messages[-1].model_copy(update={'message_id': 9999})
        await self.callback('menu:balance', source=source)
        deleted = [
            call.message_id for call in self.session.calls if isinstance(call, DeleteMessage)
        ]
        self.assertIn(9999, deleted)

    @patch('app.telegram.handlers.payments.generate_payment_qr', new_callable=AsyncMock)
    async def test_topup_qr_is_deleted_on_navigation(self, generate_qr):
        generate_qr.return_value = b'fake-png'
        self.shop.cfg = replace(
            self.cfg,
            manual_topups_enabled=True,
            bank_name='ACB',
            bank_account='123',
            bank_owner='SHOP',
        )
        await self.callback('topup:10000')
        photo = self.session.messages[-1]
        self.assertIn(photo.message_id, await self.db.ui_pages(1))
        await self.message('/start')
        deleted = [
            call.message_id for call in self.session.calls if isinstance(call, DeleteMessage)
        ]
        self.assertIn(photo.message_id, deleted)

    async def test_admin_multi_message_page_is_removed_together_on_next_navigation(self):
        for index in range(21):
            await self.db.add_product(f'Product {index}', '', 100)
        await self.message('/products_admin', uid=999)
        pages = await self.db.ui_pages(999)
        self.assertEqual(len(pages), 2)
        self.assertIn('Tên sản phẩm', self.last_text())
        self.assertIn('Product Type', self.last_text())
        self.assertIn('Trạng thái', self.last_text())
        await self.message('/admin_admin', uid=999)
        deleted = [
            call.message_id for call in self.session.calls if isinstance(call, DeleteMessage)
        ]
        self.assertTrue(set(pages) <= set(deleted))
        self.assertEqual(len(await self.db.ui_pages(999)), 1)

    async def test_admin_can_create_product_with_compact_format_syntax(self):
        await self.message(
            '/addproduct_admin Outlook Trusted Graph API|Email|Password|RefreshToken|'
            'ClientId|EmailRecovery|150|email_outlook_graph',
            uid=999,
        )
        product = (await self.db.products(False))[0]
        self.assertEqual(product['name'], 'Outlook Trusted Graph API')
        self.assertEqual(product['price'], 150)
        self.assertEqual(product['format'], 'Email|Password|RefreshToken|ClientId|EmailRecovery')
        self.assertEqual(product['product_type'], 'email_outlook_graph')

    async def test_command_menus_follow_admin_ids_and_sync_once_per_chat(self):
        await self.message('/start')
        await self.message('/balance')
        await self.message('/start', uid=999)
        menus = [call for call in self.session.calls if isinstance(call, SetMyCommands)]
        self.assertEqual(len(menus), 2)
        self.assertEqual(menus[0].scope.chat_id, 1)
        self.assertEqual(menus[1].scope.chat_id, 999)
        user_commands = {command.command for command in menus[0].commands}
        admin_commands = {command.command for command in menus[1].commands}
        self.assertNotIn('admin', user_commands)
        self.assertNotIn('id', user_commands)
        self.assertEqual(user_commands & admin_commands, {'language'})
        self.assertTrue(
            {'admin_admin', 'import_admin', 'approve_admin', 'paymentissues_admin'}
            <= admin_commands
        )

    async def test_user_cannot_run_admin_commands_manually(self):
        await self.message('/admin_admin')
        self.assertIn('Lệnh không tồn tại.', self.last_text())
        await self.message('/addproduct_admin Test|Description|100')
        self.assertIn('Lệnh không tồn tại.', self.last_text())
        self.assertEqual(await self.db.products(False), [])

    async def test_unknown_command_reports_that_it_does_not_exist(self):
        await self.message('/command-that-does-not-exist')
        self.assertIn('Lệnh không tồn tại.', self.last_text())

    async def test_language_picker_defaults_to_vietnamese_and_matches_layout(self):
        await self.message('/start')
        self.assertEqual((await self.db.user(1))['language'], 'vi')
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
        self.assertEqual((await self.db.user(1))['language'], 'en')
        menus = [call for call in self.session.calls if isinstance(call, SetMyCommands)]
        self.assertEqual(menus[-1].commands[0].description, 'Open Main Menu')
        await self.message('/balance')
        self.assertIn('Your Balance', self.last_text())
        self.assertNotIn('đ', self.last_text())
        await self.message('/start', uid=2)
        self.assertIn('Chào ', self.last_text())
        await self.dp.storage.close()
        # Recreate both storage access and dispatcher as on a bot restart.
        self.db = Database(self.db.path)
        await self.db.init()
        self.shop = Shop(self.cfg, self.db)
        self.dp = self.shop.dispatcher()
        await self.message('/start')
        self.assertIn('Hello Khách &lt;A&gt;', self.last_text())
        rows = self.session.calls[-1].reply_markup.inline_keyboard
        self.assertEqual(rows[0][0].text, '🛍 Products')
        await self.callback('language:vi')
        await self.message('/balance')
        self.assertIn('Số Dư Của Bạn', self.last_text())

    async def test_admin_language_menu_keeps_only_admin_commands(self):
        await self.message('/language', uid=999)
        await self.callback('language:en', uid=999)
        menus = [call for call in self.session.calls if isinstance(call, SetMyCommands)]
        commands = {command.command: command.description for command in menus[-1].commands}
        self.assertEqual(commands['admin_admin'], 'Administration Guide')
        self.assertIn('language', commands)
        self.assertNotIn('buy', commands)
        self.assertNotIn('balance', commands)
        await self.message('/admin_admin', uid=999)
        self.assertIn('Shop Administration', self.last_text())

    async def test_language_picker_clears_input_and_rejects_unsupported_language(self):
        pid = await self.db.add_product('Mail', '', 100)
        await self.db.add_inventory(pid, [InventoryAccount(email='test@example.com')])
        await self.callback(f'quantity:{pid}')
        state = self.dp.fsm.get_context(bot=self.bot, chat_id=1, user_id=1)
        self.assertEqual(await state.get_state(), ShopStates.quantity.state)
        await self.message('/language')
        self.assertIsNone(await state.get_state())
        await self.callback('language:fr')
        self.assertEqual((await self.db.user(1))['language'], 'vi')

    async def test_english_purchase_flow_errors_and_delivery(self):
        self.shop.cfg = replace(self.cfg, support_username='shop_support')
        support = '<a href="https://t.me/shop_support">https://t.me/shop_support</a>'
        await self.callback('language:en')
        pid = await self.db.add_product('Mail Tiếng Việt', 'Mô tả gốc', 100, format='Email')
        await self.db.add_inventory(pid, [InventoryAccount(email='test@example.com')])
        await self.message('/buy')
        self.assertIn('Choose a product', self.last_text())
        await self.callback(f'product:{pid}')
        self.assertIn('Mail Tiếng Việt', self.last_text())
        self.assertIn('Mô tả gốc', self.last_text())
        await self.callback(f'quantity:{pid}')
        await self.message('2')
        self.assertIn('Only 1 accounts remain', self.last_text())
        await self.message('1')
        self.assertIn('Confirm Purchase', self.last_text())
        checkout = self.session.calls[-1].reply_markup.inline_keyboard[0][0].callback_data
        await self.callback(checkout)
        self.assertIn('Insufficient balance', self.last_text())
        self.assertIn('Contact admin: ' + support, self.last_text())
        topup = await self.db.create_topup(1, 10000)
        await self.db.process_topup(topup['id'], 999, True)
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
        await self.message('/admin_admin')
        self.assertIn('command does not exist', self.last_text())

    async def test_manual_topup_notification_uses_recipient_language(self):
        await self.callback('language:en')
        topup = await self.db.create_topup(1, 10000)
        await self.message(f'/approve_admin {topup["id"]}', uid=999)
        notices = [call for call in self.session.calls if isinstance(call, SendMessage)]
        self.assertEqual(notices[-1].chat_id, 1)
        self.assertIn('Topup ', notices[-1].text)
        self.assertIn('has been credited', notices[-1].text)
        self.assertIn('Yêu cầu #', notices[-2].text)

    async def test_txt_import_uses_product_format_and_skips_duplicates(self):
        fmt = 'Email|Password|RefreshToken|ClientId|EmailRecovery|PasswordRecovery'
        pid = await self.db.add_product('Hotmail', '', 150, format=fmt)
        await self.message(f'/import_admin {pid}', uid=999)
        self.assertIn(fmt, self.last_text())
        self.assertIn('TXT', self.last_text())
        raw = (
            b'mail@example.com| pw |refresh|client|recovery@example.com|\n'
            b'MAIL@example.com|duplicate|refresh|client|recovery@example.com|\n'
        )
        await self.upload(raw, name='inventory.TXT')
        self.assertIn('thêm 1, bỏ qua 1', self.last_text())
        async with self.db.connect() as conn:
            row = await (
                await conn.execute('SELECT * FROM inventory WHERE product_id=?', (pid,))
            ).fetchone()
        self.assertEqual(row['email'], 'mail@example.com')
        self.assertEqual(row['password'], ' pw ')
        self.assertIsNone(row['recovery_password'])
        self.assertEqual((await self.db.product(pid))['stock'], 1)
        state = self.dp.fsm.get_context(bot=self.bot, chat_id=999, user_id=999)
        self.assertIsNone(await state.get_state())

    async def test_invalid_txt_import_is_atomic_and_only_txt_attachments_are_accepted(self):
        pid = await self.db.add_product('Mail', '', 150, format='Email|Password')
        await self.message(f'/import_admin {pid}', uid=999)
        download = await self.upload(b'mail@example.com|pw\n', name='inventory.dat')
        download.assert_not_called()
        self.assertIn('.txt', self.last_text())
        await self.upload(b'mail@example.com|pw\nbroken-line\n')
        self.assertIn('Dòng 2:', self.last_text())
        self.assertEqual((await self.db.product(pid))['stock'], 0)
        await self.upload(b'mail@example.com|pw\n')
        self.assertEqual((await self.db.product(pid))['stock'], 1)

    async def test_import_rejects_product_format_changed_after_prompt(self):
        pid = await self.db.add_product('Mail', '', 150, format='Email|Password')
        await self.message(f'/import_admin {pid}', uid=999)
        await self.db.set_product(pid, format='Username|Password')
        download = await self.upload(b'mail@example.com|pw\n')
        download.assert_not_called()
        self.assertIn('Format sản phẩm đã thay đổi', self.last_text())
        self.assertEqual((await self.db.product(pid))['stock'], 0)

    async def test_start_and_callback_without_start(self):
        await self.message('/start')
        self.assertIn('Social Account Store', self.last_text())
        self.assertIn('Khách &lt;A&gt;', self.last_text())
        await self.callback('menu:balance', uid=2)
        self.assertIn('Hiện có: <b>0</b>', self.last_text())
        self.assertIn('Tổng đã nạp: 0\nTổng đã mua: 0', self.last_text())
        self.assertIsNotNone(await self.db.user(2))

    async def test_product_detail_actions_return_to_selected_product(self):
        self.shop.cfg = replace(self.cfg, support_username='shop_support')
        await self.message('/start')
        await self.db.add_product('Other product', '', 1)
        fmt = 'Email|Password|RefreshToken|ClientId'
        pid = await self.db.add_product(
            'Hotmail Trusted Graph API', 'Format: ' + fmt, 150, format=fmt
        )
        await self.db.add_inventory(
            pid, [InventoryAccount(email=f'mail{i}@example.com', password='pw') for i in range(2)]
        )
        await self.callback(f'product:{pid}')
        self.assertIn('Hotmail Trusted Graph API', self.last_text())
        self.assertIn('150', self.last_text())
        self.assertIn(
            '<a href="https://t.me/shop_support">https://t.me/shop_support</a>', self.last_text()
        )
        self.assertEqual(self.last_text().count(fmt), 1)
        rows = self.session.calls[-1].reply_markup.inline_keyboard
        self.assertEqual([len(row) for row in rows], [2, 2, 1])
        await self.callback(rows[0][0].callback_data)
        self.assertIn('file TXT', self.last_text())
        self.assertEqual(
            self.session.calls[-1].reply_markup.inline_keyboard[0][0].callback_data,
            f'product:{pid}',
        )
        await self.callback(f'product:{pid}')
        await self.callback(self.session.calls[-1].reply_markup.inline_keyboard[0][1].callback_data)
        self.assertIn(self.cfg.warranty_text, self.last_text())
        self.assertIn('Hotmail Trusted Graph API', self.last_text())
        await self.callback(f'product:{pid}')
        await self.callback(self.session.calls[-1].reply_markup.inline_keyboard[1][1].callback_data)
        self.assertIn(f'product_id={pid}&quantity=1', unescape(self.last_text()))
        key = await self.db.get_or_create_api_key(1)
        self.assertIn(key, self.last_text())
        self.assertEqual(
            self.session.calls[-1].reply_markup.inline_keyboard[0][0].callback_data,
            f'product:{pid}',
        )
        await self.callback(f'product:{pid}')
        await self.callback(self.session.calls[-1].reply_markup.inline_keyboard[1][0].callback_data)
        context = self.dp.fsm.get_context(bot=self.bot, chat_id=1, user_id=1)
        self.assertEqual(await context.get_state(), ShopStates.quantity.state)
        self.assertIn('1–2', self.last_text())
        await self.callback(self.session.calls[-1].reply_markup.inline_keyboard[0][0].callback_data)
        self.assertIsNone(await context.get_state())
        self.assertEqual(await self.db.history(1), [])

    async def test_out_of_stock_product_has_actions_but_cannot_be_bought(self):
        pid = await self.db.add_product('Sold out', '', 150)
        await self.callback(f'product:{pid}')
        self.assertIn('Tạm hết hàng', self.last_text())
        await self.callback(self.session.calls[-1].reply_markup.inline_keyboard[1][0].callback_data)
        self.assertIn('hết hàng', self.last_text())
        self.assertEqual(await self.db.history(1), [])
        await self.db.set_product(pid, active=0)
        await self.callback(f'product_action:{pid}:api')
        self.assertIn('không còn được bán', self.last_text())

    async def test_start_assigns_fixed_key_and_api_screen_only_displays_it(self):
        await self.message('/start')
        key = await self.db.get_or_create_api_key(1)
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
        self.assertEqual((await self.db.api_user(hash_api_key(key)))['user_id'], 1)
        before = len(self.session.calls)
        await self.callback('api:docs')
        docs = self.last_text()
        self.assertIn('GET ' + self.cfg.api_base_url + '/api/buy?api_key=' + key, docs)
        self.assertEqual(docs.count('?api_key=' + key), 6)
        self.assertNotIn('Authorization:', docs)
        self.assertIn('/api/stock?api_key=' + key, docs)
        self.assertNotIn('/public', docs)
        self.assertTrue(self.session.calls[-1].protect_content)
        self.assertEqual(sum(isinstance(m, SendMessage) for m in self.session.calls[before:]), 1)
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
        self.assertEqual((await self.db.api_user(hash_api_key(key)))['user_id'], 1)
        for callback in ('api:reset', 'menu:api'):
            await self.callback(callback)
            self.assertIn(key, self.last_text())
        await self.message('/start')
        await self.message('/api')
        self.assertIn(key, self.last_text())
        self.assertEqual((await self.db.api_user(hash_api_key(key)))['user_id'], 1)
        await self.message('/start', uid=2)
        other_key = await self.db.get_or_create_api_key(2)
        self.assertNotEqual(other_key, key)
        await self.message('/apidocs', uid=2)
        self.assertIn(other_key, self.last_text())
        self.assertNotIn(key, self.last_text())

    async def test_payment_disabled_does_not_create_requests(self):
        for command in ('/topup', '/nap'):
            await self.message(command)
            self.assertIn('10.000', self.last_text())
        await self.callback('topup:20000')
        self.assertIn('Nạp tiền chưa mở', self.last_text())
        await self.message('20000')
        self.assertEqual(await self.db.topups(1), [])

    async def test_purchase_replay_history_and_file_recovery(self):
        await self.message('/start')
        topup = await self.db.create_topup(1, 20000)
        await self.db.process_topup(topup['id'], 999, True)
        output_format = 'Email|Password|RefreshToken|ClientId|EmailRecovery|PasswordRecovery'
        pid = await self.db.add_product('Hotmail <Test>', 'Description', 120, format=output_format)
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
        await self.db.add_inventory(pid, [account])
        for command in ('/buy', '/menu', '/mua'):
            await self.message(command)
            self.assertIn('Chọn sản phẩm muốn mua', self.last_text())
            self.assertIn(
                'Hotmail <Test>', self.session.calls[-1].reply_markup.inline_keyboard[0][0].text
            )
        await self.callback(f'product:{pid}')
        await self.callback(f'quantity:{pid}')
        await self.message('1')
        quote_method = self.session.calls[-1]
        token = quote_method.reply_markup.inline_keyboard[0][0].callback_data
        self.assertTrue(token.startswith('checkout:'))
        self.session.fail_next_document = True
        await self.callback(token)
        orders = await self.db.history(1)
        self.assertEqual(len(orders), 1)
        self.assertIsNone(orders[0]['delivered_at'])
        # Re-downloading must use the purchased format, even after the shop edits it.
        await self.db.set_product(pid, format='Username|Password')
        await self.message('/history')
        await self.callback(f'order:{orders[0]["id"]}')
        docs = [m for m in self.session.calls if isinstance(m, SendDocument)]
        self.assertEqual(docs[-1].document.filename, orders[0]['order_id'] + '.txt')
        self.assertIn(orders[0]['order_id'], docs[-1].caption)
        self.assertIn(output_format, docs[-1].caption)
        self.assertIn('Mua Thành Công!', docs[-1].caption)
        self.assertIn('Hotmail &lt;Test&gt;', docs[-1].caption)
        self.assertIn('120', docs[-1].caption)
        self.assertIn(self.cfg.warranty_text, docs[-1].caption)
        self.assertNotIn('Số dư', docs[-1].caption)
        self.assertNotIn('Đơn lớn', docs[-1].caption)
        self.assertEqual(docs[-1].reply_markup.inline_keyboard[0][0].callback_data, 'menu:home')
        self.assertEqual(
            self.session.document_contents[docs[-1].document.filename].decode('utf-8'),
            'one@example.com|pass,word|refresh-token|client-id|recovery@example.com|recovery-pw\n',
        )
        self.assertIsNotNone((await self.db.history(1))[0]['delivered_at'])
        await self.callback(token)
        self.assertEqual((await self.db.user(1))['balance'], 19880)
        count = sum(isinstance(m, SendDocument) for m in self.session.calls)
        await self.callback(f'order:{orders[0]["id"]}', uid=2)
        self.assertEqual(sum(isinstance(m, SendDocument) for m in self.session.calls), count)
        self.assertIn('Không tìm thấy', self.last_text())

    async def test_manual_topup_and_admin_permissions(self):
        await self.dp.storage.close()
        self.shop = Shop(replace(self.cfg, manual_topups_enabled=True), self.db)
        self.dp = self.shop.dispatcher()
        await self.callback('topup:custom')
        await self.message('abc')
        self.assertIn('Nhập số tiền', self.last_text())
        await self.message('30000')
        topups = await self.db.topups(1)
        self.assertEqual(len(topups), 1)
        topup_id = topups[0]['id']
        await self.message(f'/approve_admin {topup_id}', uid=1)
        self.assertEqual((await self.db.user(1))['balance'], 0)
        self.assertIn('Lệnh không tồn tại.', self.last_text())
        await self.message(f'/approve_admin {topup_id}', uid=999)
        self.assertEqual((await self.db.user(1))['balance'], 30000)
        await self.message(f'/approve_admin {topup_id}', uid=999)
        self.assertEqual((await self.db.user(1))['balance'], 30000)

    @patch(
        'app.telegram.handlers.payments.generate_payment_qr',
        new_callable=AsyncMock,
        return_value=b'png-from-pay2s',
    )
    async def test_pay2s_enables_topup_request_without_manual_mode(self, generate_qr):
        self.shop.cfg = replace(
            self.cfg,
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
        topups = await self.db.topups(1)
        self.assertEqual(len(topups), 1)
        self.assertEqual((await self.db.user(1))['balance'], 0)
        self.assertRegex(topups[0]['reference'], r'^[A-Z0-9]{13}$')
        photo = next(method for method in self.session.calls if isinstance(method, SendPhoto))
        self.assertEqual(photo.chat_id, 1)
        self.assertEqual(photo.photo.data, b'png-from-pay2s')
        self.assertIn('0012345', photo.caption)
        self.assertIn(topups[0]['reference'], photo.caption)
        self.assertIn('10 phút', photo.caption)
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
        'app.telegram.handlers.payments.generate_payment_qr',
        new_callable=AsyncMock,
        side_effect=PaymentQRError('Pay2S lỗi. Thử lại.'),
    )
    async def test_qr_failure_does_not_credit_and_retry_keeps_reference(self, generate_qr):
        self.shop.cfg = replace(
            self.cfg,
            pay2s_webhook_enabled=True,
            pay2s_gateway='ACB',
            bank_name='ACB',
            bank_account='0012345',
            bank_owner='SHOP',
        )
        await self.callback('topup:10000')
        row = (await self.db.topups(1))[0]
        self.assertIn('Thử lại', self.last_text())
        self.assertFalse(any(isinstance(call, SendPhoto) for call in self.session.calls))
        generate_qr.side_effect = None
        generate_qr.return_value = b'png-from-pay2s'
        await self.callback('topup:10000')
        retried = (await self.db.topups(1))[0]
        self.assertEqual(
            (row['reference'], row['expires_at']), (retried['reference'], retried['expires_at'])
        )
        self.assertEqual((await self.db.user(1))['balance'], 0)

    async def test_group_messages_ignored(self):
        await self.message('/start', uid=10, chat_type='group')
        self.assertEqual(self.session.calls, [])
        self.assertIsNone(await self.db.user(10))

    async def test_cancel_clears_quantity_and_bare_numbers_do_not_topup(self):
        await self.message('/start')
        pid = await self.db.add_product('Mail', '', 120)
        await self.db.add_inventory(pid, [InventoryAccount(email='one@example.com', password='pw')])
        await self.callback(f'quantity:{pid}')
        context = self.dp.fsm.get_context(bot=self.bot, chat_id=1, user_id=1)
        self.assertEqual(await context.get_state(), ShopStates.quantity.state)
        await self.message('/cancel')
        self.assertIsNone(await context.get_state())
        await self.message('20000')
        self.assertEqual(await self.db.topups(1), [])
        self.assertEqual(await self.db.history(1), [])

    async def test_bot_limit_is_20000_and_rejects_oversized_pending_quotes(self):
        await self.message('/start')
        topup = await self.db.create_topup(1, 20000)
        await self.db.process_topup(topup['id'], 999, True)
        pid = await self.db.add_product('Bulk', '', 1, format='Email')
        await self.db.add_inventory(
            pid, [InventoryAccount(email=f'm{i}@example.com') for i in range(20001)]
        )
        await self.callback(f'quantity:{pid}')
        self.assertIn('1–20000', self.last_text())
        await self.message('20001')
        self.assertIn('tối đa 20.000', self.last_text())
        self.assertEqual(await self.db.history(1), [])
        with self.assertRaisesRegex(ShopError, '20.000'):
            await self.db.create_quote(1, pid, 20001)
        valid = await self.db.create_quote(1, pid, 20000)
        async with self.db.connect() as conn:
            await conn.execute('UPDATE quotes SET quantity=20001 WHERE token=?', (valid['token'],))
            await conn.commit()
        await self.callback('checkout:' + valid['token'])
        self.assertEqual((await self.db.user(1))['balance'], 20000)
        await self.message('20000')
        token = self.session.messages[-1].reply_markup.inline_keyboard[0][0].callback_data
        await self.callback(token)
        orders = await self.db.history(1)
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
        topup = await self.db.create_topup(1, 10000)
        await self.db.process_topup(topup['id'], 999, True)
        pid = await self.db.add_product('Mail', '', 100, format='Email')
        await self.db.add_inventory(
            pid, [InventoryAccount(email=f'{i}@example.com') for i in range(3)]
        )
        first = await self.db.create_quote(1, pid, 1)
        second = await self.db.create_quote(1, pid, 1)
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
            app = create_app(self.cfg, self.db)
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app), base_url='http://test'
            ) as client:
                key = await self.db.get_or_create_api_key(1)
                response = await client.get(
                    '/api/buy', params={'api_key': key, 'product_id': pid, 'quantity': 1}
                )
                self.assertEqual(response.status_code, 409)
                self.assertEqual(response.json()['error']['code'], 'order_in_progress')
                await self.db.ensure_user(2, None, 'Other')
                key2 = await self.db.get_or_create_api_key(2)
                response = await client.get(
                    '/api/buy', params={'api_key': key2, 'product_id': pid, 'quantity': 1}
                )
                self.assertEqual(response.status_code, 503)
            self.assertEqual(len(await self.db.history(1)), 1)
        finally:
            self.session.release_document.set()
            await asyncio.wait_for(task, timeout=5)
        await self.callback('checkout:' + second['token'])
        self.assertEqual(len(await self.db.history(1)), 2)
        self.assertEqual(sum(isinstance(call, SendDocument) for call in self.session.calls), 2)

    async def test_bot_can_buy_all_stock_above_100_and_accept_four_digit_quantity(self):
        await self.message('/start')
        topup = await self.db.create_topup(1, 20000)
        await self.db.process_topup(topup['id'], 999, True)
        pid = await self.db.add_product('Bulk mail', '', 1)
        await self.db.add_inventory(
            pid, [InventoryAccount(username=f'bulk{i}', password='pw') for i in range(1001)]
        )
        await self.callback(f'quantity:{pid}')
        self.assertIn('1–1001', self.last_text())
        await self.message('0')
        self.assertEqual(await self.db.history(1), [])
        await self.message('1002')
        self.assertIn('1001', self.last_text())
        self.assertEqual((await self.db.user(1))['balance'], 20000)
        await self.message('1001')
        confirmation = self.session.calls[-1]
        token = confirmation.reply_markup.inline_keyboard[0][0].callback_data
        self.assertTrue(token.startswith('checkout:'))
        await self.callback(token)
        orders = await self.db.history(1)
        self.assertEqual(len(orders), 1)
        self.assertEqual(orders[0]['quantity'], 1001)
        self.assertEqual((await self.db.product(pid))['stock'], 0)
        self.assertEqual((await self.db.user(1))['balance'], 18999)
        document = next(
            method for method in reversed(self.session.calls) if isinstance(method, SendDocument)
        )
        self.assertTrue(document.document.filename.endswith('.txt'))
        rows = (
            self.session.document_contents[document.document.filename].decode('utf-8').splitlines()
        )
        self.assertEqual(len(rows), 1001)


if __name__ == '__main__':
    unittest.main()
