"""Deliver durable stock announcements without exposing inventory account data."""

import asyncio
import logging
import time
from contextlib import suppress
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

from app.core.i18n import translate, using_language
from app.storage.database import Database
from app.storage.restocks_repo import (
    RestockDelivery,
    claim_deliveries,
    claim_delivery,
    finish_deliveries,
    finish_delivery,
)
from app.telegram.announcement_sender import MAX_TRANSIENT_ATTEMPTS, AnnouncementNotifier

logger = logging.getLogger(__name__)
BATCH_SIZE = 20
BATCH_CONCURRENCY = 10
TELEGRAM_RATE_PER_SECOND = 20.0


class TelegramRateLimiter:
    """Pace outbound Telegram sends and coordinate global Retry-After cooldowns."""

    def __init__(self, rate_per_second: float, stopping: asyncio.Event):
        self.interval = 1.0 / rate_per_second
        self.stopping = stopping
        self._lock = asyncio.Lock()
        self._next_slot = 0.0
        self._cooldown_until = 0.0

    def backoff(self, seconds: float) -> None:
        self._cooldown_until = max(self._cooldown_until, time.monotonic() + max(0.05, seconds))

    async def acquire(self) -> bool:
        while not self.stopping.is_set():
            async with self._lock:
                now = time.monotonic()
                target = max(self._next_slot, self._cooldown_until)
                if now >= target:
                    self._next_slot = now + self.interval
                    return True
                wait_for = target - now
            with suppress(TimeoutError):
                await asyncio.wait_for(self.stopping.wait(), timeout=wait_for)
        return False


def restock_message(delivery: RestockDelivery) -> tuple[str, InlineKeyboardMarkup]:
    with using_language(delivery.language):
        text = translate(
            '📦 <b>{p0}</b>\n➕ Thêm: <b>{p1}</b>\n📦 Tồn kho: <b>{p2}</b>\n💵 Giá: <b>{p3}đ</b>',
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
        self.limiter = TelegramRateLimiter(TELEGRAM_RATE_PER_SECOND, self.stopping)

    async def _send_one(
        self, bot: Bot, delivery: RestockDelivery, limiter: TelegramRateLimiter | None = None
    ) -> tuple[tuple[RestockDelivery, bool, float | None], float]:
        if delivery.user_id in self.admin_ids:
            return (delivery, True, None), 0
        if limiter is not None and not await limiter.acquire():
            return (delivery, False, 0.0), 0
        text, markup = restock_message(delivery)
        try:
            await bot.send_message(delivery.user_id, text, parse_mode='HTML', reply_markup=markup)
        except TelegramRetryAfter as error:
            delay = max(0.05, float(error.retry_after))
            if limiter is not None:
                limiter.backoff(delay)
            return (delivery, False, time.time() + error.retry_after), delay
        except (TelegramForbiddenError, TelegramBadRequest):
            return (delivery, True, None), 0.05
        except (TelegramNetworkError, TelegramServerError):
            if delivery.attempts >= MAX_TRANSIENT_ATTEMPTS:
                return (delivery, True, None), 0.05
            return (
                delivery,
                False,
                time.time() + min(300, 5 * 2 ** min(delivery.attempts, 6)),
            ), 0.05
        except TelegramAPIError:
            logger.warning(
                'Restock notification failed; notification=%s; user=%s',
                delivery.notification_id,
                delivery.user_id,
            )
            return (
                delivery,
                delivery.attempts >= 3,
                time.time() + 30 if delivery.attempts < 3 else None,
            ), 0.05
        return (delivery, False, None), 0.05

    async def deliver_next(self, bot: Bot) -> float | None:
        delivery = await claim_delivery(self.database)
        if delivery is None:
            return None
        (item, skipped, retry_at), delay = await self._send_one(bot, delivery)
        await finish_delivery(self.database, item, skipped=skipped, retry_at=retry_at)
        return delay

    async def deliver_batch(
        self, bot: Bot, *, batch_size: int = BATCH_SIZE, concurrency: int = BATCH_CONCURRENCY
    ) -> int:
        deliveries = await claim_deliveries(self.database, limit=batch_size)
        if not deliveries:
            return 0
        semaphore = asyncio.Semaphore(concurrency)

        async def run_one(delivery: RestockDelivery) -> tuple[RestockDelivery, bool, float | None]:
            async with semaphore:
                outcome, _ = await self._send_one(bot, delivery, limiter=self.limiter)
                return outcome

        outcomes = await asyncio.gather(*(run_one(item) for item in deliveries))
        await finish_deliveries(self.database, list(outcomes))
        return len(deliveries)

    async def run(self, bot: Bot) -> None:
        while not self.stopping.is_set():
            try:
                restock_count = await self.deliver_batch(bot)
                if self.stopping.is_set():
                    break
                announcement_count = await self.announcements.deliver_batch(
                    bot, self.limiter, batch_size=BATCH_SIZE, concurrency=BATCH_CONCURRENCY
                )
                delay = 0.0 if (restock_count or announcement_count) else 1.0
            except Exception:
                logger.warning('Restock delivery worker failed; will retry')
                delay = 5.0
            await self.wait_for_next_delivery(delay)

    async def wait_for_next_delivery(self, delay: float) -> None:
        if delay <= 0:
            return
        with suppress(TimeoutError):
            await asyncio.wait_for(self.stopping.wait(), timeout=delay)

    async def start(self, bot: Bot) -> None:
        if self.task is None or self.task.done():
            self.stopping.clear()
            self.task = asyncio.create_task(self.run(bot), name='telegram-restock-notifications')

    async def stop(self) -> None:
        if self.task is not None:
            self.stopping.set()
            await asyncio.gather(self.task, return_exceptions=True)
            self.task = None
