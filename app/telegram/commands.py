"""Telegram command menus for customers and administrators."""

from aiogram import Bot
from aiogram.types import BotCommand, BotCommandScopeAllPrivateChats, BotCommandScopeChat

from app.i18n import tr, using_language

USER_COMMANDS = (
    ('start', 'Mở Menu Chính'),
    ('menu', 'Danh Sách Sản Phẩm'),
    ('product', 'Danh Sách Sản Phẩm'),
    ('balance', 'Xem Số Dư'),
    ('topup', 'Nạp Tiền Vào Ví'),
    ('buy', 'Mua Tài Khoản'),
    ('history', 'Lịch Sử Mua'),
    ('cancel', 'Hủy Thao Tác Đang Làm'),
    ('api', 'Xem Key Mua Hàng'),
    ('apidocs', 'Cách Mua Hàng Qua API'),
)

ADMIN_COMMANDS = (
    ('admin_admin', 'Hướng Dẫn Quản Trị'),
    ('addproduct_admin', 'Thêm Sản Phẩm'),
    ('products_admin', 'Quản Lý Sản Phẩm Và Tồn Kho'),
    ('import_admin', 'Nhập Kho Từ File TXT'),
    ('format_admin', 'Đặt Định Dạng Tài Khoản'),
    ('type_admin', 'Đặt Product Type'),
    ('price_admin', 'Thay Đổi Giá Sản Phẩm'),
    ('active_admin', 'Ẩn Hoặc Hiện Sản Phẩm'),
    ('pending_admin', 'Xem Yêu Cầu Nạp Chờ Duyệt'),
    ('approve_admin', 'Duyệt Yêu Cầu Nạp Tiền'),
    ('reject_admin', 'Từ Chối Yêu Cầu Nạp Tiền'),
    ('paymentissues_admin', 'Kiểm Tra Giao Dịch Pay2S'),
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
