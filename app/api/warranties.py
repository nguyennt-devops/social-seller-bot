"""Create and deliver admin-initiated replacement orders."""

from aiogram import Bot
from aiogram.exceptions import TelegramAPIError
from aiogram.types import FSInputFile
from fastapi import Request

from app.config import Config
from app.errors import ShopError
from app.i18n import using_language
from app.inventory.delivery import order_file
from app.storage.database import Database
from app.telegram.ui import back_menu
from app.telegram.warranty_message import warranty_caption


def warranty_bot(request: Request, configuration: Config) -> Bot:
    if configuration.demo_mode:
        raise ShopError('Chế độ demo không gửi đơn bảo hành.', 'demo_mode', 409)
    bot = getattr(request.app.state, 'warranty_bot', None)
    if bot is None:
        raise ShopError('Bot Telegram chưa sẵn sàng gửi đơn bảo hành.', 'telegram_unavailable', 503)
    return bot


async def deliver_warranty(database: Database, configuration: Config, bot: Bot, code: str) -> dict:
    async with database.warranty_delivery(code) as delivery:
        if delivery['delivered_at'] is None:
            async with order_file(database, code, delivery['user_id'], configuration) as (
                order,
                path,
            ):
                customer = await database.user(delivery['user_id'])
                with using_language(customer['language'] if customer else 'vi'):
                    caption = warranty_caption(order)
                    markup = back_menu()
                try:
                    await bot.send_document(
                        delivery['user_id'],
                        FSInputFile(path),
                        caption=caption,
                        reply_markup=markup,
                        parse_mode='HTML',
                        protect_content=True,
                    )
                except TelegramAPIError:
                    return {'order_id': code, 'delivered': False}
            await database.mark_delivered(delivery['id'])
    return {'order_id': code, 'delivered': True}
