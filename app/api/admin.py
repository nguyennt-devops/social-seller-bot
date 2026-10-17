from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from fastapi.security import APIKeyHeader

from app.api.schemas import (
    AdminImportResponse,
    AdminInventoryLine,
    AdminProductCreate,
    AdminProductResponse,
    AdminProductUpdate,
)
from app.api_keys import hash_api_key, valid_api_key
from app.errors import ShopError
from app.inventory.txt import MAX_TXT_BYTES, parse_inventory
from app.storage.database import Database

admin_api_key = APIKeyHeader(
    name='X-Admin-API-Key',
    auto_error=False,
    description='API key của tài khoản admin, gửi qua header X-Admin-API-Key.',
)


def create_admin_router(database: Database) -> APIRouter:
    router = APIRouter(prefix='/api/admin', tags=['Admin'])

    async def authenticate_admin(api_key: str | None = Depends(admin_api_key)):
        if api_key is None or not valid_api_key(api_key):
            raise ShopError('Admin API key chưa đúng.', 'invalid_admin_api_key', 401)
        user = await database.api_user(hash_api_key(api_key))
        if user['role'] != 'admin':
            raise ShopError('API key không có quyền admin.', 'admin_forbidden', 403)
        return user

    async def product_response(product_id: int) -> AdminProductResponse:
        product = await database.product(product_id)
        if product is None:
            raise ShopError('Không tìm thấy sản phẩm.', 'product_not_found', 404)
        return AdminProductResponse(**dict(product))

    async def import_content(product_id: int, content: bytes) -> AdminImportResponse:
        product = await database.product(product_id)
        if product is None:
            raise ShopError('Không tìm thấy sản phẩm.', 'product_not_found', 404)
        rows = parse_inventory(content, product['format'])
        added, skipped = await database.add_inventory(product_id, rows)
        return AdminImportResponse(product_id=product_id, added=added, skipped=skipped)

    @router.post('/products', response_model=AdminProductResponse, status_code=201)
    async def add_product(payload: AdminProductCreate, _admin=Depends(authenticate_admin)):
        product_id = await database.add_product(
            payload.name,
            payload.description,
            payload.price,
            format=payload.format,
            product_type=payload.product_type,
        )
        return await product_response(product_id)

    @router.patch('/products/{product_id}', response_model=AdminProductResponse)
    async def update_product(
        product_id: int,
        payload: AdminProductUpdate,
        _admin=Depends(authenticate_admin),
    ):
        values = payload.model_dump(exclude_unset=True)
        if not values:
            raise ShopError('Cần gửi ít nhất một trường cần cập nhật.', 'empty_update', 422)
        if 'active' in values:
            values['active'] = int(values['active'])
        await database.set_product(product_id, **values)
        return await product_response(product_id)

    @router.post('/products/{product_id}/inventory/line', response_model=AdminImportResponse)
    async def import_line(
        product_id: int,
        payload: AdminInventoryLine,
        _admin=Depends(authenticate_admin),
    ):
        if '\n' in payload.line or '\r' in payload.line:
            raise ShopError('Một line không được chứa ký tự xuống dòng.', 'invalid_line', 422)
        return await import_content(product_id, (payload.line + '\n').encode('utf-8'))

    @router.post('/products/{product_id}/inventory/file', response_model=AdminImportResponse)
    async def import_file(
        product_id: int,
        request: Request,
        _admin=Depends(authenticate_admin),
    ):
        content_length = request.headers.get('content-length')
        if content_length and content_length.isdigit() and int(content_length) > MAX_TXT_BYTES:
            raise ShopError('File TXT tối đa 2 MB.', 'file_too_large', 422)
        content = await request.body()
        return await import_content(product_id, content)

    return router
