from __future__ import annotations

from html import escape

from aiogram.fsm.context import FSMContext
from aiogram.types import InlineKeyboardButton
from aiogram.utils.keyboard import InlineKeyboardBuilder

from app.api.docs_guide import telegram_guide
from app.core.errors import ShopError
from app.core.i18n import translate
from app.storage.restocks_repo import subscribe_customer
from app.telegram.context import HandlerGroup
from app.telegram.keyboards import (
    back_menu,
    keyboard,
    main_menu,
    money,
    present,
    support_footer,
    user_of,
)
from app.telegram.pagination import send_page


class AccountHandlers(HandlerGroup):
    """Customer home, wallet and private API instructions."""

    async def api_key(self, event, state: FSMContext):
        await state.clear()
        key = await self.database.get_or_create_api_key(user_of(event).id)
        await send_page(
            event,
            translate(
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
            + support_footer(self.configuration),
            reply_markup=keyboard(
                [
                    [(translate('📘 Hướng Dẫn Sử Dụng'), 'api:docs')],
                    [(translate('← Menu Chính'), 'menu:home')],
                ]
            ),
            protect_content=True,
        )

    async def api_docs(self, event, state: FSMContext, product_id: int | None = None):
        await state.clear()
        if product_id is None:
            products = [dict(row) for row in await self.database.products(limit=8)]
        else:
            product = await self.database.product(product_id)
            if product is None or not product['active']:
                raise ShopError(translate('Sản phẩm không còn được bán.'))
            products = [dict(product)]
        key = await self.database.get_or_create_api_key(user_of(event).id)
        text = telegram_guide(self.configuration, products, key) + support_footer(
            self.configuration
        )
        builder = InlineKeyboardBuilder()
        builder.row(
            InlineKeyboardButton(
                text=translate('← Quay Lại')
                if product_id is not None
                else translate('← Menu Chính'),
                callback_data=f'product:{product_id}' if product_id is not None else 'menu:home',
            )
        )
        await send_page(event, text, reply_markup=builder.as_markup(), protect_content=True)

    async def home(self, event, state: FSMContext):
        await state.clear()
        await subscribe_customer(self.database, user_of(event).id)
        await self.database.get_or_create_api_key(user_of(event).id)
        text = translate(
            '👋 <b>Chào {p0}!</b>\n\nChào mừng bạn đến với <b>{p1}</b>.\n\n',
            p0=escape(user_of(event).first_name),
            p1=escape(self.configuration.shop_name),
        )
        if self.configuration.welcome_note:
            text += escape(self.configuration.welcome_note) + '\n\n'
        text += translate('Chọn Sản phẩm để mua hàng hoặc xem các mục bên dưới.')
        await present(event, text, main_menu())

    async def balance(self, event, state: FSMContext):
        await state.clear()
        user = await self.database.user(user_of(event).id)
        if user is None:
            raise ShopError(translate('Chưa có tài khoản ví. Vui lòng dùng /start rồi thử lại.'))
        await present(
            event,
            translate(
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
