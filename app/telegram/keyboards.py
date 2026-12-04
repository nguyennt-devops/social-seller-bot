from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime
from html import escape

from aiogram import Bot
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message, User

from app.core.config import Config
from app.core.constants import LOCAL_TZ
from app.core.errors import ShopError
from app.core.i18n import translate
from app.telegram.pagination import send_page


def money(value: int) -> str:
    return f'{value:,}'.replace(',', '.')


def support_link(configuration: Config) -> str:
    if not configuration.support_url:
        return escape(translate(configuration.support))
    url = escape(configuration.support_url, quote=True)
    return f'<a href="{url}">{url}</a>'


def support_footer(configuration: Config) -> str:
    if not configuration.support_url:
        return ''
    return '\n\n' + translate('Liên hệ admin: {p0}', p0=support_link(configuration))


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
    return keyboard([[(translate('← Menu Chính'), 'menu:home')]])


def user_of(event: Message | CallbackQuery) -> User:
    user = event.from_user
    if user is None:
        raise ShopError(
            translate('Không xác định được tài khoản Telegram. Vui lòng mở chat riêng với bot.')
        )
    return user


def callback_data(call: CallbackQuery) -> str:
    if call.data is None:
        raise ShopError(translate('Nút không còn hợp lệ. Vui lòng dùng /start để mở menu mới.'))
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
            [(translate('🛍 Sản Phẩm'), 'menu:products'), (translate('💎 Số Dư'), 'menu:balance')],
            [
                (translate('⚡ Nạp Tiền'), 'menu:topup'),
                (translate('🧾 Lịch Sử Mua'), 'menu:history'),
            ],
            [
                (translate('📚 Hướng Dẫn'), 'menu:guide'),
                (translate('🛟 Bảo Hành'), 'menu:warranty'),
            ],
            [(translate('🔌 API Mua Hàng'), 'menu:api')],
            [(translate('🌐 Ngôn Ngữ'), 'menu:language')],
        ]
    )
