"""Persistent deletion of temporary Telegram messages; never stores message contents."""

import asyncio
import logging
import time

from aiogram import Bot
from aiogram.exceptions import TelegramAPIError, TelegramBadRequest

from app.storage.database import Database

log = logging.getLogger(__name__)


class MessageExpiry:
    def __init__(self, db: Database):
        self.db = db
        self.task: asyncio.Task | None = None

    async def delete_due(self, bot: Bot, now: int | None = None):
        now = int(time.time()) if now is None else now
        for row in await self.db.expiring_messages(now):
            try:
                await bot.delete_message(row['chat_id'], row['message_id'])
            except TelegramAPIError as exc:
                if not (
                    isinstance(exc, TelegramBadRequest)
                    and 'message to delete not found' in exc.message.lower()
                ):
                    # Keep retrying without logging API key contents or request payloads.
                    await self.db.schedule_message_deletion(
                        row['chat_id'],
                        row['message_id'],
                        now + max(5, getattr(exc, 'retry_after', 5)),
                    )
                    log.warning('Temporary Telegram message deletion failed; retry scheduled')
                    continue
            await self.db.forget_message_deletion(row['chat_id'], row['message_id'])

    async def run(self, bot: Bot):
        while True:
            try:
                await self.delete_due(bot)
            except Exception:
                log.warning('Temporary Telegram message cleanup failed; will retry')
            await asyncio.sleep(1)

    async def start(self, bot: Bot):
        if self.task is None or self.task.done():
            self.task = asyncio.create_task(self.run(bot), name='telegram-message-expiry')

    async def stop(self):
        if self.task is not None:
            self.task.cancel()
            await asyncio.gather(self.task, return_exceptions=True)
            self.task = None
