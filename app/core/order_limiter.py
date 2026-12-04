"""Bound purchase/delivery work per user and across processes sharing SQLite."""

import asyncio
import secrets
from contextlib import asynccontextmanager

from app.core.config import Config
from app.core.errors import ShopError
from app.storage.database import Database


class OrderLimiter:
    def __init__(self, database: Database, configuration: Config):
        self.database = database
        self.configuration = configuration
        self.active: set[int] = set()

    @asynccontextmanager
    async def operation(self, user_id: int):
        if user_id in self.active:
            raise ShopError(
                'Bạn đang có đơn hàng được xử lý. Vui lòng đợi hoàn tất.', 'order_in_progress', 409
            )
        if len(self.active) >= self.configuration.max_concurrent_orders:
            raise ShopError(
                'Hệ thống đang xử lý đơn hàng khác. Vui lòng thử lại sau.', 'server_busy', 503
            )
        self.active.add(user_id)
        token = secrets.token_hex(16)
        try:
            await self.database.acquire_order_slot(
                user_id,
                token,
                self.configuration.max_concurrent_orders,
                self.configuration.order_processing_timeout + 60,
            )
            try:
                async with asyncio.timeout(self.configuration.order_processing_timeout):
                    yield
            except TimeoutError as error:
                raise ShopError(
                    'Xử lý quá thời gian cho phép. Kiểm tra /history trước khi thử lại.',
                    'order_timeout',
                    504,
                ) from error
        finally:
            try:
                await asyncio.shield(self.database.release_order_slot(token))
            finally:
                self.active.discard(user_id)
