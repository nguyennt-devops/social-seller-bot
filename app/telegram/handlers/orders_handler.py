from __future__ import annotations

from html import escape

from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, FSInputFile, InlineKeyboardButton, Message
from aiogram.utils.keyboard import InlineKeyboardBuilder

from app.core.constants import BOT_MAX_QUANTITY, PAGE_SIZE
from app.core.errors import ShopError
from app.core.i18n import translate
from app.inventory.delivery import order_file
from app.inventory.formats import ProductFormatError
from app.telegram.context import HandlerGroup
from app.telegram.keyboards import (
    back_menu,
    callback_data,
    date,
    keyboard,
    money,
    present,
    support_footer,
    user_of,
)
from app.telegram.pagination import send_order_document, send_page
from app.telegram.states import ShopStates
from app.telegram.warranty_formatter import warranty_caption


class OrderHandlers(HandlerGroup):
    """Purchase confirmation, TXT delivery and order history."""

    async def _show_quantity_prompt(self, call: CallbackQuery, state: FSMContext, product):
        limit = min(product['stock'], BOT_MAX_QUANTITY)
        account = await self.database.user(user_of(call).id)
        await state.set_state(ShopStates.quantity)
        await state.set_data({'product_id': product['id']})
        await present(
            call,
            translate(
                '🛒 <b>{p0}</b>\n'
                '━━━━━━━━━━━━━━━━━━\n'
                '💰 Đơn giá: <b>{p1}</b> / tài khoản\n'
                '📦 Tồn kho: <b>{p2}</b> tài khoản\n'
                '👛 Số dư ví: <b>{p3}</b>\n'
                '\n'
                '✍️ <b>Nhập số lượng muốn mua (1–{p4})</b>\n'
                'Gửi một số vào ô chat bên dưới, ví dụ: <code>{p5}</code>.\n'
                '\n'
                'Bạn sẽ được xem tổng tiền và xác nhận trước khi thanh toán.\n'
                'Dùng /cancel để hủy.',
                p0=escape(product['name']),
                p1=money(product['price']),
                p2=product['stock'],
                p3=money(account['balance']),
                p4=limit,
                p5=min(5, limit),
            ),
            keyboard([[(translate('← Quay Lại'), f'product:{product["id"]}')]]),
        )

    async def ask_quantity(self, call: CallbackQuery, state: FSMContext):
        product_id = int(callback_data(call).split(':')[1])
        product = await self.database.product(product_id)
        if not product or not product['active'] or not product['stock']:
            raise ShopError(translate('Sản phẩm đã hết hàng hoặc ngừng bán.'))
        await self._show_quantity_prompt(call, state, product)

    async def quantity(self, message: Message, state: FSMContext):
        raw = (message.text or '').strip()
        if not raw.isascii() or not raw.isdigit():
            raise ShopError(translate('Nhập số lượng là số từ 1 trở lên. Gõ /cancel để hủy.'))
        significant = raw.lstrip('0') or '0'
        if len(significant) > 5 or int(significant) > BOT_MAX_QUANTITY:
            raise ShopError('Mỗi lượt mua qua bot tối đa 20.000 tài khoản.', 'quantity_limit', 422)
        await self._confirm_quantity(message, state, int(significant))

    async def _confirm_quantity(self, event, state: FSMContext, quantity: int):
        data = await state.get_data()
        quote = await self.database.create_quote(user_of(event).id, data['product_id'], quantity)
        await state.clear()
        await send_page(
            event,
            translate(
                '🧾 <b>Xác Nhận Mua</b>\n'
                '\n'
                'Sản phẩm: {p0}\n'
                'Số lượng: {p1}\n'
                'Tổng tiền: <b>{p2}</b>\n'
                '\n'
                'Xác nhận để thanh toán bằng số dư ví và nhận hàng.\n'
                'Vui lòng xác nhận trong 10 phút.',
                p0=escape(quote['name']),
                p1=quote['quantity'],
                p2=money(quote['amount']),
            ),
            reply_markup=keyboard(
                [
                    [(translate('✅ Xác Nhận Mua'), f'checkout:{quote["token"]}')],
                    [(translate('← Chọn Lại'), 'menu:products')],
                ]
            ),
        )

    async def checkout(self, call: CallbackQuery):
        order = await self.database.checkout(user_of(call).id, callback_data(call).split(':')[1])
        await self.deliver(call, order['id'])

    async def deliver(self, event, order_id):
        try:
            async with order_file(
                self.database, order_id, user_of(event).id, self.configuration
            ) as (order, path):
                await self._send_delivery(event, order, path)
        except ProductFormatError as error:
            raise ShopError(
                translate('Chưa thể tải hàng. Vui lòng gửi mã đơn cho hỗ trợ.')
            ) from error

    async def _send_delivery(self, event, order, path):
        caption = (
            warranty_caption(order) if order['original_order_id'] else self._purchase_caption(order)
        )
        await send_order_document(
            event,
            FSInputFile(path, filename=path.name),
            caption=caption,
            reply_markup=back_menu(),
            protect_content=True,
        )
        await self.database.mark_delivered(order['id'])

    def _purchase_caption(self, order) -> str:
        warranty = translate(self.configuration.warranty_text).strip()
        if len(warranty) > 400:
            warranty = translate('Xem mục Bảo hành trong menu chính.')
        caption = translate(
            '✅ <b>Mua Thành Công!</b>\n'
            '\n'
            '🏷 <b>Mã Đơn:</b> <code>{p0}</code>\n'
            '📦 <b>Sản Phẩm:</b> {p1}\n'
            '🔢 <b>Số Lượng: {p2}</b>\n'
            '💰 <b>Tổng: {p3}</b>\n'
            '\n'
            '📋 <b>Format:</b> <code>{p4}</code>',
            p0=escape(order['order_id']),
            p1=escape(order['product_name']),
            p2=order['quantity'],
            p3=money(order['amount']),
            p4=escape(order['format']),
        )
        if warranty:
            caption += translate('\n🛡 <b>Bảo Hành:</b> ') + escape(warranty)
        return caption + support_footer(self.configuration)

    async def order(self, call: CallbackQuery):
        await self.deliver(call, int(callback_data(call).split(':')[1]))

    async def history(self, event, state: FSMContext, page=0):
        await state.clear()
        rows = await self.database.history(
            user_of(event).id, offset=page * PAGE_SIZE, limit=PAGE_SIZE + 1
        )
        buttons = InlineKeyboardBuilder()
        text = [translate('🧾 <b>Lịch Sử Mua</b>'), '']
        for order in rows[:PAGE_SIZE]:
            text.append(
                translate(
                    '{p0} · {p1} ×{p2} · {p3}\n{p4} · {p5}',
                    p0=order['order_id'],
                    p1=escape(order['product_name']),
                    p2=order['quantity'],
                    p3=money(order['amount']),
                    p4=date(order['created_at']),
                    p5=translate('Đã giao') if order['delivered_at'] else translate('Chờ tải hàng'),
                )
            )
            buttons.row(
                InlineKeyboardButton(
                    text=f'📥 {order["order_id"]}', callback_data=f'order:{order["id"]}'
                )
            )
        if not rows:
            text.append(translate('Bạn chưa có đơn hàng nào.'))
        navigation_buttons = []
        if page:
            navigation_buttons.append(
                InlineKeyboardButton(text=translate('← Trước'), callback_data=f'history:{page - 1}')
            )
        if len(rows) > PAGE_SIZE:
            navigation_buttons.append(
                InlineKeyboardButton(text=translate('Sau →'), callback_data=f'history:{page + 1}')
            )
        if navigation_buttons:
            buttons.row(*navigation_buttons)
        buttons.row(
            InlineKeyboardButton(text=translate('⚡ Lịch Sử Nạp Tiền'), callback_data='topups:0')
        )
        buttons.row(InlineKeyboardButton(text=translate('← Menu Chính'), callback_data='menu:home'))
        await present(event, '\n'.join(text), buttons.as_markup())

    async def page_history(self, call: CallbackQuery, state: FSMContext):
        await self.history(call, state, int(callback_data(call).split(':')[1]))
