"""Persistent deletion of temporary Telegram messages; never stores message contents."""

import asyncio
import logging
import time

from aiogram import Bot
from aiogram.exceptions import TelegramAPIError, TelegramBadRequest

from app.storage.database import Database

logger = logging.getLogger(__name__)


class MessageExpiry:
    def __init__(self, database: Database, admin_ids: frozenset[int]):
        self.database = database
        self.admin_ids = admin_ids
        self.task: asyncio.Task | None = None

    async def delete_due(self, bot: Bot, now: int | None = None):
        now = int(time.time()) if now is None else now
        for row in await self.database.expiring_messages(now):
            # Older versions also scheduled ordinary users' payment messages.
            if row['chat_id'] not in self.admin_ids:
                await self.database.forget_message_deletion(row['chat_id'], row['message_id'])
                continue
            try:
                await bot.delete_message(row['chat_id'], row['message_id'])
            except TelegramAPIError as error:
                if not (
                    isinstance(error, TelegramBadRequest)
                    and 'message to delete not found' in error.message.lower()
                ):
                    # Keep retrying without logging API key contents or request payloads.
                    await self.database.schedule_message_deletion(
                        row['chat_id'],
                        row['message_id'],
                        now + max(5, getattr(error, 'retry_after', 5)),
                    )
                    logger.warning('Temporary Telegram message deletion failed; retry scheduled')
                    continue
            await self.database.forget_message_deletion(row['chat_id'], row['message_id'])

    async def run(self, bot: Bot):
        while True:
            try:
                await self.delete_due(bot)
            except Exception:
                logger.warning('Temporary Telegram message cleanup failed; will retry')
            await asyncio.sleep(1)

    async def start(self, bot: Bot):
        if self.task is None or self.task.done():
            self.task = asyncio.create_task(self.run(bot), name='telegram-message-expiry')

    async def stop(self):
        if self.task is not None:
            self.task.cancel()
            await asyncio.gather(self.task, return_exceptions=True)
            self.task = None
