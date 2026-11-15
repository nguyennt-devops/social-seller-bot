from __future__ import annotations

import time
from html import escape

from aiogram.fsm.context import FSMContext
from aiogram.types import BufferedInputFile, CallbackQuery, InlineKeyboardButton, Message
from aiogram.utils.keyboard import InlineKeyboardBuilder

from app.constants import PAGE_SIZE, TOPUP_AMOUNTS
from app.errors import ShopError
from app.i18n import translate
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
        payment_configuration = await self.database.payment_settings(self.configuration)
        if payment_configuration['usdt_bep20_enabled']:
            buttons = InlineKeyboardBuilder()
            buttons.button(
                text=translate('🏦 Ngân Hàng (VietQR)'), callback_data='topup_method:bank'
            )
            buttons.button(
                text=translate('💎 USDT (BEP-20)'), callback_data='topup_method:usdt_bep20'
            )
            buttons.adjust(1)
            buttons.row(InlineKeyboardButton(text='← Menu', callback_data='menu:home'))
            await present(
                event,
                translate(
                    '⚡ <b>Nạp Tiền Vào Ví</b>\n'
                    '\n'
                    'Chọn phương thức nạp tiền bên dưới.\n'
                    'Tối thiểu: <b>10.000</b> · Tối đa: 10.000.000\n'
                    'Tỷ giá USDT: <b>1 USDT = {p0}</b>',
                    p0=money(payment_configuration['usdt_vnd_rate']),
                )
                + support_footer(self.configuration),
                buttons.as_markup(),
            )
            return
        await self._present_amount_menu(event, 'bank', payment_configuration, allow_switch=False)

    async def topup_method_choice(self, call: CallbackQuery, state: FSMContext):
        await state.clear()
        method = callback_data(call).split(':')[1]
        if method not in ('bank', 'usdt_bep20'):
            raise ShopError(translate('Phương thức nạp tiền không hợp lệ.'))
        payment_configuration = await self.database.payment_settings(self.configuration)
        await self._present_amount_menu(
            call,
            method,
            payment_configuration,
            allow_switch=bool(payment_configuration['usdt_bep20_enabled']),
        )

    async def _present_amount_menu(
        self, event, method: str, payment_configuration: dict, *, allow_switch: bool = False
    ):
        prefix = 'topup_usdt' if method == 'usdt_bep20' else 'topup'
        buttons = InlineKeyboardBuilder()
        for amount in TOPUP_AMOUNTS:
            buttons.button(text=f'{amount:,}'.replace(',', '.'), callback_data=f'{prefix}:{amount}')
        buttons.button(text=translate('✏️ Số Khác'), callback_data=f'{prefix}:custom')
        buttons.adjust(3, 3)
        if allow_switch:
            buttons.row(
                InlineKeyboardButton(
                    text=translate('← Đổi Phương Thức'), callback_data='menu:topup'
                ),
                InlineKeyboardButton(text='← Menu', callback_data='menu:home'),
            )
        else:
            buttons.row(InlineKeyboardButton(text='← Menu', callback_data='menu:home'))

        if method == 'usdt_bep20':
            text = translate(
                '💎 <b>Nạp Tiền Qua USDT (BEP-20)</b>\n'
                '\n'
                'Chọn mệnh giá VND muốn nạp (tự động quy đổi sang USDT).\n'
                'Tỷ giá hiện tại: <b>1 USDT = {p0}</b>\n'
                'Tối thiểu: <b>10.000</b> · Tối đa: 10.000.000',
                p0=money(payment_configuration['usdt_vnd_rate']),
            )
        else:
            text = translate(
                '⚡ <b>Nạp Tiền Vào Ví</b>\n'
                '\n'
                'Chọn mệnh giá hoặc bấm Số Khác để nhập tay.\n'
                'Tối thiểu: <b>10.000</b> · Tối đa: 10.000.000'
            )
        await present(event, text + support_footer(self.configuration), buttons.as_markup())

    async def topup_choice(self, call: CallbackQuery, state: FSMContext):
        await state.clear()
        raw = callback_data(call)
        prefix, value = raw.split(':', 1)
        method = 'usdt_bep20' if prefix == 'topup_usdt' else 'bank'
        payment_configuration = await self.database.payment_settings(self.configuration)
        enabled = (
            payment_configuration['usdt_topups_enabled']
            if method == 'usdt_bep20'
            else payment_configuration['bank_topups_enabled']
        )
        if not enabled:
            await present(
                call,
                translate('⚡ <b>Nạp Tiền</b>\n\nNạp tiền chưa mở. Vui lòng quay lại sau.')
                + support_footer(self.configuration),
                back_menu(),
            )
            return
        if value == 'custom':
            await state.set_state(ShopStates.topup_amount)
            await state.update_data(topup_method=method)
            await present(
                call,
                translate(
                    '✏️ Gửi số tiền VND, ví dụ: <code>150000</code>.\n'
                    'Từ 10.000 đến 10.000.000. Dùng /cancel để hủy.'
                ),
                back_menu(),
            )
        else:
            amount = int(value)
            if amount not in TOPUP_AMOUNTS:
                raise ShopError(translate('Mệnh giá không hợp lệ.'))
            await self.create_topup(call, amount, method=method)

    async def topup_amount(self, message: Message, state: FSMContext):
        value = (message.text or '').strip()
        if not value.isascii() or not value.isdigit() or len(value) > 8:
            raise ShopError(translate('Nhập số tiền bằng chữ số, ví dụ: 150000.'))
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
        await self.database.schedule_message_deletion(
            message.chat.id, message.message_id, expires_at
        )

    async def create_topup(self, event, amount, method: str = 'bank'):
        payment_configuration = await self.database.payment_settings(self.configuration)
        if method == 'usdt_bep20':
            if not payment_configuration['usdt_topups_enabled']:
                raise ShopError(translate('Nạp tiền USDT BEP-20 chưa mở. Vui lòng quay lại sau.'))
            row = await self.database.create_topup(
                user_of(event).id,
                amount,
                method='usdt_bep20',
                exchange_rate=payment_configuration['usdt_vnd_rate'],
                wallet=payment_configuration['usdt_bep20_wallet'],
            )
            reference = row['reference']
            usdt_amount = row['usdt_amount']
            rate = row['exchange_rate'] or payment_configuration['usdt_vnd_rate']
            wallet = payment_configuration['usdt_bep20_wallet']
            remaining = row['expires_at'] - int(time.time())
            if remaining <= 0:
                raise ShopError(
                    translate('Yêu cầu nạp đã hết hạn. Vui lòng chọn số tiền để tạo mã mới.'),
                    'topup_expired',
                )
            image = await generate_usdt_qr(wallet)
            caption = translate(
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
                p4=escape(reference),
                p5=(remaining + 59) // 60,
            ) + support_footer(self.configuration)
            await self._send_topup_information(
                event,
                caption,
                row['expires_at'],
                BufferedInputFile(image, filename=f'usdt-{reference}.png'),
            )
            return

        if not payment_configuration['bank_topups_enabled']:
            raise ShopError(translate('Nạp tiền chưa mở. Vui lòng quay lại sau.'))
        bank_configuration = await self.database.bank_config(self.configuration)
        row = await self.database.create_topup(
            user_of(event).id,
            amount,
            method='bank',
            bank_account=bank_configuration.bank_account,
            bank_gateway=bank_configuration.pay2s_gateway or bank_configuration.bank_name,
        )
        reference = row['reference']
        image = None
        if bank_configuration.bank_account:
            try:
                image = await generate_bank_qr(
                    bank_configuration.bank_account,
                    bank_configuration.bank_owner,
                    bank_configuration.pay2s_gateway or bank_configuration.bank_name,
                    amount,
                    reference,
                )
            except PaymentQRError as error:
                raise ShopError(str(error), 'qr_unavailable', 503) from error
        remaining = row['expires_at'] - int(time.time())
        if remaining <= 0:
            raise ShopError(
                translate('Yêu cầu nạp đã hết hạn. Vui lòng chọn số tiền để tạo mã mới.'),
                'topup_expired',
            )
        bank_name = bank_configuration.bank_name
        if bank_name.strip().upper() == 'ACB':
            bank_name = 'ACB ( Ngân hàng Á Châu )'
        bank = (
            (
                translate(
                    '<b>Ngân Hàng:</b> <b>{p0}</b>\n<b>STK:</b> <code>{p1}</code>\n'
                    '<b>Chủ tài khoản:</b> <b>{p2}</b>\n',
                    p0=escape(bank_name),
                    p1=escape(bank_configuration.bank_account),
                    p2=escape(bank_configuration.bank_owner),
                )
            )
            if bank_configuration.bank_account
            else (
                translate(
                    'Liên hệ {p0} để nhận thông tin chuyển khoản.\n',
                    p0=support_link(self.configuration),
                )
            )
        )
        confirmation = (
            translate('Sau khi chuyển khoản, hệ thống sẽ tự cộng tiền vào ví trong vài giây.')
            if self.configuration.pay2s_webhook_enabled
            else translate('Sau khi chuyển khoản, tiền sẽ vào ví khi shop xác nhận.')
        )
        caption = (
            translate(
                '⚡️ <b>Yêu Cầu Nạp {p0}</b>\n'
                '\n'
                '{p1}<b>Số Tiền:</b> <b>{p2}</b>\n'
                '<b>Nội Dung:</b> <code>{p3}</code>\n'
                '\n'
                '⏰ Yêu cầu hết hạn sau {p4} phút.\n',
                p0=money(amount),
                p1=bank,
                p2=money(amount),
                p3=reference,
                p4=(remaining + 59) // 60,
            )
            + confirmation
        )
        if bank_configuration.bank_account:
            caption += support_footer(self.configuration)
        if image is not None:
            await self._send_topup_information(
                event,
                caption,
                row['expires_at'],
                BufferedInputFile(image, filename=f'nap-{reference}.png'),
            )
        else:
            await self._send_topup_information(event, caption, row['expires_at'])

    async def topup_history(self, call: CallbackQuery):
        page = int(callback_data(call).split(':')[1])
        rows = await self.database.topups(
            user_of(call).id, offset=page * PAGE_SIZE, limit=PAGE_SIZE + 1
        )
        status = {
            'pending': translate('Chờ thanh toán'),
            'approved': translate('Đã cộng ví'),
            'rejected': translate('Đã từ chối'),
            'expired': translate('Đã hết hạn'),
        }
        lines = [translate('⚡ <b>Lịch Sử Nạp Tiền</b>'), '']
        for topup in rows[:PAGE_SIZE]:
            lines.append(
                f'{topup["reference"]} · {money(topup["amount"])} · {status[topup["status"]]} · {date(topup["created_at"])}'
            )
        if not rows:
            lines.append(translate('Chưa có yêu cầu nạp tiền.'))
        navigation_buttons = []
        if page:
            navigation_buttons.append((translate('← Trước'), f'topups:{page - 1}'))
        if len(rows) > PAGE_SIZE:
            navigation_buttons.append((translate('Sau →'), f'topups:{page + 1}'))
        await present(
            call,
            '\n'.join(lines),
            keyboard(
                ([navigation_buttons] if navigation_buttons else [])
                + [[(translate('← Menu Chính'), 'menu:home')]]
            ),
        )
