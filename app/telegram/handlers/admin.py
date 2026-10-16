from __future__ import annotations

import io
import logging
from html import escape

from aiogram.exceptions import TelegramAPIError
from aiogram.fsm.context import FSMContext
from aiogram.types import Message

from app.errors import ShopError
from app.i18n import tr, using_language
from app.inventory.txt import MAX_TXT_BYTES, parse_inventory
from app.telegram.context import HandlerGroup
from app.telegram.pages import send_page
from app.telegram.states import ShopStates
from app.telegram.ui import bot_of, money, text_of, user_of

log = logging.getLogger(__name__)


class AdminHandlers(HandlerGroup):
    """Product management, stock imports and payment reconciliation."""

    def require_admin(self, event):
        if user_of(event).id not in self.cfg.admin_ids:
            raise ShopError(tr('Chức năng chỉ dành cho quản trị viên.'))

    async def admin_help(self, message: Message):
        self.require_admin(message)
        await send_page(
            message,
            tr(
                '<b>Quản Trị Cửa Hàng</b>\n'
                '\n'
                '/addproduct Tên|Mô tả|Giá_VND\n'
                '/products — sản phẩm và tồn kho\n'
                '/import ID — nhập TXT\n'
                '/format ID Email|Password|... — định dạng TXT\n'
                '/price ID GIÁ — đổi giá\n'
                '/active ID 0 hoặc 1 — ẩn/hiện\n'
                '/pending — yêu cầu nạp chờ duyệt\n'
                '/approve ID — cộng ví sau đối soát\n'
                '/reject ID — từ chối\n'
                '/paymentissues — giao dịch Pay2S cần kiểm tra\n'
                '/cancel — hủy nhập liệu'
            ),
        )

    async def add_product(self, message: Message):
        self.require_admin(message)
        try:
            name, description, price = text_of(message).partition(' ')[2].split('|')
            price = int(price.strip())
        except ValueError:
            raise ShopError(tr('Dùng: /addproduct Tên|Mô tả|Giá_VND'))
        product_id = await self.db.add_product(name.strip(), description.strip(), price)
        await send_page(
            message,
            tr('✅ Đã tạo sản phẩm #{p0}. Nạp kho: /import {p1}', p0=product_id, p1=product_id),
        )

    async def admin_products(self, message: Message):
        self.require_admin(message)
        offset = 0
        while True:
            rows = await self.db.products(False, offset=offset, limit=20)
            if not rows:
                if not offset:
                    await send_page(message, tr('Chưa có sản phẩm. Dùng /addproduct để tạo.'))
                break
            await send_page(
                message,
                '\n'.join(
                    tr(
                        '#{p0} · {p1} · {p2} · tồn {p3} · {p4}',
                        p0=p['id'],
                        p1=escape(p['name']),
                        p2=money(p['price']),
                        p3=p['stock'],
                        p4=tr('Đang bán') if p['active'] else tr('Đang ẩn'),
                    )
                    for p in rows
                ),
            )
            offset += len(rows)

    async def set_format(self, message: Message):
        self.require_admin(message)
        try:
            _, product_id, value = text_of(message).split(maxsplit=2)
            product_id = int(product_id)
        except ValueError:
            raise ShopError(tr('Dùng: /format ID Email|Password|RefreshToken|ClientId'))
        await self.db.set_product(product_id, format=value)
        await send_page(message, tr('✅ Đã cập nhật format TXT cho sản phẩm.'))

    async def edit_product(self, message: Message):
        self.require_admin(message)
        try:
            cmd, product_id, value = text_of(message).split()
            product_id, value = int(product_id), int(value)
        except ValueError:
            raise ShopError(tr('Dùng: /price ID GIÁ hoặc /active ID 0 hoặc 1'))
        if cmd.split('@')[0] == '/price':
            await self.db.set_product(product_id, price=value)
        else:
            if value not in (0, 1):
                raise ShopError(tr('Trạng thái chỉ nhận 0 (ẩn) hoặc 1 (hiện).'))
            await self.db.set_product(product_id, active=value)
        await send_page(message, tr('✅ Đã cập nhật sản phẩm.'))

    async def import_start(self, message: Message, state: FSMContext):
        self.require_admin(message)
        try:
            product_id = int(text_of(message).split()[1])
        except (ValueError, IndexError):
            raise ShopError(tr('Dùng: /import PRODUCT_ID rồi gửi file TXT.'))
        product = await self.db.product(product_id)
        if not product:
            raise ShopError(tr('Không tìm thấy sản phẩm.'))
        await state.set_state(ShopStates.inventory)
        await state.set_data({'product_id': product_id, 'format': product['format']})
        await send_page(
            message,
            tr('Gửi file TXT UTF-8 theo format:\n<code>')
            + escape(product['format'])
            + tr(
                '</code>\n'
                'Mỗi tài khoản một dòng, không có tiêu đề. Giữ dấu | cho trường trống.\n'
                'Tối đa 2 MB / 5.000 dòng. Tài khoản trùng trong cùng sản phẩm sẽ được bỏ '
                'qua. /cancel để hủy.'
            ),
        )

    async def import_file(self, message: Message, state: FSMContext):
        self.require_admin(message)
        document = message.document
        if document is None or not (document.file_name or '').lower().endswith('.txt'):
            raise ShopError(tr('Vui lòng gửi file .txt để nhập kho.'))
        if (document.file_size or MAX_TXT_BYTES + 1) > MAX_TXT_BYTES:
            raise ShopError(tr('File quá lớn hoặc không xác định được kích thước. Tối đa 2 MB.'))
        data = await state.get_data()
        product = await self.db.product(data['product_id'])
        if not product:
            raise ShopError(tr('Không tìm thấy sản phẩm.'))
        if product['format'] != data['format']:
            raise ShopError(
                tr('Format sản phẩm đã thay đổi. Vui lòng dùng /import ID để nhập lại.')
            )
        content = io.BytesIO()
        await bot_of(message).download(document, destination=content)
        rows = parse_inventory(content.getvalue(), data['format'])
        added, skipped = await self.db.add_inventory(data['product_id'], rows)
        await state.clear()
        await send_page(
            message,
            tr(
                '✅ Sản phẩm #{p0}: thêm {p1}, bỏ qua {p2} mail trùng.',
                p0=data['product_id'],
                p1=added,
                p2=skipped,
            ),
        )

    async def pending(self, message: Message):
        self.require_admin(message)
        offset = 0
        while True:
            rows = await self.db.topups(pending_only=True, offset=offset, limit=20)
            if not rows:
                if not offset:
                    await send_page(message, tr('Không có yêu cầu nạp đang chờ.'))
                break
            await send_page(
                message,
                '\n'.join(
                    tr(
                        '{p0} · user {p1} · {p2}\n/approve {p3} hoặc /reject {p4}',
                        p0=r['reference'],
                        p1=r['user_id'],
                        p2=money(r['amount']),
                        p3=r['id'],
                        p4=r['id'],
                    )
                    for r in rows
                ),
            )
            offset += len(rows)

    async def process_topup(self, message: Message):
        self.require_admin(message)
        try:
            command, raw_id = text_of(message).split()
            topup_id = int(raw_id)
        except ValueError:
            raise ShopError(tr('Dùng: /approve ID hoặc /reject ID'))
        approve = command.split('@')[0] == '/approve'
        row = await self.db.process_topup(topup_id, user_of(message).id, approve)
        action = tr('đã được cộng ví') if approve else tr('đã bị từ chối')
        await send_page(message, tr('✅ Yêu cầu #{p0} {p1}.', p0=topup_id, p1=action))
        try:
            customer = await self.db.user(row['user_id'])
            with using_language(customer['language']):
                action = tr('đã được cộng ví') if approve else tr('đã bị từ chối')
                notification = await bot_of(message).send_message(
                    row['user_id'],
                    tr(
                        'Yêu cầu nạp {p0} ({p1}) {p2}.',
                        p0=row['reference'],
                        p1=money(row['amount']),
                        p2=action,
                    ),
                )
                await self.db.remember_ui_page(row['user_id'], notification.message_id)
        except TelegramAPIError:
            log.warning('Topup processed but customer notification failed; topup=%s', topup_id)

    async def payment_issues(self, message: Message):
        self.require_admin(message)
        rows = await self.db.payment_issues()
        reasons = {
            'ambiguous_reference': tr('Nhiều mã nạp'),
            'topup_not_found': tr('Không tìm thấy mã nạp'),
            'amount_mismatch': tr('Sai số tiền'),
            'topup_rejected': tr('Yêu cầu đã bị từ chối'),
            'topup_expired': tr('Yêu cầu đã hết hạn'),
        }
        if not rows:
            await send_page(message, tr('Không có giao dịch Pay2S cần kiểm tra.'))
            return
        await send_page(
            message,
            tr('⚡ <b>Giao Dịch Cần Kiểm Tra</b>\n\n')
            + '\n'.join(
                f'Pay2S {escape(row["external_id"])} · {money(row["amount"])} · {(escape(row["reference"]) if row["reference"] else tr("Không rõ mã nạp"))}\n'
                + reasons.get(row['reason'], tr('Cần kiểm tra'))
                for row in rows
            ),
        )
