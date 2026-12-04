"""Admin web API. Every request authenticates a key and rechecks ADMIN_IDS."""

from __future__ import annotations

import logging
import secrets
import time
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Literal
from urllib.parse import quote

from fastapi import APIRouter, BackgroundTasks, Depends, Header, Query, Request, Response
from fastapi.responses import FileResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from app.api.admin_schemas import (
    BalanceAdjustment,
    BankSettingsUpdate,
    DeleteInventoryKeysRequest,
    ExportInventoryRequest,
    IssueResolution,
    NewProduct,
    PaymentSettingsUpdate,
    ProductChanges,
    TopupDecision,
    WarrantyRequest,
)
from app.api.announcement_routes import register_announcement_routes
from app.api.warranty_routes import deliver_warranty, warranty_bot
from app.core.api_keys import hash_api_key, valid_api_key
from app.core.config import Config
from app.core.errors import ShopError
from app.inventory.txt_parser import iter_inventory
from app.payments.usdt_rate import UsdtRateError, fetch_binance_p2p_usdt_rate
from app.payments.usdt_watcher import valid_bep20_address
from app.storage.admin_orders_repo import list_orders
from app.storage.customers_repo import (
    CustomerSegment,
    adjust_customer_balance,
    customer_detail,
    list_customers,
)
from app.storage.database import Database
from app.storage.overview_repo import load_overview
from app.storage.reconciliation_repo import preview_target, resolve_issue
from app.storage.revenue_repo import RevenuePeriod
from app.storage.transactions_repo import transactions

DecisionNotifier = Callable[[int, int, str, bool], Awaitable[None]]
logger = logging.getLogger(__name__)
ASSETS = Path(__file__).resolve().parents[1] / 'web' / 'dist'
SESSION_PATH = '/api/admin'
SESSION_TTL = 30 * 24 * 60 * 60


def check_browser_origin(request: Request):
    origin = request.headers.get('origin')
    if (origin and origin.rstrip('/') != str(request.base_url).rstrip('/')) or request.headers.get(
        'sec-fetch-site'
    ) == 'cross-site':
        raise ShopError('Nguồn yêu cầu không hợp lệ.', 'invalid_origin', 403)


def check_cookie_write(request: Request):
    check_browser_origin(request)
    if request.headers.get('X-Bot-Manager-Request') != '1':
        raise ShopError('Yêu cầu quản trị không hợp lệ.', 'invalid_csrf', 403)


