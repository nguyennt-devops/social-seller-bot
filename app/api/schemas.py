from __future__ import annotations

from dataclasses import dataclass

from pydantic import BaseModel, ConfigDict, Field

from app.inventory.formats import DEFAULT_PRODUCT_FORMAT
from app.inventory.models import InventoryAccount


@dataclass(frozen=True)
class Principal:
    user_id: int
    key_hash: str


class ErrorDetail(BaseModel):
    code: str
    message: str


class ErrorResponse(BaseModel):
    error: ErrorDetail


class BalanceResponse(BaseModel):
    balance: int = Field(description='Số tiền có thể dùng để mua hàng (VND).')


class ProductResponse(BaseModel):
    id: int = Field(description='Mã sản phẩm.')
    name: str = Field(description='Tên sản phẩm.')
    price: int = Field(description='Giá mỗi tài khoản (VND).')
    stock: int = Field(description='Số lượng còn bán.')
    format: str = Field(description='Thứ tự thông tin trong file TXT.')
    product_type: str = Field(description='Loại sản phẩm.')


class ProductsResponse(BaseModel):
    items: list[ProductResponse]


class AdminProductResponse(ProductResponse):
    active: bool


class AdminProductCreate(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    description: str = Field(default='', max_length=1000)
    price: int = Field(ge=1, le=10_000_000)
    format: str = DEFAULT_PRODUCT_FORMAT
    product_type: str = Field(default='default', min_length=1, max_length=80)


class AdminProductUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=80)
    description: str | None = Field(default=None, max_length=1000)
    price: int | None = Field(default=None, ge=1, le=10_000_000)
    active: bool | None = None
    format: str | None = None
    product_type: str | None = Field(default=None, min_length=1, max_length=80)


class AdminInventoryLine(BaseModel):
    line: str = Field(min_length=1, max_length=40_000)


class AdminImportResponse(BaseModel):
    product_id: int
    added: int
    skipped: int


class StockResponse(BaseModel):
    product_id: int = Field(description='Mã sản phẩm.')
    stock: int = Field(description='Số lượng còn bán.')


class OrderSummaryResponse(BaseModel):
    order_id: str = Field(
        pattern=r'^ORD-[0-9]{8}-[A-Z0-9]{4}$', description='Mã đơn đã mua, ví dụ ORD-20260928-63AB.'
    )
    product_id: int = Field(description='Mã sản phẩm đã mua.')
    product_name: str = Field(description='Tên sản phẩm.')
    quantity: int = Field(description='Số lượng đã mua.')
    amount: int = Field(description='Số tiền đã thanh toán (VND).')


class EmailAccountResponse(BaseModel):
    model_config = ConfigDict(extra='forbid')

    email: str
    email_password: str
    refresh_token: str
    client_id: str
    email_recovery: str
    recovery_password: str | None


class OrderResponse(OrderSummaryResponse):
    format: str = Field(description='Thứ tự thông tin trong file TXT của đơn.')
    accounts: list[EmailAccountResponse | InventoryAccount] = Field(
        description='Loại chứa email trả 6 trường email; loại khác trả đủ 9 trường tài khoản.'
    )


class OrdersResponse(BaseModel):
    items: list[OrderSummaryResponse]
    has_more: bool = Field(description='Còn đơn ở trang tiếp theo.')
