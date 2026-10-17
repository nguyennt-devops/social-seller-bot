from __future__ import annotations

import io
import logging
from html import escape

from aiogram.exceptions import TelegramAPIError
from aiogram.fsm.context import FSMContext
from aiogram.types import Message

from app.errors import ShopError
from app.i18n import tr, using_language
from app.inventory.formats import DEFAULT_PRODUCT_FORMAT
from app.inventory.txt import MAX_TXT_BYTES, parse_inventory
from app.telegram.context import HandlerGroup
from app.telegram.pages import send_page
from app.telegram.states import ShopStates
from app.telegram.ui import bot_of, money, text_of, user_of

log = logging.getLogger(__name__)


class AdminHandlers(HandlerGroup):
    """Product management, stock imports and payment reconciliation."""

    async def require_admin(self, event):
        user_id = user_of(event).id
        account = await self.db.user(user_id)
        if user_id not in self.cfg.admin_ids and (account is None or account['role'] != 'admin'):
            raise ShopError(tr('Lệnh không tồn tại.'))

    async def admin_help(self, message: Message):
        await self.require_admin(message)
        await send_page(
            message,
            tr(
                '<b>Quản Trị Cửa Hàng</b>\n'
                '\n'
                '/addproduct_admin Tên|Mô tả|Giá_VND|ProductType\n'
                '/addproduct_admin Tên|Email|Password|...|Giá_VND|ProductType\n'
                '/products_admin — sản phẩm và tồn kho\n'
                '/import_admin ID — nhập TXT\n'
                '/format_admin ID Email|Password|... — định dạng TXT\n'
                '/type_admin ID ProductType — loại sản phẩm\n'
                '/price_admin ID GIÁ — đổi giá\n'
                '/active_admin ID 0 hoặc 1 — ẩn/hiện\n'
                '/pending_admin — yêu cầu nạp chờ duyệt\n'
                '/approve_admin ID — cộng ví sau đối soát\n'
                '/reject_admin ID — từ chối\n'
                '/paymentissues_admin — giao dịch Pay2S cần kiểm tra\n'
                '/cancel — hủy nhập liệu'
            ),
        )

    async def add_product(self, message: Message):
        await self.require_admin(message)
        try:
            parts = text_of(message).partition(' ')[2].split('|')
            format_value = None
            if len(parts) in (3, 4):
                name, description, price = parts[:3]
                product_type = parts[3].strip() if len(parts) == 4 else 'default'
            elif len(parts) >= 5:
                name = parts[0]
                description = ''
                format_value = '|'.join(parts[1:-2])
                price = parts[-2]
                product_type = parts[-1].strip()
                if not format_value or not product_type:
                    raise ValueError
            else:
                raise ValueError
            price = int(price.strip())
        except ValueError:
            raise ShopError(
                tr(
                    'Dùng: /addproduct_admin Tên|Mô tả|Giá_VND|ProductType '
                    'hoặc /addproduct_admin Tên|Email|Password|...|Giá_VND|ProductType'
                )
            )
        product_id = await self.db.add_product(
            name.strip(),
            description.strip(),
            price,
            format=format_value or DEFAULT_PRODUCT_FORMAT,
            product_type=product_type,
        )
        await send_page(
            message,
            tr(
                '✅ Đã tạo sản phẩm #{p0}. Nạp kho: /import_admin {p1}',
                p0=product_id,
                p1=product_id,
            ),
        )

    async def admin_products(self, message: Message):
        await self.require_admin(message)
        offset = 0
        while True:
            rows = await self.db.products(False, offset=offset, limit=20)
            if not rows:
                if not offset:
                    await send_page(message, tr('Chưa có sản phẩm. Dùng /addproduct_admin để tạo.'))
                break
            name_width, type_width = 26, 20
            header = (
                f'{"ID":>4}  {"Tên sản phẩm":<{name_width}}  '
                f'{"Product Type":<{type_width}}  {"Giá":>10}  {"Tồn":>5}  Trạng thái'
            )
            separator = '-' * len(header)
            table_rows = [header, separator]
            for product in rows:
                name = (
                    escape(product['name'][: name_width - 1] + '…')
                    if len(product['name']) > name_width
                    else escape(product['name'])
                )
                product_type = product['product_type'] or 'default'
                product_type = (
                    escape(product_type[: type_width - 1] + '…')
                    if len(product_type) > type_width
                    else escape(product_type)
                )
                status = 'Đang bán' if product['active'] else 'Đang ẩn'
                table_rows.append(
                    f'{product["id"]:>4}  {name:<{name_width}}  {product_type:<{type_width}}  '
                    f'{money(product["price"]):>10}  {product["stock"]:>5}  {status}'
                )
            await send_page(message, '<pre>' + '\n'.join(table_rows) + '</pre>')
            offset += len(rows)

    async def set_format(self, message: Message):
        await self.require_admin(message)
        try:
            _, product_id, value = text_of(message).split(maxsplit=2)
            product_id = int(product_id)
        except ValueError:
            raise ShopError(tr('Dùng: /format_admin ID Email|Password|RefreshToken|ClientId'))
        await self.db.set_product(product_id, format=value)
        await send_page(message, tr('✅ Đã cập nhật format TXT cho sản phẩm.'))

    async def set_product_type(self, message: Message):
        await self.require_admin(message)
        try:
            _, product_id, product_type = text_of(message).split(maxsplit=2)
            product_id = int(product_id)
        except ValueError:
            raise ShopError('Dùng: /type_admin ID ProductType')
        await self.db.set_product(product_id, product_type=product_type.strip())
        await send_page(message, '✅ Đã cập nhật product type cho sản phẩm.')

    async def edit_product(self, message: Message):
        await self.require_admin(message)
        try:
            cmd, product_id, value = text_of(message).split()
            product_id, value = int(product_id), int(value)
        except ValueError:
            raise ShopError(tr('Dùng: /price_admin ID GIÁ hoặc /active_admin ID 0 hoặc 1'))
        if cmd.split('@')[0] == '/price_admin':
            await self.db.set_product(product_id, price=value)
        else:
            if value not in (0, 1):
                raise ShopError(tr('Trạng thái chỉ nhận 0 (ẩn) hoặc 1 (hiện).'))
            await self.db.set_product(product_id, active=value)
        await send_page(message, tr('✅ Đã cập nhật sản phẩm.'))

    async def import_start(self, message: Message, state: FSMContext):
        await self.require_admin(message)
        try:
            product_id = int(text_of(message).split()[1])
        except (ValueError, IndexError):
            raise ShopError(tr('Dùng: /import_admin PRODUCT_ID rồi gửi file TXT.'))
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
        await self.require_admin(message)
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
                tr('Format sản phẩm đã thay đổi. Vui lòng dùng /import_admin ID để nhập lại.')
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
        await self.require_admin(message)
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
                        '{p0} · user {p1} · {p2}\n/approve_admin {p3} hoặc /reject_admin {p4}',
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
        await self.require_admin(message)
        try:
            command, raw_id = text_of(message).split()
            topup_id = int(raw_id)
        except ValueError:
            raise ShopError(tr('Dùng: /approve_admin ID hoặc /reject_admin ID'))
        approve = command.split('@')[0] == '/approve_admin'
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
        await self.require_admin(message)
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
