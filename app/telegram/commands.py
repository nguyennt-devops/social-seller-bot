"""Telegram command menus for customers and administrators."""

import logging

from aiogram import Bot
from aiogram.exceptions import TelegramAPIError
from aiogram.types import BotCommand, BotCommandScopeAllPrivateChats, BotCommandScopeChat

from app.core.i18n import translate, using_language

logger = logging.getLogger(__name__)

USER_COMMANDS = (
    ('start', 'Mở Menu Chính'),
    ('menu', 'Danh Sách Sản Phẩm'),
    ('balance', 'Xem Số Dư'),
    ('topup', 'Nạp Tiền Vào Ví'),
    ('buy', 'Mua Tài Khoản'),
    ('history', 'Lịch Sử Mua'),
    ('cancel', 'Hủy Thao Tác Đang Làm'),
    ('api', 'Xem Key Mua Hàng'),
    ('apidocs', 'Cách Mua Hàng Qua API'),
)

ADMIN_COMMANDS = (('admin', 'Lấy Key Quản Trị Web'),)

LANGUAGE_COMMAND = ('language', 'Chọn Ngôn Ngữ')


def command_menu(is_admin: bool = False, language: str = 'vi') -> list[BotCommand]:
    commands = ADMIN_COMMANDS if is_admin else USER_COMMANDS + (LANGUAGE_COMMAND,)
    with using_language(language):
        return [
            BotCommand(command=name, description=translate(description))
            for name, description in commands
        ]


async def setup_commands(bot: Bot, admin_ids: frozenset[int] = frozenset()):
    commands = command_menu()
    await bot.set_my_commands(commands)
    await bot.set_my_commands(commands, scope=BotCommandScopeAllPrivateChats())
    for admin_id in admin_ids:
        try:
            await sync_chat_commands(bot, admin_id, True)
        except TelegramAPIError:
            # The admin may not have opened a private chat with the bot yet.
            logger.warning('Could not update admin command menu; will retry in private chat')


async def sync_chat_commands(bot: Bot, chat_id: int, is_admin: bool, language: str = 'vi'):
    await bot.set_my_commands(
        command_menu(is_admin, language), scope=BotCommandScopeChat(chat_id=chat_id)
    )
