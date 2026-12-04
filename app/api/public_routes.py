from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, BackgroundTasks, Depends, Query
from fastapi.security import APIKeyQuery

from app.api.public_schemas import (
    BalanceResponse,
    ErrorResponse,
    InventoryAccount,
    OrderResponse,
    OrdersResponse,
    Principal,
    ProductsResponse,
    StockResponse,
)
from app.core.api_keys import hash_api_key, valid_api_key
from app.core.config import Config
from app.core.errors import ShopError
from app.core.order_limiter import OrderLimiter
from app.inventory.formats import format_fields
from app.storage.database import Database

api_key_query = APIKeyQuery(
    name='api_key',
    auto_error=False,
    description='Key riêng của bạn, xem trong mục API mua hàng của bot.',
)


def create_public_router(database: Database, configuration: Config) -> APIRouter:
    """Customer GET endpoints; every purchase still uses the same atomic database checkout."""
    router = APIRouter()
    limiter = OrderLimiter(database, configuration)

    async def authenticate(api_key: str | None = Depends(api_key_query)) -> Principal:
        if api_key is None or not valid_api_key(api_key):
            raise ShopError(
                'Key chưa đúng. Vui lòng sao chép lại key trong bot.', 'invalid_api_key', 401
            )
        key_hash = hash_api_key(api_key)
        user = await database.api_user(key_hash)
        return Principal(user['user_id'], key_hash)

    async def order_operation(principal: Principal = Depends(authenticate)):
        async with limiter.operation(principal.user_id):
            yield principal

    async def order_response(
        order_id: int | str, principal: Principal, background: BackgroundTasks
    ):
        row, accounts = await database.order(order_id, principal.user_id)
        selected_fields = format_fields(row['format'])
        account_payload = [
            InventoryAccount(
                **{
                    field: account[field]
                    for field in selected_fields
                    if account[field] not in (None, '')
                }
            )
            for account in accounts
        ]
        payload = OrderResponse(
            order_id=row['order_id'],
            product_id=row['product_id'],
            product_name=row['product_name'],
            quantity=row['quantity'],
            amount=row['amount'],
            format=row['format'],
            accounts=account_payload,
        )
        background.add_task(database.mark_delivered, row['id'])
        return payload

    @router.get(
        '/api/balance',
        response_model=BalanceResponse,
        tags=['1. Số dư'],
        summary='Xem số dư',
        description='Số tiền bạn có thể dùng để mua hàng.',
    )
    async def balance(principal: Principal = Depends(authenticate)):
        user = await database.api_user(principal.key_hash)
        return {'balance': user['balance']}

    @router.get(
        '/api/products',
        response_model=ProductsResponse,
        tags=['2. Sản phẩm'],
        summary='Xem sản phẩm',
        description='Xem toàn bộ sản phẩm đang bán, giá và số lượng còn lại.',
    )
    async def products(principal: Principal = Depends(authenticate)):
        # SQLite LIMIT -1 returns the complete active catalog.
        rows = await database.products(limit=-1)
        return {
            'items': [
                {
                    field_name: row[field_name]
                    for field_name in ('id', 'name', 'price', 'stock', 'format', 'product_type')
                }
                for row in rows
            ]
        }

    @router.get(
        '/api/stock',
        response_model=StockResponse,
        tags=['2. Sản phẩm'],
        summary='Xem số lượng còn lại',
    )
    async def stock(
        product_id: Annotated[int, Query(gt=0, description='Mã sản phẩm muốn xem.')],
        principal: Principal = Depends(authenticate),
    ):
        product = await database.product(product_id)
        if product is None or not product['active']:
            raise ShopError('Sản phẩm không tồn tại hoặc ngừng bán.', 'product_not_found', 404)
        return {'product_id': product['id'], 'stock': product['stock']}

    @router.get(
        '/api/buy',
        response_model=OrderResponse,
        response_model_exclude_none=True,
        tags=['3. Mua hàng'],
        summary='Mua hàng',
        description='Chọn mã sản phẩm và số lượng. Thanh toán bằng số dư ví, nhận mã đơn cùng thông tin tài khoản.',
        responses={
            401: {'model': ErrorResponse, 'description': 'API key thiếu hoặc không hợp lệ'},
            402: {'model': ErrorResponse, 'description': 'Ví không đủ tiền'},
            404: {'model': ErrorResponse, 'description': 'Sản phẩm không tồn tại/ngừng bán'},
            409: {
                'model': ErrorResponse,
                'description': 'Hết hàng, vượt giá tối đa hoặc đang xử lý đơn khác',
            },
            503: {'model': ErrorResponse, 'description': 'Server đang bận xử lý đơn hàng'},
        },
    )
    async def purchase(
        background: BackgroundTasks,
        product_id: Annotated[int, Query(gt=0, description='Mã sản phẩm muốn mua.')],
        quantity: Annotated[
            int, Query(ge=1, le=100, description='Số lượng muốn mua, từ 1 đến 100.')
        ],
        max_unit_price: Annotated[
            int | None,
            Query(
                ge=1,
                description='Chỉ mua khi giá mỗi tài khoản không vượt số tiền này (VND). Có thể bỏ trống.',
            ),
        ] = None,
        principal: Principal = Depends(order_operation),
    ):
        order = await database.api_checkout(
            principal.key_hash, product_id, quantity, max_unit_price
        )
        return await order_response(order['id'], principal, background)

    @router.get(
        '/api/orders',
        response_model=OrdersResponse,
        tags=['4. Đơn đã mua'],
        summary='Xem lịch sử mua',
        description='Xem các đơn bạn đã mua và mã đơn để nhận lại hàng.',
    )
    async def orders(
        offset: Annotated[int, Query(ge=0, description='Bỏ qua số đơn này khi xem danh sách.')] = 0,
        limit: Annotated[int, Query(ge=1, le=100, description='Số đơn muốn xem, tối đa 100.')] = 20,
        principal: Principal = Depends(authenticate),
    ):
        rows = await database.history(principal.user_id, offset=offset, limit=limit + 1)
        return {
            'has_more': len(rows) > limit,
            'items': [
                {
                    field_name: row[field_name]
                    for field_name in (
                        'order_id',
                        'product_id',
                        'product_name',
                        'quantity',
                        'amount',
                    )
                }
                for row in rows[:limit]
            ],
        }

    @router.get(
        '/api/order',
        response_model=OrderResponse,
        response_model_exclude_none=True,
        tags=['4. Đơn đã mua'],
        summary='Nhận lại hàng đã mua',
        description='Nhập mã đơn của bạn để nhận lại tài khoản. Không mất thêm tiền.',
    )
    async def order(
        background: BackgroundTasks,
        order_id: Annotated[
            str,
            Query(
                min_length=1, max_length=64, description='Mã đơn đã mua, ví dụ ORD-20260928-63AB.'
            ),
        ],
        principal: Principal = Depends(order_operation),
    ):
        return await order_response(order_id, principal, background)

    return router
