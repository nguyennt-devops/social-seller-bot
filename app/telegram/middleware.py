from __future__ import annotations

import logging
from html import escape

from aiogram import BaseMiddleware
from aiogram.exceptions import TelegramAPIError
from aiogram.types import CallbackQuery, Message

from app.errors import ShopError
from app.i18n import current_language, translate, translate_error
from app.storage.restocks import subscribe_customer
from app.telegram.callbacks import answer_callback
from app.telegram.commands import sync_chat_commands
from app.telegram.context import BotContext
from app.telegram.pages import PageSession, current_pages, send_page
from app.telegram.ui import back_menu, support_footer

logger = logging.getLogger(__name__)


class PrivateShopMiddleware(BaseMiddleware):
    def __init__(self, context: BotContext):
        self.context = context
        self.database = context.database
        self.admin_ids = context.configuration.admin_ids
        self.synced_chats: dict[int, tuple[bool, str]] = {}

    async def sync_commands(self, bot, chat_id: int, is_admin: bool):
        language = current_language.get()
        menu = (is_admin, language)
        if self.synced_chats.get(chat_id) == menu:
            return
        try:
            await sync_chat_commands(bot, chat_id, is_admin, language)
        except TelegramAPIError:
            logger.warning('Could not sync command menu; user=%s', chat_id)
        else:
            self.synced_chats[chat_id] = menu

    async def __call__(self, handler, event, data):
        if not isinstance(event, (Message, CallbackQuery)):
            return
        message = event.message if isinstance(event, CallbackQuery) else event
        if not isinstance(message, Message) or message.chat.type != 'private':
            if isinstance(event, CallbackQuery):
                await answer_callback(
                    event, translate('Vui lòng mở chat riêng với bot.'), show_alert=True
                )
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
            await self.database.ensure_user(user.id, user.username, user.full_name)
            await subscribe_customer(self.database, user.id)
            account = await self.database.user(user.id)
            token = current_language.set(account['language'])
            pages_token = current_pages.set(PageSession(data['bot'], self.database, event))
            is_admin = user.id in self.admin_ids
            await self.sync_commands(data['bot'], message.chat.id, is_admin)
            result = await handler(event, data)
            await self.sync_commands(data['bot'], message.chat.id, is_admin)
            return result
        except ShopError as error:
            await send_page(
                event,
                escape(translate_error(str(error))) + support_footer(self.context.configuration),
                reply_markup=back_menu(),
            )
        except TelegramAPIError:
            # Do not log message contents or inventory credentials.
            logger.warning('Telegram request failed; user=%s', user.id)
        except Exception as error:
            logger.error('Handler failed: %s; user=%s', type(error).__name__, user.id)
            await send_page(
                event,
                translate(
                    'Có lỗi khi xử lý. Nếu vừa mua hàng, kiểm tra /history trước khi thử lại.'
                )
                + support_footer(self.context.configuration),
                reply_markup=back_menu(),
            )
        finally:
            if pages_token is not None:
                current_pages.reset(pages_token)
            if token is not None:
                current_language.reset(token)
