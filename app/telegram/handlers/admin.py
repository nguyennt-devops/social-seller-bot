"""The sole Telegram admin command grants access to the web manager."""

import time
from html import escape

from aiogram.exceptions import TelegramAPIError
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from app.errors import ShopError
from app.i18n import translate
from app.telegram.context import BotContext, HandlerGroup
from app.telegram.expiry import MessageExpiry
from app.telegram.pages import send_page
from app.telegram.ui import bot_of, user_of


class AdminHandlers(HandlerGroup):
    def __init__(self, context: BotContext):
        super().__init__(context)
        self.expiry = MessageExpiry(self.database, self.configuration.admin_ids)

    def require_admin(self, event):
        if user_of(event).id not in self.configuration.admin_ids:
            raise ShopError(translate('Chức năng chỉ dành cho quản trị viên.'))

    async def admin_key(self, message: Message, state: FSMContext):
        self.require_admin(message)
        if message.chat.type != 'private':
            return
        await state.clear()
        key = await self.database.get_or_create_api_key(user_of(message).id)
        sent = await send_page(
            message,
            translate(
                '<b>Bot Manager</b>\n\nWeb: {p0}\n\nAPI key admin:\n<code>{p1}</code>\n\n'
                'Tin nhắn này tự xóa sau 60 giây. Sao chép key trước khi tin nhắn biến mất.',
                p0=escape(self.configuration.api_base_url + '/admin'),
                p1=escape(key),
            ),
            protect_content=True,
        )
        try:
            await self.database.schedule_message_deletion(
                sent.chat.id, sent.message_id, int(time.time()) + 60
            )
        except Exception:
            # Do not leave credentials visible if saving the deletion deadline fails.
            try:
                await bot_of(message).delete_message(sent.chat.id, sent.message_id)
            except TelegramAPIError:
                pass
            raise

    async def redirect(self, event: Message | CallbackQuery, state: FSMContext):
        self.require_admin(event)
        await state.clear()
        await send_page(
            event, translate('Quản trị bot trên web. Gửi /admin để lấy API key đăng nhập.')
        )
