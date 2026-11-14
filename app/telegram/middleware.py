from __future__ import annotations

import logging
from html import escape

from aiogram import BaseMiddleware
from aiogram.exceptions import TelegramAPIError
from aiogram.types import CallbackQuery, Message

from app.errors import ShopError
from app.i18n import current_language, tr, translate_error
from app.telegram.callbacks import answer_callback
from app.telegram.commands import sync_chat_commands
from app.telegram.context import BotContext
from app.telegram.pages import PageSession, current_pages, send_page
from app.telegram.ui import back_menu, support_footer

log = logging.getLogger(__name__)


class PrivateShopMiddleware(BaseMiddleware):
    def __init__(self, context: BotContext):
        self.context = context
        self.db = context.db
        self.admin_ids = context.cfg.admin_ids
        self.synced_chats: dict[int, tuple[bool, str]] = {}

    async def sync_commands(self, bot, chat_id: int, is_admin: bool):
        language = current_language.get()
        menu = (is_admin, language)
        if self.synced_chats.get(chat_id) == menu:
            return
        try:
            await sync_chat_commands(bot, chat_id, is_admin, language)
        except TelegramAPIError:
            log.warning('Could not sync command menu; user=%s', chat_id)
        else:
            self.synced_chats[chat_id] = menu

    async def __call__(self, handler, event, data):
        if not isinstance(event, (Message, CallbackQuery)):
            return
        message = event.message if isinstance(event, CallbackQuery) else event
        if not isinstance(message, Message) or message.chat.type != 'private':
            if isinstance(event, CallbackQuery):
                await answer_callback(event, tr('Vui lòng mở chat riêng với bot.'), show_alert=True)
            return
        if isinstance(event, CallbackQuery):
            if not await answer_callback(event):
                return
        user = event.from_user
        if not user or user.is_bot:
            return
        token = None
        pages_token = None
        try:
            await self.db.ensure_user(user.id, user.username, user.full_name)
            account = await self.db.user(user.id)
            token = current_language.set(account['language'])
            pages_token = current_pages.set(PageSession(data['bot'], self.db, event))
            is_admin = user.id in self.admin_ids
            await self.sync_commands(data['bot'], message.chat.id, is_admin)
            result = await handler(event, data)
            await self.sync_commands(data['bot'], message.chat.id, is_admin)
            return result
        except ShopError as exc:
            await send_page(
                event,
                escape(translate_error(str(exc))) + support_footer(self.context.cfg),
                reply_markup=back_menu(),
            )
        except TelegramAPIError:
            # Do not log message contents or inventory credentials.
            log.warning('Telegram request failed; user=%s', user.id)
        except Exception as exc:
            log.error('Handler failed: %s; user=%s', type(exc).__name__, user.id)
            await send_page(
                event,
                tr('Có lỗi khi xử lý. Nếu vừa mua hàng, kiểm tra /history trước khi thử lại.')
                + support_footer(self.context.cfg),
                reply_markup=back_menu(),
            )
        finally:
            if pages_token is not None:
                current_pages.reset(pages_token)
            if token is not None:
                current_language.reset(token)
