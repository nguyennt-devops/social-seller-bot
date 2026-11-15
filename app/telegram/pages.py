"""Remove navigation messages and processed input, retaining delivered orders."""

from __future__ import annotations

import logging
from contextvars import ContextVar

from aiogram import Bot
from aiogram.exceptions import TelegramAPIError, TelegramBadRequest
from aiogram.types import CallbackQuery, Message

from app.storage.database import Database

logger = logging.getLogger(__name__)
current_pages: ContextVar[PageSession | None] = ContextVar('telegram_pages', default=None)


class PageSession:
    def __init__(self, bot: Bot, database: Database, event: Message | CallbackQuery):
        self.bot = bot
        self.database = database
        self.event = event
        self.user_id = event.from_user.id
        self.prepared = False

    async def prepare(self):
        if self.prepared:
            return
        self.prepared = True
        if isinstance(self.event, Message):
            # Handlers have read/validated the input before rendering their response.
            # Use the same persistent queue so failed deletes are retried next time.
            await self.database.remember_ui_page(self.user_id, self.event.message_id)
        else:
            source = self.event.message
            # Also retire menus sent before page tracking was introduced.
            # Order documents retain their Back button and must never be deleted.
            if isinstance(source, Message) and source.reply_markup and source.document is None:
                await self.database.remember_ui_page(self.user_id, source.message_id)
        removed = []
        for message_id in await self.database.ui_pages(self.user_id):
            try:
                await self.bot.delete_message(self.user_id, message_id)
            except TelegramBadRequest as error:
                if 'message to delete not found' not in error.message.lower():
                    try:
                        # Telegram may no longer allow deleting an older message.
                        await self.bot.edit_message_reply_markup(
                            chat_id=self.user_id, message_id=message_id, reply_markup=None
                        )
                    except TelegramBadRequest as edit_exc:
                        if not any(
                            reason in edit_exc.message.lower()
                            for reason in ('message is not modified', 'message to edit not found')
                        ):
                            logger.warning('Could not retire old menu; user=%s', self.user_id)
                            continue
                    except TelegramAPIError:
                        logger.warning('Could not retire old menu; user=%s', self.user_id)
                        continue
            except TelegramAPIError:
                logger.warning('Could not delete old menu; user=%s', self.user_id)
                continue
            removed.append(message_id)
        if removed:
            await self.database.forget_ui_pages(self.user_id, removed)

    async def remember(self, message: Message):
        await self.database.remember_ui_page(self.user_id, message.message_id)


async def send_page(event: Message | CallbackQuery, text: str, **options) -> Message:
    pages = current_pages.get()
    if pages:
        await pages.prepare()
    source = event.message if isinstance(event, CallbackQuery) else event
    message = await source.answer(text, **options)
    if pages:
        await pages.remember(message)
    return message


async def send_photo_page(event: Message | CallbackQuery, photo, **options) -> Message:
    pages = current_pages.get()
    if pages:
        await pages.prepare()
    source = event.message if isinstance(event, CallbackQuery) else event
    message = await source.answer_photo(photo, **options)
    if pages:
        await pages.remember(message)
    return message


async def send_order_document(event: Message | CallbackQuery, document, **options) -> Message:
    pages = current_pages.get()
    if pages:
        await pages.prepare()
    source = event.message if isinstance(event, CallbackQuery) else event
    # Receipts and purchased account files are permanent, including re-downloads.
    return await source.answer_document(document, **options)
