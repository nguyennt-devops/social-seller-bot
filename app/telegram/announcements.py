"""Send text and photo broadcasts, checkpointing each Telegram message."""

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

from app.storage.announcements import claim_announcement, update_announcement_delivery
from app.storage.database import Database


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

    async def deliver_next(self, bot: Bot) -> float | None:
        delivery = await claim_announcement(self.database)
        if delivery is None:
            return None
        if delivery['user_id'] in self.admin_ids:
            await update_announcement_delivery(self.database, delivery, status='skipped')
            return 0
        parts = announcement_parts(delivery['text'], bool(delivery['has_image']))
        part_index = delivery['next_part']
        if part_index >= len(parts):
            await update_announcement_delivery(self.database, delivery, status='sent')
            return 0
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
            await update_announcement_delivery(
                self.database, delivery, retry_at=time.time() + error.retry_after
            )
            return max(0.05, float(error.retry_after))
        except (TelegramForbiddenError, TelegramBadRequest):
            await update_announcement_delivery(self.database, delivery, status='skipped')
        except (TelegramNetworkError, TelegramServerError):
            await update_announcement_delivery(
                self.database,
                delivery,
                retry_at=time.time() + min(300, 5 * 2 ** min(delivery['attempts'], 6)),
            )
        except TelegramAPIError:
            await update_announcement_delivery(
                self.database,
                delivery,
                status='skipped' if delivery['attempts'] >= 3 else 'pending',
                retry_at=time.time() + 30,
            )
        else:
            await update_announcement_delivery(
                self.database,
                delivery,
                status='sent' if part_index + 1 == len(parts) else 'pending',
                next_part=part_index + 1,
                image_file_id=image_file_id,
            )
        return 0.05
