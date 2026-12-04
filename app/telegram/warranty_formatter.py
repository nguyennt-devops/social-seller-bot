"""Format the Telegram caption for a replacement order."""

from html import escape

from app.core.i18n import translate
from app.telegram.keyboards import money


def warranty_caption(order) -> str:
    return translate(
        '🛡 <b>Đơn Bảo Hành!</b>\n\n'
        '🏷 <b>Mã Đơn Bảo Hành:</b> <code>{p0}</code>\n'
        '🧾 <b>Đơn Mua Gốc:</b> <code>{p1}</code>\n\n'
        '📦 <b>Sản Phẩm:</b> {p2}\n'
        '🔢 <b>Số Lượng: {p3}</b>\n\n'
        '📎 Mở file đính kèm để nhận tài khoản thay thế. '
        'Bạn có thể tải lại đơn trong /history.',
        p0=escape(order['order_id']),
        p1=escape(order['original_order_id']),
        p2=escape(order['product_name'][:200]),
        p3=money(order['quantity']),
    )
