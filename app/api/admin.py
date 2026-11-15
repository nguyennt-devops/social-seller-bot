"""Admin web API. Every request authenticates a key and rechecks ADMIN_IDS."""

from __future__ import annotations

import logging
import secrets
import time
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, BackgroundTasks, Depends, Header, Query, Request, Response
from fastapi.responses import FileResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, ConfigDict, Field

from app.api_keys import hash_api_key, valid_api_key
from app.config import Config
from app.errors import ShopError
from app.inventory.formats import DEFAULT_PRODUCT_FORMAT
from app.inventory.txt import MAX_TXT_BYTES, parse_inventory
from app.payments.usdt_bep20 import valid_bep20_address
from app.storage.database import Database
from app.storage.reconciliation import OPEN_ISSUE, preview_target, resolve_issue
from app.storage.revenue import RevenuePeriod, revenue_series
from app.storage.transactions import transactions

DecisionNotifier = Callable[[int, int, str, bool], Awaitable[None]]
log = logging.getLogger(__name__)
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


class NewProduct(BaseModel):
    model_config = ConfigDict(extra='forbid')
    name: str = Field(min_length=1, max_length=80)
    description: str = Field(default='', max_length=1000)
    price: int = Field(ge=1, le=10_000_000, strict=True)
    format: str = DEFAULT_PRODUCT_FORMAT
    product_type: str = Field(default='default', min_length=1, max_length=80)


class ProductChanges(BaseModel):
    model_config = ConfigDict(extra='forbid')
    price: int = Field(ge=1, le=10_000_000, strict=True)
    active: bool
    format: str
    product_type: str = Field(min_length=1, max_length=80)


class TopupDecision(BaseModel):
    model_config = ConfigDict(extra='forbid')
    approve: bool = Field(strict=True)


class IssueResolution(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)
    action: Literal['credit', 'dismiss']
    reference: str = Field(default='', max_length=64)
    note: str = Field(min_length=3, max_length=500)


class PaymentSettingsUpdate(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)
    usdt_vnd_rate: int = Field(ge=1000, le=1_000_000, strict=True)
    usdt_bep20_wallet: str = Field(default='', max_length=64)
    usdt_bep20_enabled: bool = Field(strict=True)


class BankSettingsUpdate(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)
    bank_name: str = Field(max_length=100)
    bank_account: str = Field(max_length=40, pattern=r'^[A-Za-z0-9]*$')
    bank_owner: str = Field(max_length=100)
    pay2s_gateway: str = Field(max_length=30, pattern=r'^[A-Za-z0-9]*$')
    bank_topups_enabled: bool = Field(strict=True)


