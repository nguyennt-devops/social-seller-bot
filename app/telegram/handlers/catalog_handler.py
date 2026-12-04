from __future__ import annotations

from html import escape

from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, InlineKeyboardButton
from aiogram.utils.keyboard import InlineKeyboardBuilder

from app.core.constants import PAGE_SIZE
from app.core.errors import ShopError
from app.core.i18n import translate
from app.telegram.context import BotContext, HandlerGroup
from app.telegram.handlers.accounts_handler import AccountHandlers
from app.telegram.keyboards import callback_data, keyboard, money, present, support_footer


class CatalogHandlers(HandlerGroup):
    """Product catalog, details and product-specific help."""

    def __init__(self, context: BotContext, accounts: AccountHandlers):
        super().__init__(context)
        self.accounts = accounts

    async def catalog(self, event, state: FSMContext, page=0):
        await state.clear()
        rows = await self.database.products(offset=page * PAGE_SIZE, limit=PAGE_SIZE + 1)
        buttons = InlineKeyboardBuilder()
        for product in rows[:PAGE_SIZE]:
            stock = (
                translate('Còn {p0}', p0=product['stock']) if product['stock'] else translate('Hết')
            )
            buttons.row(
                InlineKeyboardButton(
                    text=f'📧 {product["name"]} | {money(product["price"])} | {stock}',
                    callback_data=f'product:{product["id"]}',
                )
            )
        navigation_buttons = []
        if page:
            navigation_buttons.append(
                InlineKeyboardButton(text=translate('← Trước'), callback_data=f'catalog:{page - 1}')
            )
        if len(rows) > PAGE_SIZE:
            navigation_buttons.append(
                InlineKeyboardButton(text=translate('Sau →'), callback_data=f'catalog:{page + 1}')
            )
        if navigation_buttons:
            buttons.row(*navigation_buttons)
        buttons.row(InlineKeyboardButton(text=translate('← Menu Chính'), callback_data='menu:home'))
        text = translate(
            '🛍 <b>{p0}</b>\n\nChọn sản phẩm muốn mua:', p0=escape(self.configuration.shop_name)
        )
        if not rows:
            text += translate('\nHiện chưa có sản phẩm.')
        await present(event, text, buttons.as_markup())

    async def product(self, call: CallbackQuery, state: FSMContext):
        await state.clear()
        product = await self.database.product(int(callback_data(call).split(':')[1]))
        if not product or not product['active']:
            raise ShopError(translate('Sản phẩm không còn được bán.'))
        rows = [
            [
                (translate('📖 Hướng dẫn'), f'product_action:{product["id"]}:guide'),
                (translate('🛡 Bảo hành'), f'product_action:{product["id"]}:warranty'),
            ],
            [
                (translate('⚡ Mua Ngay'), f'quantity:{product["id"]}'),
                ('🔌 API', f'product_action:{product["id"]}:api'),
            ],
            [(translate('← Quay Lại'), 'menu:products')],
        ]
        description = product['description'].strip()
        if description == 'Format: ' + product['format']:
            description = ''
        lines = [
            f'<b>{escape(product["name"])}</b>',
            translate('💰 Giá: <b>{p0}</b>', p0=money(product['price'])),
            f'📋 Format: <code>{escape(product["format"])}</code>',
            translate('📦 Còn: {p0}', p0=product['stock'])
            if product['stock']
            else translate('📦 Tạm hết hàng'),
        ]
        if description:
            lines.extend(['', escape(description)])
        await present(call, '\n'.join(lines) + support_footer(self.configuration), keyboard(rows))

    async def product_action(self, call: CallbackQuery, state: FSMContext):
        await state.clear()
        _, raw_id, action = callback_data(call).split(':')
        product_id = int(raw_id)
        product = await self.database.product(product_id)
        if product is None or not product['active']:
            raise ShopError(translate('Sản phẩm không còn được bán.'))
        if action == 'api':
            await self.accounts.api_docs(call, state, product_id=product_id)
            return
        if action == 'guide':
            text = (
                translate('📖 <b>Hướng Dẫn Mua Hàng</b>\n')
                + escape(product['name'])
                + translate(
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
                translate('🛡 <b>Bảo Hành</b>\n')
                + escape(product['name'])
                + '\n\n'
                + escape(translate(self.configuration.warranty_text))
            )
        text += support_footer(self.configuration)
        await present(call, text, keyboard([[(translate('← Quay Lại'), f'product:{product_id}')]]))

    async def page_catalog(self, call: CallbackQuery, state: FSMContext):
        await self.catalog(call, state, int(callback_data(call).split(':')[1]))
