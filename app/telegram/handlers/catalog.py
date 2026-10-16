from __future__ import annotations

from html import escape

from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, InlineKeyboardButton
from aiogram.utils.keyboard import InlineKeyboardBuilder

from app.constants import PAGE_SIZE
from app.errors import ShopError
from app.i18n import tr
from app.telegram.context import BotContext, HandlerGroup
from app.telegram.handlers.accounts import AccountHandlers
from app.telegram.ui import callback_data, keyboard, money, present, support_footer


class CatalogHandlers(HandlerGroup):
    """Product catalog, details and product-specific help."""

    def __init__(self, context: BotContext, accounts: AccountHandlers):
        super().__init__(context)
        self.accounts = accounts

    async def catalog(self, event, state: FSMContext, page=0):
        await state.clear()
        rows = await self.db.products(offset=page * PAGE_SIZE, limit=PAGE_SIZE + 1)
        b = InlineKeyboardBuilder()
        for p in rows[:PAGE_SIZE]:
            stock = tr('Còn {p0}', p0=p['stock']) if p['stock'] else tr('Hết')
            b.row(
                InlineKeyboardButton(
                    text=f'📧 {p["name"]} | {money(p["price"])} | {stock}',
                    callback_data=f'product:{p["id"]}',
                )
            )
        nav = []
        if page:
            nav.append(
                InlineKeyboardButton(text=tr('← Trước'), callback_data=f'catalog:{page - 1}')
            )
        if len(rows) > PAGE_SIZE:
            nav.append(InlineKeyboardButton(text=tr('Sau →'), callback_data=f'catalog:{page + 1}'))
        if nav:
            b.row(*nav)
        b.row(InlineKeyboardButton(text=tr('← Menu Chính'), callback_data='menu:home'))
        text = tr('🛍 <b>{p0}</b>\n\nChọn sản phẩm muốn mua:', p0=escape(self.cfg.shop_name))
        if not rows:
            text += tr('\nHiện chưa có sản phẩm.')
        await present(event, text, b.as_markup())

    async def product(self, call: CallbackQuery, state: FSMContext):
        await state.clear()
        p = await self.db.product(int(callback_data(call).split(':')[1]))
        if not p or not p['active']:
            raise ShopError(tr('Sản phẩm không còn được bán.'))
        rows = [
            [
                (tr('📖 Hướng dẫn'), f'product_action:{p["id"]}:guide'),
                (tr('🛡 Bảo hành'), f'product_action:{p["id"]}:warranty'),
            ],
            [
                (tr('⚡ Mua Ngay'), f'quantity:{p["id"]}'),
                ('🔌 API', f'product_action:{p["id"]}:api'),
            ],
            [(tr('← Quay Lại'), 'menu:products')],
        ]
        description = p['description'].strip()
        if description == 'Format: ' + p['format']:
            description = ''
        lines = [
            f'<b>{escape(p["name"])}</b>',
            tr('💰 Giá: <b>{p0}</b>', p0=money(p['price'])),
            f'📋 Format: <code>{escape(p["format"])}</code>',
            tr('📦 Còn: {p0}', p0=p['stock']) if p['stock'] else tr('📦 Tạm hết hàng'),
        ]
        if description:
            lines.extend(['', escape(description)])
        await present(call, '\n'.join(lines) + support_footer(self.cfg), keyboard(rows))

    async def product_action(self, call: CallbackQuery, state: FSMContext):
        await state.clear()
        _, raw_id, action = callback_data(call).split(':')
        product_id = int(raw_id)
        product = await self.db.product(product_id)
        if product is None or not product['active']:
            raise ShopError(tr('Sản phẩm không còn được bán.'))
        if action == 'api':
            await self.accounts.api_docs(call, state, product_id=product_id)
            return
        if action == 'guide':
            text = (
                tr('📖 <b>Hướng Dẫn Mua Hàng</b>\n')
                + escape(product['name'])
                + tr(
                    '\n'
                    '\n'
                    '1. Bấm Mua ngay và nhập số lượng.\n'
                    '2. Kiểm tra tổng tiền rồi xác nhận thanh toán.\n'
                    '3. Tải file TXT trong chat; mỗi dòng là một tài khoản.\n'
                    '\n'
                    'Format: <code>{p0}</code>\n'
                    '\n'
                    'Nhận lại hàng đã mua tại Lịch sử mua.',
                    p0=escape(product['format']),
                )
            )
        else:
            text = (
                tr('🛡 <b>Bảo Hành</b>\n')
                + escape(product['name'])
                + '\n\n'
                + escape(tr(self.cfg.warranty_text))
            )
        text += support_footer(self.cfg)
        await present(call, text, keyboard([[(tr('← Quay Lại'), f'product:{product_id}')]]))

    async def page_catalog(self, call: CallbackQuery, state: FSMContext):
        await self.catalog(call, state, int(callback_data(call).split(':')[1]))
