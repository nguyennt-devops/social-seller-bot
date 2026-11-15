"""Acknowledge callbacks without executing actions for expired button presses."""

import logging

from aiogram.exceptions import TelegramBadRequest
from aiogram.types import CallbackQuery

logger = logging.getLogger(__name__)


async def answer_callback(
    call: CallbackQuery, text: str | None = None, *, show_alert: bool = False
) -> bool:
    try:
        await call.answer(text, show_alert=show_alert)
    except TelegramBadRequest as error:
        message = error.message.lower()
        if not any(
            reason in message
            for reason in (
                'query is too old',
                'response timeout expired',
                'query id is invalid',
                'query_id_invalid',
            )
        ):
            raise
        # Do not retry or run a purchase for an update Telegram can no longer acknowledge.
        logger.info('Skipped expired Telegram callback')
        return False
    return True
