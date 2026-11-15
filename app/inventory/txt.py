"""Read UTF-8, pipe-delimited stock using the product's delivery format."""

from app.errors import ShopError
from app.inventory.formats import DEFAULT_PRODUCT_FORMAT, ProductFormatError, format_fields
from app.inventory.models import InventoryAccount, InventoryError

MAX_TXT_BYTES = 2 * 1024 * 1024
MAX_IMPORT_ACCOUNTS = 5000


def parse_inventory(
    content: bytes, product_format: str = DEFAULT_PRODUCT_FORMAT
) -> list[InventoryAccount]:
    if len(content) > MAX_TXT_BYTES:
        raise ShopError('File TXT tối đa 2 MB.')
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

    result = []
    for number, line in enumerate(text.split('\n'), 1):
        line = line.removesuffix('\r')
        if not line.strip():
            continue
        values = line.split('|')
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
            result.append(InventoryAccount(**fields, recovery_password=recovery_password))
        except InventoryError as error:
            raise ShopError(f'Dòng {number}: {error}') from error
        if len(result) > MAX_IMPORT_ACCOUNTS:
            raise ShopError('Mỗi lần nhập tối đa 5.000 tài khoản.')
    if not result:
        raise ShopError('File không có tài khoản để nhập.')
    return result
