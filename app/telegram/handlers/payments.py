from __future__ import annotations

import time
from html import escape

from aiogram.fsm.context import FSMContext
from aiogram.types import BufferedInputFile, CallbackQuery, InlineKeyboardButton, Message
from aiogram.utils.keyboard import InlineKeyboardBuilder

from app.constants import PAGE_SIZE, TOPUP_AMOUNTS
from app.errors import ShopError
from app.i18n import tr
from app.payments.qr import PaymentQRError, generate_payment_qr
from app.telegram.context import HandlerGroup
from app.telegram.pages import send_photo_page
from app.telegram.states import ShopStates
from app.telegram.ui import (
    back_menu,
    callback_data,
    date,
    keyboard,
    money,
    present,
    support_footer,
    support_link,
    user_of,
)


class PaymentHandlers(HandlerGroup):
    """Expiring topup requests, transfer QR and payment history."""

    async def topup_menu(self, event, state: FSMContext):
        await state.clear()
        b = InlineKeyboardBuilder()
        for amount in TOPUP_AMOUNTS:
            b.button(text=f'{amount:,}'.replace(',', '.'), callback_data=f'topup:{amount}')
        b.button(text=tr('✏️ Số Khác'), callback_data='topup:custom')
        b.adjust(3, 3)
        b.row(InlineKeyboardButton(text='← Menu', callback_data='menu:home'))
        await present(
            event,
            tr(
                '⚡ <b>Nạp Tiền Vào Ví</b>\n'
                '\n'
                'Chọn mệnh giá hoặc bấm Số Khác để nhập tay.\n'
                'Tối thiểu: <b>10.000</b> · Tối đa: 10.000.000'
            )
            + support_footer(self.cfg),
            b.as_markup(),
        )

    async def topup_choice(self, call: CallbackQuery, state: FSMContext):
        await state.clear()
        if not self.cfg.topups_enabled:
            await present(
                call,
                tr('⚡ <b>Nạp Tiền</b>\n\nNạp tiền chưa mở. Vui lòng quay lại sau.')
                + support_footer(self.cfg),
                back_menu(),
            )
            return
        value = callback_data(call).split(':')[1]
        if value == 'custom':
            await state.set_state(ShopStates.topup_amount)
            await present(
                call,
                tr(
                    '✏️ Gửi số tiền VND, ví dụ: <code>150000</code>.\n'
                    'Từ 10.000 đến 10.000.000. Dùng /cancel để hủy.'
                ),
                back_menu(),
            )
        else:
            amount = int(value)
            if amount not in TOPUP_AMOUNTS:
                raise ShopError(tr('Mệnh giá không hợp lệ.'))
            await self.create_topup(call, amount)

    async def topup_amount(self, message: Message, state: FSMContext):
        value = (message.text or '').strip()
        if not value.isascii() or not value.isdigit() or len(value) > 8:
            raise ShopError(tr('Nhập số tiền bằng chữ số, ví dụ: 150000.'))
        await self.create_topup(message, int(value))
        await state.clear()

    async def create_topup(self, event, amount):
        if not self.cfg.topups_enabled:
            raise ShopError(tr('Nạp tiền chưa mở. Vui lòng quay lại sau.'))
        row = await self.db.create_topup(user_of(event).id, amount)
        ref = row['reference']
        image = None
        if self.cfg.bank_account:
            try:
                image = await generate_payment_qr(
                    self.cfg.bank_account,
                    self.cfg.bank_owner,
                    self.cfg.pay2s_gateway or self.cfg.bank_name,
                    amount,
                    ref,
                )
            except PaymentQRError as exc:
                raise ShopError(str(exc), 'qr_unavailable', 503) from exc
        remaining = row['expires_at'] - int(time.time())
        if remaining <= 0:
            raise ShopError(
                tr('Yêu cầu nạp đã hết hạn. Vui lòng chọn số tiền để tạo mã mới.'), 'topup_expired'
            )
        bank_name = self.cfg.bank_name
        if bank_name.strip().upper() == 'ACB':
            bank_name = 'ACB ( Ngân hàng Á Châu )'
        bank = (
            (
                tr(
                    '<b>Ngân Hàng:</b> <b>{p0}</b>\n<b>STK:</b> <code>{p1}</code>\n',
                    p0=escape(bank_name),
                    p1=escape(self.cfg.bank_account),
                )
            )
            if self.cfg.bank_account
            else (
                tr(
                    'Liên hệ {p0} để nhận thông tin chuyển khoản.\n',
                    p0=support_link(self.cfg),
                )
            )
        )
        confirmation = (
            tr('Sau khi chuyển khoản, hệ thống sẽ tự cộng tiền vào ví trong vài giây.')
            if self.cfg.pay2s_webhook_enabled
            else tr('Sau khi chuyển khoản, tiền sẽ vào ví khi shop xác nhận.')
        )
        caption = (
            tr(
                '⚡️ <b>Yêu Cầu Nạp {p0}</b>\n'
                '\n'
                '{p1}<b>Số Tiền:</b> <b>{p2}</b>\n'
                '<b>Nội Dung:</b> <code>{p3}</code>\n'
                '\n'
                '⏰ Yêu cầu hết hạn sau {p4} phút.\n',
                p0=money(amount),
                p1=bank,
                p2=money(amount),
                p3=ref,
                p4=(remaining + 59) // 60,
            )
            + confirmation
        )
        if self.cfg.bank_account:
            caption += support_footer(self.cfg)
        if image is not None:
            await send_photo_page(
                event,
                BufferedInputFile(image, filename=f'nap-{ref}.png'),
                caption=caption,
                reply_markup=back_menu(),
            )
        else:
            await present(event, caption, back_menu())

    async def topup_history(self, call: CallbackQuery):
        page = int(callback_data(call).split(':')[1])
        rows = await self.db.topups(user_of(call).id, offset=page * PAGE_SIZE, limit=PAGE_SIZE + 1)
        status = {
            'pending': tr('Chờ thanh toán'),
            'approved': tr('Đã cộng ví'),
            'rejected': tr('Đã từ chối'),
            'expired': tr('Đã hết hạn'),
        }
        lines = [tr('⚡ <b>Lịch Sử Nạp Tiền</b>'), '']
        for r in rows[:PAGE_SIZE]:
            lines.append(
                f'{r["reference"]} · {money(r["amount"])} · {status[r["status"]]} · {date(r["created_at"])}'
            )
        if not rows:
            lines.append(tr('Chưa có yêu cầu nạp tiền.'))
        nav = []
        if page:
            nav.append((tr('← Trước'), f'topups:{page - 1}'))
        if len(rows) > PAGE_SIZE:
            nav.append((tr('Sau →'), f'topups:{page + 1}'))
        await present(
            call,
            '\n'.join(lines),
            keyboard(([nav] if nav else []) + [[(tr('← Menu Chính'), 'menu:home')]]),
        )