def create_admin_router(
    cfg: Config, database: Database, notify_decision: DecisionNotifier | None = None
) -> APIRouter:
    # Keep customer-facing Swagger focused on the purchasing API.
    router = APIRouter(include_in_schema=False)
    bearer = HTTPBearer(auto_error=False)
    session_cookie = cfg.admin_session_cookie

    async def key_identity(
        credentials: HTTPAuthorizationCredentials | None = Depends(bearer),
    ) -> tuple[int, str]:
        if credentials is None or not valid_api_key(credentials.credentials):
            raise ShopError('Vui lòng đăng nhập bằng key quản trị.', 'invalid_api_key', 401)
        key_hash = hash_api_key(credentials.credentials)
        user = await database.api_user(key_hash)
        if user['user_id'] not in cfg.admin_ids:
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
        if user_id not in cfg.admin_ids:
            raise ShopError('Tài khoản không có quyền quản trị.', 'admin_required', 403)
        return user_id

    @router.get('/admin')
    @router.get('/admin/')
    @router.get('/admin/overview')
    @router.get('/admin/products')
    @router.get('/admin/inventory')
    @router.get('/admin/transactions')
    @router.get('/admin/settings')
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
            secure=cfg.is_production or request.url.scheme == 'https',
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
            secure=cfg.is_production or request.url.scheme == 'https',
            samesite='strict',
        )
        return response

    @router.get('/api/admin/overview')
    async def overview(
        period: RevenuePeriod = Query(default='7days'), admin_id: int = Depends(authenticate)
    ):
        now = int(time.time())
        async with database.connect() as conn:
            await database._expire_topups(conn, int(time.time()))
            await conn.commit()
            stats = dict(
                await (
                    await conn.execute(f"""SELECT
                (SELECT COUNT(*) FROM products WHERE deleted_at IS NULL) AS products,
                (SELECT COUNT(*) FROM products WHERE active=1 AND deleted_at IS NULL) AS active_products,
                (SELECT COUNT(*) FROM inventory i JOIN products p ON p.id=i.product_id
                    WHERE i.order_id IS NULL AND p.deleted_at IS NULL) AS stock,
                (SELECT COUNT(*) FROM topups WHERE status='pending') AS pending_topups,
                (SELECT COUNT(*) FROM pay2s_transactions WHERE {OPEN_ISSUE}) AS payment_issues,
                (SELECT COUNT(*) FROM users) AS users,
                (SELECT COUNT(*) FROM orders) AS orders,
                (SELECT COALESCE(SUM(amount), 0) FROM orders) AS revenue
            """)
                ).fetchone()
            )
            chart = await revenue_series(conn, period, now)
            daily_chart = chart if period == '7days' else await revenue_series(conn, '7days', now)
        pay_cfg = await database.payment_settings(cfg)
        return {
            'admin_id': admin_id,
            'shop_name': cfg.shop_name,
            'demo_mode': cfg.demo_mode,
            'stats': stats,
            'daily': [
                {'day': point['key'], 'revenue': point['revenue'], 'orders': point['orders']}
                for point in daily_chart['points']
            ],
            'chart': chart,
            'settings': {
                'environment': cfg.app_env,
                'api_base_url': cfg.api_base_url,
                'pay2s_enabled': cfg.pay2s_webhook_enabled,
                'manual_topups_enabled': cfg.manual_topups_enabled,
                **{
                    key: pay_cfg[key]
                    for key in (
                        'bank_name',
                        'bank_account',
                        'bank_owner',
                        'pay2s_gateway',
                        'bank_topups_enabled',
                    )
                },
                'usdt_bep20_enabled': pay_cfg['usdt_bep20_enabled'],
                'usdt_bep20_wallet': pay_cfg['usdt_bep20_wallet'],
                'usdt_vnd_rate': pay_cfg['usdt_vnd_rate'],
                'max_concurrent_orders': cfg.max_concurrent_orders,
                'order_max_export_mb': cfg.order_max_export_mb,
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
        await database.set_bank_settings(updates, await database.payment_settings(cfg))
        return await database.payment_settings(cfg)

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
        return await database.payment_settings(cfg)

    @router.get('/api/admin/products')
    async def products(admin_id: int = Depends(authenticate)):
        return {'items': [dict(row) for row in await database.products(False, limit=-1)]}

    @router.post('/api/admin/products', status_code=201)
    async def create_product(body: NewProduct, admin_id: int = Depends(authenticate)):
        product_id = await database.add_product(**body.model_dump())
        return dict(await database.product(product_id))

    @router.patch('/api/admin/products/{product_id}')
    async def update_product(
        product_id: int, body: ProductChanges, admin_id: int = Depends(authenticate)
    ):
        await database.set_product(product_id, **body.model_dump())
        return dict(await database.product(product_id))

    @router.delete('/api/admin/products/{product_id}', status_code=204)
    async def delete_product(product_id: int, admin_id: int = Depends(authenticate)):
        await database.delete_product(product_id)
        return Response(status_code=204)

    @router.post('/api/admin/products/{product_id}/inventory')
    async def import_inventory(
        product_id: int,
        request: Request,
        product_format: str = Header(alias='X-Product-Format'),
        admin_id: int = Depends(authenticate),
    ):
        content = bytearray()
        async for chunk in request.stream():
            content.extend(chunk)
            if len(content) > MAX_TXT_BYTES:
                raise ShopError('File TXT tối đa 2 MB.', 'file_too_large', 413)
        rows = parse_inventory(bytes(content), product_format)
        added, skipped = await database.add_inventory(
            product_id, rows, expected_format=product_format
        )
        return {'added': added, 'skipped': skipped}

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
                log.warning('Admin topup saved; Telegram notification failed; topup=%s', row['id'])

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

    @router.get('/api/admin/transactions')
    async def all_transactions(
        status: Literal['all', 'success', 'review', 'expired', 'pending', 'closed'] = 'all',
        q: str = Query(default='', max_length=100),
        offset: int = Query(default=0, ge=0),
        limit: int = Query(default=20, ge=1, le=100),
        admin_id: int = Depends(authenticate),
    ):
        return await transactions(database, status=status, query=q, offset=offset, limit=limit)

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
        return await preview_target(database, cfg, issue_id, reference)

    @router.post('/api/admin/payment-issues/{issue_id}/resolve')
    async def resolve_payment(
        issue_id: int,
        body: IssueResolution,
        background: BackgroundTasks,
        admin_id: int = Depends(authenticate),
    ):
        row = await resolve_issue(
            database,
            cfg,
            issue_id,
            admin_id,
            body.action,
            body.reference,
            body.note,
        )
        if row:
            background.add_task(notify, row, True)
        return {'id': issue_id, 'resolution': body.action}

    return router
