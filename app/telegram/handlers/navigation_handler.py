from __future__ import annotations

from html import escape

from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from app.core.i18n import current_language, translate
from app.telegram.context import BotContext, HandlerGroup
from app.telegram.handlers.accounts_handler import AccountHandlers
from app.telegram.handlers.catalog_handler import CatalogHandlers
from app.telegram.handlers.orders_handler import OrderHandlers
from app.telegram.handlers.payments_handler import PaymentHandlers
from app.telegram.keyboards import (
    back_menu,
    callback_data,
    keyboard,
    main_menu,
    present,
    support_link,
    user_of,
)
from app.telegram.pagination import send_page


class NavigationHandlers(HandlerGroup):
    """Shared navigation, help screens and input cancellation."""

    def __init__(
        self,
        context: BotContext,
        accounts: AccountHandlers,
        catalog: CatalogHandlers,
        orders: OrderHandlers,
        payments: PaymentHandlers,
    ):
        super().__init__(context)
        self.accounts = accounts
        self.catalog = catalog
        self.orders = orders
        self.payments = payments

    async def navigation(self, call: CallbackQuery, state: FSMContext):
        action = callback_data(call).split(':')[1]
        actions = {
            'home': self.accounts.home,
            'products': self.catalog.catalog,
            'balance': self.accounts.balance,
            'topup': self.payments.topup_menu,
            'history': self.orders.history,
            'api': self.accounts.api_key,
            'language': self.language_menu,
        }
        if action in actions:
            await actions[action](call, state)
            return
        await state.clear()
        if action == 'guide':
            text = translate(
                '📚 <b>Cách Mua Hàng</b>\n'
                '\n'
                '1. Chọn Sản phẩm.\n'
                '2. Nhập số lượng muốn mua.\n'
                '3. Kiểm tra tổng tiền và xác nhận thanh toán.\n'
                '4. Nhận thông tin tài khoản trong chat.\n'
                '\n'
                'Bạn cần có đủ số dư trong ví để mua.\n'
                'Xem lại hàng đã mua tại Lịch sử mua.\n'
                '\n'
                'Hỗ trợ: {p0}',
                p0=support_link(self.configuration),
            )
        else:
            text = (
                translate('🛟 <b>Bảo Hành</b>\n\n')
                + escape(translate(self.configuration.warranty_text))
                + translate('\n\nHỗ trợ: {p0}', p0=support_link(self.configuration))
            )
        await present(call, text, back_menu())

    async def language_menu(self, event, state: FSMContext):
        await state.clear()
        await present(
            event,
            '🌐 Chọn ngôn ngữ / Choose language',
            keyboard(
                [
                    [('🇻🇳 Tiếng Việt', 'language:vi'), ('🇺🇸 English', 'language:en')],
                    [('← Menu / Back', 'menu:home')],
                ]
            ),
        )

    async def set_language(self, call: CallbackQuery, state: FSMContext):
        language = callback_data(call).split(':')[1]
        await self.database.set_language(user_of(call).id, language)
        current_language.set(language)
        await state.clear()
        await present(call, translate('Đã chọn Tiếng Việt.'), main_menu())

    async def cancel(self, message: Message, state: FSMContext):
        await state.clear()
        await send_page(
            message, translate('Đã hủy. Chọn mục bên dưới để tiếp tục.'), reply_markup=main_menu()
        )

    async def whoami(self, message: Message):
        await send_page(
            message,
            translate('Telegram user ID của bạn: <code>{p0}</code>', p0=user_of(message).id),
        )

    async def fallback(self, message: Message):
        if (message.text or '').lstrip().startswith('/'):
            await send_page(message, translate('Lệnh không tồn tại.'), reply_markup=main_menu())
            return
        await send_page(
            message,
            translate('Chọn chức năng trong menu hoặc /cancel để hủy nhập liệu.'),
            reply_markup=main_menu(),
        )
