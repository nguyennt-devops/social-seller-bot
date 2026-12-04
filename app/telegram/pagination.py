"""Send Telegram pages and order documents."""

from aiogram.types import CallbackQuery, Message


async def send_page(event: Message | CallbackQuery, text: str, **options) -> Message:
    source = event.message if isinstance(event, CallbackQuery) else event
    return await source.answer(text, **options)


async def send_photo_page(event: Message | CallbackQuery, photo, **options) -> Message:
    source = event.message if isinstance(event, CallbackQuery) else event
    return await source.answer_photo(photo, **options)


async def send_order_document(event: Message | CallbackQuery, document, **options) -> Message:
    source = event.message if isinstance(event, CallbackQuery) else event
    return await source.answer_document(document, **options)
