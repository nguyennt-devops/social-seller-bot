from __future__ import annotations

from dataclasses import dataclass

from pydantic import BaseModel, ConfigDict, Field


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


class InventoryAccount(BaseModel):
    model_config = ConfigDict(extra='forbid')

    username: str | None = None
    password: str | None = None
    two_fa: str | None = None
    email: str | None = None
    email_password: str | None = None
    refresh_token: str | None = None
    client_id: str | None = None
    email_recovery: str | None = None
    recovery_password: str | None = None
    cookie: str | None = None


class OrderResponse(OrderSummaryResponse):
    format: str = Field(description='Thứ tự thông tin trong file TXT của đơn.')
    accounts: list[InventoryAccount] = Field(
        description='Danh sách tài khoản đã mua, chỉ gồm các trường có giá trị theo định dạng của sản phẩm.'
    )


class OrdersResponse(BaseModel):
    items: list[OrderSummaryResponse]
    has_more: bool = Field(description='Còn đơn ở trang tiếp theo.')