def create_admin_router(
    configuration: Config, database: Database, notify_decision: DecisionNotifier | None = None
) -> APIRouter:
    # Keep customer-facing Swagger focused on the purchasing API.
    router = APIRouter(include_in_schema=False)
    bearer = HTTPBearer(auto_error=False)
    session_cookie = configuration.admin_session_cookie

    async def key_identity(
        credentials: HTTPAuthorizationCredentials | None = Depends(bearer),
    ) -> tuple[int, str]:
        if credentials is None or not valid_api_key(credentials.credentials):
            raise ShopError('Vui lòng đăng nhập bằng key quản trị.', 'invalid_api_key', 401)
        key_hash = hash_api_key(credentials.credentials)
        user = await database.api_user(key_hash)
        if user['user_id'] not in configuration.admin_ids:
            raise ShopError('Tài khoản không có quyền quản trị.', 'admin_required', 403)
        return user['user_id'], key_hash

    async def authenticate(
        request: Request, credentials: HTTPAuthorizationCredentials | None = Depends(bearer)
    ) -> int:
        if request.headers.get('authorization') is not None:
            return (await key_identity(credentials))[0]
        token = request.cookies.get(session_cookie, '')
        if not token:
            raise ShopError('Vui lòng đăng nhập bằng key quản trị.', 'invalid_api_key', 401)
        if request.method not in ('GET', 'HEAD', 'OPTIONS'):
            check_cookie_write(request)
        user_id = await database.admin_session_user(hash_api_key(token))
        if user_id not in configuration.admin_ids:
            raise ShopError('Tài khoản không có quyền quản trị.', 'admin_required', 403)
        return user_id

    @router.get('/admin')
    @router.get('/admin/')
    @router.get('/admin/overview')
    @router.get('/admin/products')
    @router.get('/admin/inventory')
    @router.get('/admin/orders')
    @router.get('/admin/customers')
    @router.get('/admin/transactions')
    @router.get('/admin/settings')
    @router.get('/admin/announcements')
    async def index():
        if not (ASSETS / 'index.html').is_file():
            raise ShopError(
                'Frontend chưa được build. Chạy npm ci và npm run build trong app/web.',
                'frontend_not_built',
                503,
            )
        return FileResponse(ASSETS / 'index.html')

    @router.post('/api/admin/auth/verify')
    async def verify_admin(
        request: Request, response: Response, identity: tuple[int, str] = Depends(key_identity)
    ):
        check_browser_origin(request)
        admin_id, key_hash = identity
        token = secrets.token_urlsafe(32)
        previous = request.cookies.get(session_cookie)
        await database.create_admin_session(
            hash_api_key(token),
            admin_id,
            key_hash,
            int(time.time()) + SESSION_TTL,
            hash_api_key(previous) if previous else None,
        )
        response.set_cookie(
            session_cookie,
            token,
            max_age=SESSION_TTL,
            httponly=True,
            secure=configuration.is_production or request.url.scheme == 'https',
            samesite='strict',
            path=SESSION_PATH,
        )
        return {'verified': True, 'role': 'admin', 'admin_id': admin_id}

    @router.get('/api/admin/auth/session')
    async def current_session(admin_id: int = Depends(authenticate)):
        return {'verified': True, 'role': 'admin', 'admin_id': admin_id}

    @router.post('/api/admin/auth/logout', status_code=204)
    async def logout(request: Request):
        check_cookie_write(request)
        token = request.cookies.get(session_cookie)
        if token:
            await database.delete_admin_session(hash_api_key(token))
        response = Response(status_code=204)
        response.delete_cookie(
            session_cookie,
            path=SESSION_PATH,
            httponly=True,
            secure=configuration.is_production or request.url.scheme == 'https',
            samesite='strict',
        )
        return response

    @router.get('/api/admin/overview')
    async def overview(
        period: RevenuePeriod = Query(default='7days'), admin_id: int = Depends(authenticate)
    ):
        overview_data = await load_overview(database, period, int(time.time()))
        payment_configuration = await database.payment_settings(configuration)
        return {
            'admin_id': admin_id,
            'shop_name': configuration.shop_name,
            'stats': overview_data['stats'],
            'daily': [
                {'day': point['key'], 'revenue': point['revenue'], 'orders': point['orders']}
                for point in overview_data['daily_chart']['points']
            ],
            'chart': overview_data['chart'],
            'settings': {
                'environment': configuration.application_environment,
                'api_base_url': configuration.api_base_url,
                'pay2s_enabled': configuration.pay2s_webhook_enabled,
                'manual_topups_enabled': configuration.manual_topups_enabled,
                **{
                    key: payment_configuration[key]
                    for key in (
                        'bank_name',
                        'bank_account',
                        'bank_owner',
                        'pay2s_gateway',
                        'bank_topups_enabled',
                    )
                },
                'usdt_bep20_enabled': payment_configuration['usdt_bep20_enabled'],
                'usdt_bep20_wallet': payment_configuration['usdt_bep20_wallet'],
                'usdt_vnd_rate': payment_configuration['usdt_vnd_rate'],
                'max_concurrent_orders': configuration.max_concurrent_orders,
                'order_max_export_mb': configuration.order_max_export_mb,
                'inventory_import_max_mb': await database.inventory_import_max_mb(),
            },
        }

    @router.patch('/api/admin/settings/bank')
    async def update_bank_settings(body: BankSettingsUpdate, admin_id: int = Depends(authenticate)):
        if body.bank_topups_enabled and not all(
            (
                body.bank_name,
                body.bank_account,
                body.bank_owner,
                body.pay2s_gateway,
            )
        ):
            raise ShopError(
                'Vui lòng điền đầy đủ ngân hàng, số tài khoản, chủ tài khoản và mã ngân hàng.',
                'bank_details_required',
                422,
            )
        updates = body.model_dump()
        updates['pay2s_gateway'] = body.pay2s_gateway.upper()
        updates['bank_topups_enabled'] = 'true' if body.bank_topups_enabled else 'false'
        await database.set_bank_settings(updates, await database.payment_settings(configuration))
        return await database.payment_settings(configuration)

    @router.patch('/api/admin/settings')
    async def update_settings(body: PaymentSettingsUpdate, admin_id: int = Depends(authenticate)):
        wallet = body.usdt_bep20_wallet.strip().lower()
        if wallet and not valid_bep20_address(wallet):
            raise ShopError(
                'Địa chỉ ví BEP-20 phải bắt đầu bằng 0x và gồm 40 ký tự hex.',
                'invalid_wallet_address',
                422,
            )
        if body.usdt_bep20_enabled and not wallet:
            raise ShopError(
                'Vui lòng nhập địa chỉ ví nhận BEP-20 trước khi bật nạp USDT.',
                'wallet_required',
                422,
            )
        await database.set_settings(
            {
                'usdt_vnd_rate': str(body.usdt_vnd_rate),
                'usdt_bep20_wallet': wallet,
                'usdt_bep20_enabled': 'true' if body.usdt_bep20_enabled else 'false',
            }
        )
        return await database.payment_settings(configuration)

    @router.post('/api/admin/settings/usdt-rate/sync')
    async def sync_usdt_rate(admin_id: int = Depends(authenticate)):
        try:
            rate, prices = await fetch_binance_p2p_usdt_rate()
        except UsdtRateError as error:
            raise ShopError(
                'Không thể lấy tỷ giá USDT từ Binance P2P lúc này.',
                'usdt_rate_unavailable',
                503,
            ) from error
        await database.set_settings({'usdt_vnd_rate': str(rate)})
        return {'rate': rate, 'prices': prices, 'source': 'binance_p2p'}

    def product_response(row):
        product = dict(row)
        product.pop('cookie', None)
        return product

    @router.get('/api/admin/products')
    async def products(admin_id: int = Depends(authenticate)):
        return {
            'items': [product_response(row) for row in await database.products(False, limit=-1)]
        }

    @router.post('/api/admin/products', status_code=201)
    async def create_product(body: NewProduct, admin_id: int = Depends(authenticate)):
        product_id = await database.add_product(**body.model_dump())
        return product_response(await database.product(product_id))

    @router.patch('/api/admin/products/{product_id}')
    async def update_product(
        product_id: int, body: ProductChanges, admin_id: int = Depends(authenticate)
    ):
        await database.set_product(product_id, **body.model_dump(exclude_unset=True))
        return product_response(await database.product(product_id))

    @router.delete('/api/admin/products/{product_id}', status_code=204)
    async def delete_product(product_id: int, admin_id: int = Depends(authenticate)):
        await database.delete_product(product_id)
        return Response(status_code=204)

    @router.post('/api/admin/products/{product_id}/inventory')
    async def import_inventory(
        product_id: int,
        request: Request,
        product_format: str = Header(alias='X-Product-Format'),
        notify: Literal['auto', 'always', 'never'] = 'auto',
        admin_id: int = Depends(authenticate),
    ):
        max_mb = await database.inventory_import_max_mb()
        max_bytes = max_mb * 1024 * 1024
        content = bytearray()
        async for chunk in request.stream():
            if len(content) + len(chunk) > max_bytes:
                raise ShopError(f'File TXT tối đa {max_mb} MB.', 'file_too_large', 413)
            content.extend(chunk)
        added, skipped = await database.add_inventory(
            product_id,
            iter_inventory(content, product_format),
            expected_format=product_format,
            announce_restock={'auto': None, 'always': True, 'never': False}[notify],
        )
        return {'added': added, 'skipped': skipped}

    def _inventory_download_response(
        product_id: int, product_name: str, body: bytes, count: int
    ) -> Response:
        ascii_name = f'kho-{product_id}.txt'
        utf8_name = quote(f'{product_name}-chua-ban.txt', safe='')
        return Response(
            content=body,
            media_type='text/plain; charset=utf-8',
            headers={
                'Content-Disposition': (
                    f'attachment; filename="{ascii_name}"; filename*=UTF-8\'\'{utf8_name}'
                ),
                'X-Exported-Count': str(count),
            },
        )

    @router.get('/api/admin/products/{product_id}/inventory')
    async def export_inventory(product_id: int, admin_id: int = Depends(authenticate)):
        product, body, count = await database.export_unsold_accounts(product_id)
        return _inventory_download_response(product_id, product['name'], body, count)

    @router.post('/api/admin/products/{product_id}/inventory/export')
    async def export_inventory_custom(
        product_id: int,
        body_request: ExportInventoryRequest,
        admin_id: int = Depends(authenticate),
    ):
        product, body, count = await database.export_unsold_accounts(
            product_id,
            quantity=body_request.quantity,
            remove=body_request.remove,
        )
        return _inventory_download_response(product_id, product['name'], body, count)

    @router.delete('/api/admin/products/{product_id}/inventory')
    async def clear_inventory(product_id: int, admin_id: int = Depends(authenticate)):
        return {'deleted': await database.clear_unsold_accounts(product_id)}

    @router.post('/api/admin/products/{product_id}/inventory/delete')
    async def delete_inventory_by_keys(
        product_id: int,
        body: DeleteInventoryKeysRequest,
        admin_id: int = Depends(authenticate),
    ):
        return await database.delete_unsold_by_keys(product_id, body.keys)

    @router.get('/api/admin/topups')
    async def topups(
        offset: int = Query(default=0, ge=0),
        limit: int = Query(default=20, ge=1, le=100),
        admin_id: int = Depends(authenticate),
    ):
        rows = await database.topups(pending_only=True, offset=offset, limit=limit + 1)
        return {'items': [dict(row) for row in rows[:limit]], 'has_more': len(rows) > limit}

    async def notify(row, approve: bool):
        if notify_decision:
            try:
                await notify_decision(row['user_id'], row['amount'], row['reference'], approve)
            except Exception:
                logger.warning(
                    'Admin topup saved; Telegram notification failed; topup=%s', row['id']
                )

    @router.post('/api/admin/topups/{topup_id}/decision')
    async def decide_topup(
        topup_id: int,
        body: TopupDecision,
        background: BackgroundTasks,
        admin_id: int = Depends(authenticate),
    ):
        row = await database.process_topup(topup_id, admin_id, body.approve)
        background.add_task(notify, row, body.approve)
        return {'id': topup_id, 'status': 'approved' if body.approve else 'rejected'}

    @router.get('/api/admin/orders')
    async def orders(
        status: Literal['all', 'delivered', 'undelivered'] = 'all',
        query: str = Query(default='', max_length=100, alias='q'),
        offset: int = Query(default=0, ge=0),
        limit: int = Query(default=20, ge=1, le=200),
        admin_id: int = Depends(authenticate),
    ):
        return await list_orders(database, status=status, query=query, offset=offset, limit=limit)

    @router.post('/api/admin/orders/{order_id}/warranty')
    async def create_warranty(
        order_id: str,
        body: WarrantyRequest,
        request: Request,
        admin_id: int = Depends(authenticate),
    ):
        bot = warranty_bot(request, configuration)
        code = await database.create_warranty_order(
            order_id, body.quantity, str(body.request_id), admin_id
        )
        return await deliver_warranty(database, configuration, bot, code)

    @router.post('/api/admin/orders/{order_id}/warranty/retry')
    async def retry_warranty(
        order_id: str, request: Request, admin_id: int = Depends(authenticate)
    ):
        return await deliver_warranty(
            database, configuration, warranty_bot(request, configuration), order_id
        )

    @router.get('/api/admin/transactions')
    async def all_transactions(
        status: Literal['all', 'success', 'review', 'expired', 'pending', 'closed'] = 'all',
        query: str = Query(default='', max_length=100, alias='q'),
        offset: int = Query(default=0, ge=0),
        limit: int = Query(default=20, ge=1, le=200),
        admin_id: int = Depends(authenticate),
    ):
        return await transactions(database, status=status, query=query, offset=offset, limit=limit)

    @router.get('/api/admin/payment-issues')
    async def issues(
        offset: int = Query(default=0, ge=0),
        limit: int = Query(default=20, ge=1, le=100),
        resolved: bool = False,
        admin_id: int = Depends(authenticate),
    ):
        rows = await database.payment_issues(offset=offset, limit=limit + 1, resolved=resolved)
        return {'items': [dict(row) for row in rows[:limit]], 'has_more': len(rows) > limit}

    @router.get('/api/admin/payment-issues/{issue_id}/target')
    async def issue_target(
        issue_id: int,
        reference: str = Query(min_length=1, max_length=64),
        admin_id: int = Depends(authenticate),
    ):
        return await preview_target(database, configuration, issue_id, reference)

    @router.post('/api/admin/payment-issues/{issue_id}/resolve')
    async def resolve_payment(
        issue_id: int,
        body: IssueResolution,
        background: BackgroundTasks,
        admin_id: int = Depends(authenticate),
    ):
        row = await resolve_issue(
            database,
            configuration,
            issue_id,
            admin_id,
            body.action,
            body.reference,
            body.note,
        )
        if row:
            background.add_task(notify, row, True)
        return {'id': issue_id, 'resolution': body.action}

    @router.get('/api/admin/customers')
    async def all_customers(
        segment: CustomerSegment = 'all',
        query: str = Query(default='', max_length=100, alias='q'),
        offset: int = Query(default=0, ge=0),
        limit: int = Query(default=20, ge=1, le=200),
        admin_id: int = Depends(authenticate),
    ):
        return await list_customers(
            database,
            segment=segment,
            query=query,
            offset=offset,
            limit=limit,
            admin_ids=configuration.admin_ids,
        )

    @router.get('/api/admin/customers/{user_id}')
    async def one_customer(user_id: int, admin_id: int = Depends(authenticate)):
        return await customer_detail(database, user_id, admin_ids=configuration.admin_ids)

    @router.post('/api/admin/customers/{user_id}/balance')
    async def update_customer_balance(
        user_id: int,
        body: BalanceAdjustment,
        admin_id: int = Depends(authenticate),
    ):
        return await adjust_customer_balance(
            database,
            user_id=user_id,
            admin_id=admin_id,
            action=body.action,
            amount=body.amount,
            note=body.note,
        )

    register_announcement_routes(router, database, configuration, authenticate)
    return router
