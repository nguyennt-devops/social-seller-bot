from __future__ import annotations

from contextlib import asynccontextmanager
from urllib.parse import urlsplit

from aiogram import Bot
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
from app.telegram.restocks import RestockNotifier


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
        if configuration.demo_mode:
            yield
            return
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
            {'name': name} for name in ('1. Số dư', '2. Sản phẩm', '3. Mua hàng', '4. Đơn đã mua')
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

    @app.middleware('http')
    async def no_cache(request: Request, call_next):
        response = await call_next(request)
        response.headers['Cache-Control'] = 'no-store'
        response.headers['X-Content-Type-Options'] = 'nosniff'
        response.headers['Referrer-Policy'] = 'no-referrer'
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
        async with database.connect() as connection:
            await connection.execute('SELECT 1')
        return {'status': 'ok'}

    database.max_order_bytes = configuration.order_max_export_mb * 1024 * 1024
    app.include_router(create_public_router(database, configuration))
    app.include_router(create_webhook_router(configuration, database, notify_topup))
    app.include_router(create_admin_router(configuration, database, notify_topup_decision))
    app.mount('/admin/assets', StaticFiles(directory=ASSETS / 'assets', check_dir=False))
    return app
