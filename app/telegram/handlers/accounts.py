from __future__ import annotations

from html import escape

from aiogram.fsm.context import FSMContext
from aiogram.types import InlineKeyboardButton
from aiogram.utils.keyboard import InlineKeyboardBuilder

from app.api.guide import telegram_guide
from app.errors import ShopError
from app.i18n import tr
from app.telegram.context import HandlerGroup
from app.telegram.pages import send_page
from app.telegram.ui import back_menu, keyboard, main_menu, money, present, support_footer, user_of


class AccountHandlers(HandlerGroup):
    """Customer home, wallet and private API instructions."""

    async def api_key(self, event, state: FSMContext):
        await state.clear()
        key = await self.db.get_or_create_api_key(user_of(event).id)
        await send_page(
            event,
            tr(
                '🔌 <b>API Mua Hàng</b>\n'
                '\n'
                'Key của bạn:\n'
                '<code>{p0}</code>\n'
                '\n'
                'Dùng key để mua hàng bằng công cụ của bạn. Tiền được trừ từ ví trong bot.\n'
                '\n'
                'Giữ riêng key này vì người có key có thể mua bằng số dư của bạn.\n'
                '\n'
                'Bấm Hướng dẫn sử dụng để xem cách mua.',
                p0=escape(key),
            )
            + support_footer(self.cfg),
            reply_markup=keyboard(
                [[(tr('📘 Hướng Dẫn Sử Dụng'), 'api:docs')], [(tr('← Menu Chính'), 'menu:home')]]
            ),
            protect_content=True,
        )

    async def api_docs(self, event, state: FSMContext, product_id: int | None = None):
        await state.clear()
        if product_id is None:
            products = [dict(row) for row in await self.db.products(limit=8)]
        else:
            product = await self.db.product(product_id)
            if product is None or not product['active']:
                raise ShopError(tr('Sản phẩm không còn được bán.'))
            products = [dict(product)]
        key = await self.db.get_or_create_api_key(user_of(event).id)
        text = telegram_guide(self.cfg, products, key) + support_footer(self.cfg)
        builder = InlineKeyboardBuilder()
        builder.row(
            InlineKeyboardButton(
                text=tr('← Quay Lại') if product_id is not None else tr('← Menu Chính'),
                callback_data=f'product:{product_id}' if product_id is not None else 'menu:home',
            )
        )
        await send_page(event, text, reply_markup=builder.as_markup(), protect_content=True)

    async def home(self, event, state: FSMContext):
        await state.clear()
        await self.db.get_or_create_api_key(user_of(event).id)
        text = tr(
            '👋 <b>Chào {p0}!</b>\n\nChào mừng bạn đến với <b>{p1}</b>.\n\n',
            p0=escape(user_of(event).first_name),
            p1=escape(self.cfg.shop_name),
        )
        if self.cfg.welcome_note:
            text += escape(self.cfg.welcome_note) + '\n\n'
        text += tr('Chọn Sản phẩm để mua hàng hoặc xem các mục bên dưới.')
        await present(event, text, main_menu())

    async def balance(self, event, state: FSMContext):
        await state.clear()
        user = await self.db.user(user_of(event).id)
        if user is None:
            raise ShopError(tr('Chưa có tài khoản ví. Vui lòng dùng /start rồi thử lại.'))
        await present(
            event,
            tr(
                '💰 <b>Số Dư Của Bạn</b>\n'
                '\n'
                'Hiện có: <b>{p0}</b>\n'
                'Tổng đã nạp: {p1}\n'
                'Tổng đã mua: {p2}\n'
                '\n'
                'Gõ /topup để nạp thêm tiền.',
                p0=money(user['balance']),
                p1=money(user['total_topup']),
                p2=money(user['total_spent']),
            ),
            back_menu(),
        )
