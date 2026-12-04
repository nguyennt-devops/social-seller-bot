from __future__ import annotations

from contextlib import asynccontextmanager
from urllib.parse import urlsplit

from aiogram import Bot
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.trustedhost import TrustedHostMiddleware

from app.api.admin_routes import ASSETS, DecisionNotifier, create_admin_router
from app.api.docs_guide import API_DESCRIPTION
from app.api.public_routes import create_public_router
from app.api.public_schemas import ErrorResponse
from app.api.security import RateLimiter, apply_security_headers, client_ip, rate_limit_rule
from app.api.webhook_routes import TopupNotifier, create_webhook_router
from app.core.config import Config
from app.core.errors import ShopError
from app.storage.database import Database
from app.telegram.restock_notifier import RestockNotifier


def create_app(
    configuration: Config,
    database: Database | None = None,
    notify_topup: TopupNotifier | None = None,
    notify_topup_decision: DecisionNotifier | None = None,
    telegram_bot: Bot | None = None,
) -> FastAPI:
    if database is None:
        database = Database(configuration.database_path)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        await database.initialize()
        notification_bot = (
            telegram_bot if telegram_bot is not None else Bot(configuration.bot_token)
        )
        app.state.warranty_bot = notification_bot
        restock_notifier = RestockNotifier(database, configuration.admin_ids)
        try:
            await restock_notifier.start(notification_bot)
            yield
        finally:
            await restock_notifier.stop()
            if telegram_bot is None:
                await notification_bot.session.close()

    app = FastAPI(
        title=configuration.shop_name + ' — Hướng dẫn API',
        version='1.0.0',
        lifespan=lifespan,
        description=API_DESCRIPTION,
        servers=[{'url': configuration.api_base_url}] if configuration.is_production else None,
        openapi_tags=[
            {'name': name}
            for name in (
                '1. Số dư',
                '2. Sản phẩm',
                '3. Mua hàng',
                '4. Đơn đã mua',
            )
        ],
        swagger_ui_parameters={'persistAuthorization': False},
        responses={
            401: {'model': ErrorResponse, 'description': 'Key chưa đúng.'},
            422: {'model': ErrorResponse, 'description': 'Thông tin chưa đúng.'},
        },
    )

    if configuration.is_production:
        app.add_middleware(
            TrustedHostMiddleware,
            allowed_hosts=[urlsplit(configuration.api_base_url).hostname],
            www_redirect=False,
        )

    rate_limiter = RateLimiter()

    @app.middleware('http')
    async def security_middleware(request: Request, call_next):
        rule = rate_limit_rule(request.method, request.url.path)
        if rule is not None:
            bucket, limit, window = rule
            retry_after = rate_limiter.check(bucket, client_ip(request), limit, window)
            if retry_after is not None:
                response = JSONResponse(
                    status_code=429,
                    content={
                        'error': {
                            'code': 'rate_limited',
                            'message': 'Quá nhiều yêu cầu. Vui lòng thử lại sau ít phút.',
                        }
                    },
                    headers={'Retry-After': str(retry_after)},
                )
                apply_security_headers(request, response, is_production=configuration.is_production)
                return response
        response = await call_next(request)
        apply_security_headers(request, response, is_production=configuration.is_production)
        return response

    @app.exception_handler(ShopError)
    async def shop_error(request: Request, error: ShopError):
        return JSONResponse(
            status_code=error.status_code,
            content={'error': {'code': error.code, 'message': str(error)}},
            headers={'Retry-After': '2'}
            if error.code in ('order_in_progress', 'server_busy')
            else None,
        )

    @app.exception_handler(RequestValidationError)
    async def invalid_request(request: Request, error: RequestValidationError):
        messages = {
            'product_id': 'Mã sản phẩm chưa đúng.',
            'quantity': 'Số lượng phải từ 1 đến 100.',
            'order_id': 'Vui lòng nhập mã đơn đã mua.',
            'offset': 'Vị trí bắt đầu phải từ 0.',
            'limit': 'Số lượng hiển thị phải từ 1 đến 100.',
            'max_unit_price': 'Giá tối đa phải từ 1.',
        }
        errors = error.errors()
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
        await database.ping()
        return {'status': 'ok'}

    database.max_order_bytes = configuration.order_max_export_mb * 1024 * 1024
    app.include_router(create_public_router(database, configuration))
    app.include_router(create_webhook_router(configuration, database, notify_topup))
    app.include_router(create_admin_router(configuration, database, notify_topup_decision))
    app.mount('/admin/assets', StaticFiles(directory=ASSETS / 'assets', check_dir=False))
    return app
