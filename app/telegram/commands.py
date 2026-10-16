"""Telegram command menus for customers and administrators."""

from aiogram import Bot
from aiogram.types import BotCommand, BotCommandScopeAllPrivateChats, BotCommandScopeChat

from app.i18n import tr, using_language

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

ADMIN_COMMANDS = (
    ('admin', 'Hướng Dẫn Quản Trị'),
    ('addproduct', 'Thêm Sản Phẩm'),
    ('products', 'Quản Lý Sản Phẩm Và Tồn Kho'),
    ('import', 'Nhập Kho Từ File TXT'),
    ('format', 'Đặt Định Dạng Tài Khoản'),
    ('price', 'Thay Đổi Giá Sản Phẩm'),
    ('active', 'Ẩn Hoặc Hiện Sản Phẩm'),
    ('pending', 'Xem Yêu Cầu Nạp Chờ Duyệt'),
    ('approve', 'Duyệt Yêu Cầu Nạp Tiền'),
    ('reject', 'Từ Chối Yêu Cầu Nạp Tiền'),
    ('paymentissues', 'Kiểm Tra Giao Dịch Pay2S'),
)

LANGUAGE_COMMAND = ('language', 'Chọn Ngôn Ngữ')


def command_menu(is_admin: bool = False, language: str = 'vi') -> list[BotCommand]:
    commands = (ADMIN_COMMANDS if is_admin else USER_COMMANDS) + (LANGUAGE_COMMAND,)
    with using_language(language):
        return [
            BotCommand(command=name, description=tr(description)) for name, description in commands
        ]


async def setup_commands(bot: Bot):
    commands = command_menu()
    await bot.set_my_commands(commands)
    await bot.set_my_commands(commands, scope=BotCommandScopeAllPrivateChats())


async def sync_chat_commands(bot: Bot, chat_id: int, is_admin: bool, language: str = 'vi'):
    await bot.set_my_commands(
        command_menu(is_admin, language), scope=BotCommandScopeChat(chat_id=chat_id)
    )
