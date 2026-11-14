from __future__ import annotations

from contextlib import asynccontextmanager
from urllib.parse import urlsplit

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.trustedhost import TrustedHostMiddleware

from app.api.admin import ASSETS, DecisionNotifier, create_admin_router
from app.api.guide import API_DESCRIPTION
from app.api.public import create_public_router
from app.api.schemas import ErrorResponse
from app.api.webhooks import TopupNotifier, create_webhook_router
from app.config import Config
from app.errors import ShopError
from app.storage.database import Database


def create_app(
    cfg: Config,
    db: Database | None = None,
    notify_topup: TopupNotifier | None = None,
    notify_topup_decision: DecisionNotifier | None = None,
) -> FastAPI:
    database = db if db is not None else Database(cfg.db_path)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        await database.init()
        yield

    app = FastAPI(
        title=cfg.shop_name + ' — Hướng dẫn API',
        version='1.0.0',
        lifespan=lifespan,
        description=API_DESCRIPTION,
        servers=[{'url': cfg.api_base_url}] if cfg.is_production else None,
        openapi_tags=[
            {'name': name} for name in ('1. Số dư', '2. Sản phẩm', '3. Mua hàng', '4. Đơn đã mua')
        ],
        swagger_ui_parameters={'persistAuthorization': False},
        responses={
            401: {'model': ErrorResponse, 'description': 'Key chưa đúng.'},
            422: {'model': ErrorResponse, 'description': 'Thông tin chưa đúng.'},
        },
    )

    if cfg.is_production:
        app.add_middleware(
            TrustedHostMiddleware,
            allowed_hosts=[urlsplit(cfg.api_base_url).hostname],
            www_redirect=False,
        )

    @app.middleware('http')
    async def no_cache(request: Request, call_next):
        response = await call_next(request)
        response.headers['Cache-Control'] = 'no-store'
        response.headers['X-Content-Type-Options'] = 'nosniff'
        response.headers['Referrer-Policy'] = 'no-referrer'
        return response

    @app.exception_handler(ShopError)
    async def shop_error(request: Request, exc: ShopError):
        return JSONResponse(
            status_code=exc.status_code,
            content={'error': {'code': exc.code, 'message': str(exc)}},
            headers={'Retry-After': '2'}
            if exc.code in ('order_in_progress', 'server_busy')
            else None,
        )

    @app.exception_handler(RequestValidationError)
    async def invalid_request(request: Request, exc: RequestValidationError):
        messages = {
            'product_id': 'Mã sản phẩm chưa đúng.',
            'quantity': 'Số lượng phải từ 1 đến 100.',
            'order_id': 'Vui lòng nhập mã đơn đã mua.',
            'offset': 'Vị trí bắt đầu phải từ 0.',
            'limit': 'Số lượng hiển thị phải từ 1 đến 100.',
            'max_unit_price': 'Giá tối đa phải từ 1.',
        }
        errors = exc.errors()
        field = str(errors[0]['loc'][-1]) if errors and errors[0]['loc'] else ''
        return JSONResponse(
            status_code=422,
            content={
                'error': {
                    'code': 'invalid_request',
                    'message': messages.get(field, 'Vui lòng kiểm tra lại thông tin.'),
                }
            },
        )

    @app.get('/health', include_in_schema=False)
    async def health():
        async with database.connect() as conn:
            await conn.execute('SELECT 1')
        return {'status': 'ok'}

    database.max_order_bytes = cfg.order_max_export_mb * 1024 * 1024
    app.include_router(create_public_router(database, cfg))
    app.include_router(create_webhook_router(cfg, database, notify_topup))
    app.include_router(create_admin_router(cfg, database, notify_topup_decision))
    app.mount('/admin/assets', StaticFiles(directory=ASSETS / 'assets', check_dir=False))
    return app
