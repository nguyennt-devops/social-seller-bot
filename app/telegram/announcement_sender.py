"""Send text and photo broadcasts, checkpointing each Telegram message."""

import asyncio
import json
import time

from aiogram import Bot
from aiogram.exceptions import (
    TelegramAPIError,
    TelegramBadRequest,
    TelegramForbiddenError,
    TelegramNetworkError,
    TelegramRetryAfter,
    TelegramServerError,
)
from aiogram.types import BufferedInputFile, LinkPreviewOptions, MessageEntity

from app.storage.announcements_repo import (
    claim_announcement,
    claim_announcements,
    update_announcement_deliveries,
    update_announcement_delivery,
)
from app.storage.database import Database

MAX_TRANSIENT_ATTEMPTS = 8


def take_text_part(text: str, limit: int) -> tuple[str, str]:
    units = 0
    end = len(text)
    for index, character in enumerate(text):
        units += 2 if ord(character) > 0xFFFF else 1
        if units > limit:
            end = index
            break
    if end < len(text):
        boundary = max(text.rfind('\n', 0, end), text.rfind(' ', 0, end))
        if boundary >= end // 2:
            end = boundary
    return text[:end].rstrip(), text[end:].lstrip()


def announcement_parts(text: str, has_image: bool) -> list[tuple[str, str]]:
    parts = []
    if has_image:
        caption, text = take_text_part(text, 1024)
        parts.append(('photo', caption))
    while text:
        message, text = take_text_part(text, 4096)
        parts.append(('text', message))
    return parts


class AnnouncementNotifier:
    def __init__(self, database: Database, admin_ids: frozenset[int]):
        self.database = database
        self.admin_ids = admin_ids

    async def _send_one(self, bot: Bot, delivery: dict, limiter=None) -> tuple[dict, float]:
        if delivery['user_id'] in self.admin_ids:
            return {'delivery': delivery, 'status': 'skipped'}, 0
        parts = announcement_parts(delivery['text'], bool(delivery['has_image']))
        part_index = delivery['next_part']
        if part_index >= len(parts):
            return {'delivery': delivery, 'status': 'sent'}, 0
        kind, text = parts[part_index]
        entities = []
        if ranges := json.loads(delivery['bold_ranges']):
            character_offset = 0
            for _, part in parts[: part_index + 1]:
                character_offset = delivery['text'].index(part, character_offset) + len(part)
            start = len(delivery['text'][: character_offset - len(text)].encode('utf-16-le')) // 2
            end = start + len(text.encode('utf-16-le')) // 2
            for left, right in ranges:
                first, last = max(left, start), min(right, end)
                if first < last:
                    entities.append(
                        MessageEntity(type='bold', offset=first - start, length=last - first)
                    )
        if limiter is not None and not await limiter.acquire():
            return {'delivery': delivery, 'status': 'pending', 'retry_at': 0}, 0
        image_file_id = None
        try:
            if kind == 'photo':
                message = await bot.send_photo(
                    delivery['user_id'],
                    photo=delivery['image_file_id']
                    or BufferedInputFile(delivery['image'], filename='announcement.jpg'),
                    caption=text or None,
                    caption_entities=entities or None,
                    parse_mode=None,
                )
                if message.photo:
                    image_file_id = message.photo[-1].file_id
            else:
                await bot.send_message(
                    delivery['user_id'],
                    text,
                    entities=entities or None,
                    parse_mode=None,
                    link_preview_options=LinkPreviewOptions(is_disabled=True),
                )
        except TelegramRetryAfter as error:
            delay = max(0.05, float(error.retry_after))
            if limiter is not None:
                limiter.backoff(delay)
            return {'delivery': delivery, 'retry_at': time.time() + error.retry_after}, delay
        except (TelegramForbiddenError, TelegramBadRequest):
            return {'delivery': delivery, 'status': 'skipped'}, 0.05
        except (TelegramNetworkError, TelegramServerError):
            if delivery['attempts'] >= MAX_TRANSIENT_ATTEMPTS:
                return {'delivery': delivery, 'status': 'skipped'}, 0.05
            return {
                'delivery': delivery,
                'retry_at': time.time() + min(300, 5 * 2 ** min(delivery['attempts'], 6)),
            }, 0.05
        except TelegramAPIError:
            return {
                'delivery': delivery,
                'status': 'skipped' if delivery['attempts'] >= 3 else 'pending',
                'retry_at': time.time() + 30,
            }, 0.05
        return {
            'delivery': delivery,
            'status': 'sent' if part_index + 1 == len(parts) else 'pending',
            'next_part': part_index + 1,
            'image_file_id': image_file_id,
        }, 0.05

    async def deliver_next(self, bot: Bot) -> float | None:
        delivery = await claim_announcement(self.database)
        if delivery is None:
            return None
        outcome, delay = await self._send_one(bot, delivery)
        await update_announcement_delivery(
            self.database,
            outcome['delivery'],
            status=outcome.get('status', 'pending'),
            next_part=outcome.get('next_part'),
            retry_at=outcome.get('retry_at', 0),
            image_file_id=outcome.get('image_file_id'),
        )
        return delay

    async def deliver_batch(
        self, bot: Bot, limiter, *, batch_size: int = 20, concurrency: int = 10
    ) -> int:
        deliveries = await claim_announcements(self.database, limit=batch_size)
        if not deliveries:
            return 0
        semaphore = asyncio.Semaphore(concurrency)

        async def run_one(delivery: dict) -> dict:
            async with semaphore:
                outcome, _ = await self._send_one(bot, delivery, limiter=limiter)
                return outcome

        outcomes = await asyncio.gather(*(run_one(item) for item in deliveries))
        await update_announcement_deliveries(self.database, list(outcomes))
        return len(deliveries)
