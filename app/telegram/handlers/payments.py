from __future__ import annotations

import time
from html import escape

from aiogram.fsm.context import FSMContext
from aiogram.types import BufferedInputFile, CallbackQuery, InlineKeyboardButton, Message
from aiogram.utils.keyboard import InlineKeyboardBuilder

from app.constants import PAGE_SIZE, TOPUP_AMOUNTS
from app.errors import ShopError
from app.i18n import tr
from app.payments.qr import PaymentQRError, generate_bank_qr, generate_usdt_qr
from app.telegram.context import HandlerGroup
from app.telegram.pages import send_page, send_photo_page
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
        pay_cfg = await self.db.payment_settings(self.cfg)
        if pay_cfg['usdt_bep20_enabled']:
            b = InlineKeyboardBuilder()
            b.button(text=tr('🏦 Ngân Hàng (VietQR)'), callback_data='topup_method:bank')
            b.button(text=tr('💎 USDT (BEP-20)'), callback_data='topup_method:usdt_bep20')
            b.adjust(1)
            b.row(InlineKeyboardButton(text='← Menu', callback_data='menu:home'))
            await present(
                event,
                tr(
                    '⚡ <b>Nạp Tiền Vào Ví</b>\n'
                    '\n'
                    'Chọn phương thức nạp tiền bên dưới.\n'
                    'Tối thiểu: <b>10.000</b> · Tối đa: 10.000.000\n'
                    'Tỷ giá USDT: <b>1 USDT = {p0}</b>',
                    p0=money(pay_cfg['usdt_vnd_rate']),
                )
                + support_footer(self.cfg),
                b.as_markup(),
            )
            return
        await self._present_amount_menu(event, 'bank', pay_cfg, allow_switch=False)

    async def topup_method_choice(self, call: CallbackQuery, state: FSMContext):
        await state.clear()
        method = callback_data(call).split(':')[1]
        if method not in ('bank', 'usdt_bep20'):
            raise ShopError(tr('Phương thức nạp tiền không hợp lệ.'))
        pay_cfg = await self.db.payment_settings(self.cfg)
        await self._present_amount_menu(
            call,
            method,
            pay_cfg,
            allow_switch=bool(pay_cfg['usdt_bep20_enabled']),
        )

    async def _present_amount_menu(
        self, event, method: str, pay_cfg: dict, *, allow_switch: bool = False
    ):
        prefix = 'topup_usdt' if method == 'usdt_bep20' else 'topup'
        b = InlineKeyboardBuilder()
        for amount in TOPUP_AMOUNTS:
            b.button(text=f'{amount:,}'.replace(',', '.'), callback_data=f'{prefix}:{amount}')
        b.button(text=tr('✏️ Số Khác'), callback_data=f'{prefix}:custom')
        b.adjust(3, 3)
        if allow_switch:
            b.row(
                InlineKeyboardButton(text=tr('← Đổi Phương Thức'), callback_data='menu:topup'),
                InlineKeyboardButton(text='← Menu', callback_data='menu:home'),
            )
        else:
            b.row(InlineKeyboardButton(text='← Menu', callback_data='menu:home'))

        if method == 'usdt_bep20':
            text = tr(
                '💎 <b>Nạp Tiền Qua USDT (BEP-20)</b>\n'
                '\n'
                'Chọn mệnh giá VND muốn nạp (tự động quy đổi sang USDT).\n'
                'Tỷ giá hiện tại: <b>1 USDT = {p0}</b>\n'
                'Tối thiểu: <b>10.000</b> · Tối đa: 10.000.000',
                p0=money(pay_cfg['usdt_vnd_rate']),
            )
        else:
            text = tr(
                '⚡ <b>Nạp Tiền Vào Ví</b>\n'
                '\n'
                'Chọn mệnh giá hoặc bấm Số Khác để nhập tay.\n'
                'Tối thiểu: <b>10.000</b> · Tối đa: 10.000.000'
            )
        await present(event, text + support_footer(self.cfg), b.as_markup())

    async def topup_choice(self, call: CallbackQuery, state: FSMContext):
        await state.clear()
        raw = callback_data(call)
        prefix, value = raw.split(':', 1)
        method = 'usdt_bep20' if prefix == 'topup_usdt' else 'bank'
        pay_cfg = await self.db.payment_settings(self.cfg)
        enabled = (
            pay_cfg['usdt_topups_enabled']
            if method == 'usdt_bep20'
            else pay_cfg['bank_topups_enabled']
        )
        if not enabled:
            await present(
                call,
                tr('⚡ <b>Nạp Tiền</b>\n\nNạp tiền chưa mở. Vui lòng quay lại sau.')
                + support_footer(self.cfg),
                back_menu(),
            )
            return
        if value == 'custom':
            await state.set_state(ShopStates.topup_amount)
            await state.update_data(topup_method=method)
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
            await self.create_topup(call, amount, method=method)

    async def topup_amount(self, message: Message, state: FSMContext):
        value = (message.text or '').strip()
        if not value.isascii() or not value.isdigit() or len(value) > 8:
            raise ShopError(tr('Nhập số tiền bằng chữ số, ví dụ: 150000.'))
        data = await state.get_data()
        method = data.get('topup_method', 'bank')
        await self.create_topup(message, int(value), method=method)
        await state.clear()

    async def _send_topup_information(
        self, event, caption: str, expires_at: int, photo: BufferedInputFile | None = None
    ) -> None:
        if photo is not None:
            message = await send_photo_page(event, photo, caption=caption, reply_markup=back_menu())
        else:
            message = await send_page(event, caption, reply_markup=back_menu())
        await self.db.schedule_message_deletion(message.chat.id, message.message_id, expires_at)

    async def create_topup(self, event, amount, method: str = 'bank'):
        pay_cfg = await self.db.payment_settings(self.cfg)
        if method == 'usdt_bep20':
            if not pay_cfg['usdt_topups_enabled']:
                raise ShopError(tr('Nạp tiền USDT BEP-20 chưa mở. Vui lòng quay lại sau.'))
            row = await self.db.create_topup(
                user_of(event).id,
                amount,
                method='usdt_bep20',
                exchange_rate=pay_cfg['usdt_vnd_rate'],
                wallet=pay_cfg['usdt_bep20_wallet'],
            )
            ref = row['reference']
            usdt_amount = row['usdt_amount']
            rate = row['exchange_rate'] or pay_cfg['usdt_vnd_rate']
            wallet = pay_cfg['usdt_bep20_wallet']
            remaining = row['expires_at'] - int(time.time())
            if remaining <= 0:
                raise ShopError(
                    tr('Yêu cầu nạp đã hết hạn. Vui lòng chọn số tiền để tạo mã mới.'),
                    'topup_expired',
                )
            image = await generate_usdt_qr(wallet)
            caption = tr(
                '💎 <b>Yêu Cầu Nạp {p0} (USDT BEP-20)</b>\n'
                '\n'
                '<b>Mạng Lưới:</b> <b>BNB Smart Chain (BEP-20)</b>\n'
                '<b>Ví Nhận:</b> <code>{p1}</code>\n'
                '<b>Số Lượng Cần Chuyển:</b> <code>{p2}</code> <b>USDT</b>\n'
                '<b>Tỷ Giá:</b> 1 USDT = {p3}\n'
                '<b>Mã Nạp:</b> <code>{p4}</code>\n'
                '\n'
                '⚠️ Vui lòng chuyển <b>đúng chính xác {p2} USDT</b> qua mạng <b>BEP-20 (BSC)</b>.\n'
                '⏰ Yêu cầu hết hạn sau {p5} phút.\n'
                'Hệ thống tự động kiểm tra giao dịch và cộng tiền sau khi đủ xác nhận mạng lưới.',
                p0=money(amount),
                p1=escape(wallet),
                p2=escape(str(usdt_amount)),
                p3=money(rate),
                p4=escape(ref),
                p5=(remaining + 59) // 60,
            ) + support_footer(self.cfg)
            await self._send_topup_information(
                event,
                caption,
                row['expires_at'],
                BufferedInputFile(image, filename=f'usdt-{ref}.png'),
            )
            return

        if not pay_cfg['bank_topups_enabled']:
            raise ShopError(tr('Nạp tiền chưa mở. Vui lòng quay lại sau.'))
        bank_cfg = await self.db.bank_config(self.cfg)
        row = await self.db.create_topup(
            user_of(event).id,
            amount,
            method='bank',
            bank_account=bank_cfg.bank_account,
            bank_gateway=bank_cfg.pay2s_gateway or bank_cfg.bank_name,
        )
        ref = row['reference']
        image = None
        if bank_cfg.bank_account:
            try:
                image = await generate_bank_qr(
                    bank_cfg.bank_account,
                    bank_cfg.bank_owner,
                    bank_cfg.pay2s_gateway or bank_cfg.bank_name,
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
        bank_name = bank_cfg.bank_name
        if bank_name.strip().upper() == 'ACB':
            bank_name = 'ACB ( Ngân hàng Á Châu )'
        bank = (
            (
                tr(
                    '<b>Ngân Hàng:</b> <b>{p0}</b>\n<b>STK:</b> <code>{p1}</code>\n'
                    '<b>Chủ tài khoản:</b> <b>{p2}</b>\n',
                    p0=escape(bank_name),
                    p1=escape(bank_cfg.bank_account),
                    p2=escape(bank_cfg.bank_owner),
                )
            )
            if bank_cfg.bank_account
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
        if bank_cfg.bank_account:
            caption += support_footer(self.cfg)
        if image is not None:
            await self._send_topup_information(
                event,
                caption,
                row['expires_at'],
                BufferedInputFile(image, filename=f'nap-{ref}.png'),
            )
        else:
            await self._send_topup_information(event, caption, row['expires_at'])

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
