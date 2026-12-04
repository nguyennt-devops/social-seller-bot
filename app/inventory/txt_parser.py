"""Read UTF-8, pipe-delimited stock using the product's delivery format."""

from collections.abc import Iterator
from io import StringIO

from app.core.errors import ShopError
from app.inventory.formats import DEFAULT_PRODUCT_FORMAT, ProductFormatError, format_fields
from app.inventory.models import InventoryAccount, InventoryError


def parse_inventory(
    content: bytes | bytearray, product_format: str = DEFAULT_PRODUCT_FORMAT
) -> list[InventoryAccount]:
    return list(iter_inventory(content, product_format))


def iter_inventory(
    content: bytes | bytearray, product_format: str = DEFAULT_PRODUCT_FORMAT
) -> Iterator[InventoryAccount]:
    try:
        text = content.decode('utf-8-sig')
    except UnicodeDecodeError as error:
        raise ShopError('File TXT phải được lưu bằng UTF-8.') from error
    try:
        selected = format_fields(product_format)
    except ProductFormatError as error:
        raise ShopError(str(error)) from error
    if not {'username', 'email'}.intersection(selected):
        raise ShopError('Format nhập kho cần có Username hoặc Email để nhận diện tài khoản.')

    has_accounts = False
    for number, line in enumerate(StringIO(text), 1):
        line = line.removesuffix('\n').removesuffix('\r')
        if not line.strip():
            continue
        values = line.split('|', len(selected))
        if len(values) != len(selected):
            raise ShopError(
                f'Dòng {number}: cần đủ {len(selected)} trường theo format sản phẩm, '
                'cách nhau bằng dấu |. Giữ dấu | cho trường trống.'
            )
        # TXT deliveries have no header; do not accidentally import field names as stock.
        try:
            is_header = format_fields(line) == selected
        except ProductFormatError:
            is_header = False
        if is_header:
            raise ShopError(
                f'Dòng {number}: file TXT không cần dòng tiêu đề. Chỉ gửi dữ liệu tài khoản.'
            )
        fields = dict(zip(selected, values))
        recovery_password = fields.pop('recovery_password', '') or None
        try:
            account = InventoryAccount(**fields, recovery_password=recovery_password)
        except InventoryError as error:
            raise ShopError(f'Dòng {number}: {error}') from error
        has_accounts = True
        yield account
    if not has_accounts:
        raise ShopError('File không có tài khoản để nhập.')
