"""Short shopping instructions with ready-to-use links for the customer."""

from html import escape
from typing import Any
from urllib.parse import urlencode

from app.core.config import Config
from app.core.i18n import translate


def code(value: str) -> str:
    return '<code>' + escape(value) + '</code>'


def block(value: str) -> str:
    return '<pre>' + escape(value) + '</pre>'


def telegram_guide(configuration: Config, products: list[dict[str, Any]], api_key: str) -> str:
    base = configuration.api_base_url.rstrip('/')
    product = next(
        (candidate_product for candidate_product in products if candidate_product['stock'] > 0),
        products[0] if products else None,
    )
    product_id = product['id'] if product else 1

    def link(action: str, **parameters: str | int) -> str:
        query = urlencode({'api_key': api_key, **parameters})
        return block(f'GET {base}/api/{action}?{query}')

    lines = [
        translate('📘 <b>Hướng Dẫn Mua Qua API</b>'),
        '',
        translate('Sao chép đường dẫn cần dùng vào công cụ của bạn. Key đã được điền sẵn.'),
        '',
        code('api_key')
        + translate(': mã riêng dùng để mua bằng số dư của bạn. Giữ riêng key này.'),
        code('product_id') + translate(': mã sản phẩm muốn mua.'),
        code('quantity') + translate(': số lượng muốn mua (1–100).'),
        code('order_id') + translate(': mã đơn hàng đã mua.'),
        '',
        translate('<b>1. Xem Số Dư</b>'),
        link('balance'),
        '',
        translate('<b>2. Xem Sản Phẩm</b>'),
        link('products'),
        '',
        translate('<b>3. Xem Số Lượng Còn Lại</b>'),
        link('stock', product_id=product_id),
        '',
        translate('<b>4. Mua Hàng</b>'),
        link('buy', product_id=product_id, quantity=1),
        '',
        translate('<b>5. Xem Các Đơn Đã Mua</b>'),
        link('orders'),
        '',
        translate('<b>6. Nhận Lại Hàng Đã Mua</b>'),
        link('order', order_id='ORD-20260928-63AB'),
    ]
    return '\n'.join(lines)


API_DESCRIPTION = """
## Cách mua hàng

1. Xem key của bạn trong mục **API mua hàng** trên Telegram.
2. Chọn sản phẩm và số lượng muốn mua.
3. Dùng đường dẫn mua hàng bên dưới trong công cụ của bạn.

```http
GET /api/buy?api_key=YOUR_API_KEY&product_id=7&quantity=1
```

Thay `YOUR_API_KEY` bằng key của bạn, `7` bằng mã sản phẩm và `1` bằng số lượng muốn mua.
Tiền được trừ từ ví trong bot. Mua thành công, bạn nhận mã đơn và thông tin tài khoản.

| Cần điền | Ý nghĩa |
| --- | --- |
| api_key | Key riêng của bạn, dùng để mua bằng số dư ví |
| product_id | Mã sản phẩm muốn mua |
| quantity | Số lượng muốn mua, từ 1 đến 100 |
| order_id | Mã đơn đã mua, dùng để nhận lại hàng |

Giữ riêng key của bạn. Mỗi lần mua là một đơn mới.
Nếu chưa nhận được kết quả, kiểm tra lịch sử trước khi mua lại.
Nhận lại hàng đã mua không mất thêm tiền.

Chọn chức năng bên dưới để xem đường dẫn và điền thông tin.
"""
