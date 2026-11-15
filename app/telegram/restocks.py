"""Deliver durable stock announcements without exposing inventory account data."""

import asyncio
import logging
import time
from html import escape

from aiogram import Bot
from aiogram.exceptions import (
    TelegramAPIError,
    TelegramBadRequest,
    TelegramForbiddenError,
    TelegramNetworkError,
    TelegramRetryAfter,
    TelegramServerError,
)
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from app.i18n import translate, using_language
from app.storage.database import Database
from app.storage.restocks import RestockDelivery, claim_delivery, finish_delivery
from app.telegram.announcements import AnnouncementNotifier

logger = logging.getLogger(__name__)


def restock_message(delivery: RestockDelivery) -> tuple[str, InlineKeyboardMarkup]:
    with using_language(delivery.language):
        text = translate(
            '📦 <b>{p0}</b>\n➕ Thêm: <b>{p1}</b>\n'
            '📦 Tồn kho hiện tại: <b>{p2}</b>\n💵 Giá: <b>{p3}đ</b>',
            p0=escape(delivery.product_name),
            p1=f'{delivery.added_quantity:,}',
            p2=f'{delivery.stock_quantity:,}',
            p3=f'{delivery.unit_price:,}',
        )
        markup = InlineKeyboardMarkup(
            inline_keyboard=[
                [
                    InlineKeyboardButton(
                        text=translate('🛒 Mua ngay'),
                        callback_data=f'quantity:{delivery.product_id}',
                    )
                ]
            ]
        )
        return text, markup


class RestockNotifier:
    def __init__(self, database: Database, admin_ids: frozenset[int]):
        self.database = database
        self.admin_ids = admin_ids
        self.task: asyncio.Task | None = None
        self.announcements = AnnouncementNotifier(database, admin_ids)
        self.stopping = asyncio.Event()

    async def deliver_next(self, bot: Bot) -> float | None:
        delivery = await claim_delivery(self.database)
        if delivery is None:
            return None
        if delivery.user_id in self.admin_ids:
            await finish_delivery(self.database, delivery, skipped=True)
            return 0
        text, markup = restock_message(delivery)
        try:
            await bot.send_message(delivery.user_id, text, parse_mode='HTML', reply_markup=markup)
        except TelegramRetryAfter as error:
            await finish_delivery(self.database, delivery, retry_at=time.time() + error.retry_after)
            return max(0.05, float(error.retry_after))
        except (TelegramForbiddenError, TelegramBadRequest):
            await finish_delivery(self.database, delivery, skipped=True)
        except (TelegramNetworkError, TelegramServerError):
            await finish_delivery(
                self.database,
                delivery,
                retry_at=time.time() + min(300, 5 * 2 ** min(delivery.attempts, 6)),
            )
        except TelegramAPIError:
            await finish_delivery(
                self.database,
                delivery,
                skipped=delivery.attempts >= 3,
                retry_at=time.time() + 30 if delivery.attempts < 3 else None,
            )
            logger.warning(
                'Restock notification failed; notification=%s; user=%s',
                delivery.notification_id,
                delivery.user_id,
            )
        else:
            await finish_delivery(self.database, delivery)
        return 0.05

    async def run(self, bot: Bot) -> None:
        while not self.stopping.is_set():
            try:
                delay = await self.deliver_next(bot)
                if delay is not None:
                    await self.wait_for_next_delivery(delay)
                if self.stopping.is_set():
                    break
                announcement_delay = await self.announcements.deliver_next(bot)
                delay = (
                    announcement_delay
                    if announcement_delay is not None
                    else (1.0 if delay is None else 0)
                )
            except Exception:
                logger.warning('Restock delivery worker failed; will retry')
                delay = 5
            await self.wait_for_next_delivery(delay)

    async def wait_for_next_delivery(self, delay: float) -> None:
        if delay <= 0:
            return
        try:
            await asyncio.wait_for(self.stopping.wait(), timeout=delay)
        except TimeoutError:
            pass

    async def start(self, bot: Bot) -> None:
        if self.task is None or self.task.done():
            self.stopping.clear()
            self.task = asyncio.create_task(self.run(bot), name='telegram-restock-notifications')

    async def stop(self) -> None:
        if self.task is not None:
            self.stopping.set()
            await asyncio.gather(self.task, return_exceptions=True)
            self.task = None
