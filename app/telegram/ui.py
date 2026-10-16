from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime
from html import escape

from aiogram import Bot
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message, User

from app.config import Config
from app.constants import LOCAL_TZ
from app.errors import ShopError
from app.i18n import tr
from app.telegram.pages import send_page


def money(value: int) -> str:
    return f'{value:,}'.replace(',', '.')


def support_link(cfg: Config) -> str:
    if not cfg.support_url:
        return escape(tr(cfg.support))
    url = escape(cfg.support_url, quote=True)
    return f'<a href="{url}">{url}</a>'


def support_footer(cfg: Config) -> str:
    if not cfg.support_url:
        return ''
    return '\n\n' + tr('Liên hệ admin: {p0}', p0=support_link(cfg))


def date(value: int) -> str:
    return datetime.fromtimestamp(value, LOCAL_TZ).strftime('%d/%m %H:%M')


def keyboard(rows: Sequence[Sequence[tuple[str, str]]]) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text=label, callback_data=data) for label, data in row]
            for row in rows
        ]
    )


def back_menu() -> InlineKeyboardMarkup:
    return keyboard([[(tr('← Menu Chính'), 'menu:home')]])


def message_of(event: Message | CallbackQuery) -> Message:
    message = event.message if isinstance(event, CallbackQuery) else event
    if not isinstance(message, Message):
        raise ShopError(
            tr('Tin nhắn không còn truy cập được. Vui lòng dùng /start để mở menu mới.')
        )
    return message


def user_of(event: Message | CallbackQuery) -> User:
    user = event.from_user
    if user is None:
        raise ShopError(
            tr('Không xác định được tài khoản Telegram. Vui lòng mở chat riêng với bot.')
        )
    return user


def text_of(message: Message) -> str:
    if message.text is None:
        raise ShopError(tr('Vui lòng gửi nội dung bằng văn bản.'))
    return message.text


def callback_data(call: CallbackQuery) -> str:
    if call.data is None:
        raise ShopError(tr('Nút không còn hợp lệ. Vui lòng dùng /start để mở menu mới.'))
    return call.data


def bot_of(event: Message | CallbackQuery) -> Bot:
    bot = event.bot
    if bot is None:
        raise RuntimeError('Telegram event is not bound to a bot session')
    return bot


async def present(
    event: Message | CallbackQuery, text: str, markup: InlineKeyboardMarkup | None = None
) -> None:
    await send_page(event, text, reply_markup=markup)


def main_menu() -> InlineKeyboardMarkup:
    return keyboard(
        [
            [(tr('🛍 Sản Phẩm'), 'menu:products'), (tr('💎 Số Dư'), 'menu:balance')],
            [(tr('⚡ Nạp Tiền'), 'menu:topup'), (tr('🧾 Lịch Sử Mua'), 'menu:history')],
            [(tr('📚 Hướng Dẫn'), 'menu:guide'), (tr('🛟 Bảo Hành'), 'menu:warranty')],
            [(tr('🔌 API Mua Hàng'), 'menu:api')],
            [(tr('🌐 Ngôn Ngữ'), 'menu:language')],
        ]
    )
