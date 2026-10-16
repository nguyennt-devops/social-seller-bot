"""Bound purchase/delivery work per user and across processes sharing SQLite."""

import asyncio
import secrets
from contextlib import asynccontextmanager

from app.config import Config
from app.errors import ShopError
from app.storage.database import Database


class OrderLimiter:
    def __init__(self, db: Database, cfg: Config):
        self.db = db
        self.cfg = cfg
        self.active: set[int] = set()

    @asynccontextmanager
    async def operation(self, user_id: int):
        if user_id in self.active:
            raise ShopError(
                'Bạn đang có đơn hàng được xử lý. Vui lòng đợi hoàn tất.', 'order_in_progress', 409
            )
        if len(self.active) >= self.cfg.max_concurrent_orders:
            raise ShopError(
                'Hệ thống đang xử lý đơn hàng khác. Vui lòng thử lại sau.', 'server_busy', 503
            )
        self.active.add(user_id)
        token = secrets.token_hex(16)
        try:
            await self.db.acquire_order_slot(
                user_id,
                token,
                self.cfg.max_concurrent_orders,
                self.cfg.order_processing_timeout + 60,
            )
            try:
                async with asyncio.timeout(self.cfg.order_processing_timeout):
                    yield
            except TimeoutError as exc:
                raise ShopError(
                    'Xử lý quá thời gian cho phép. Kiểm tra /history trước khi thử lại.',
                    'order_timeout',
                    504,
                ) from exc
        finally:
            try:
                await asyncio.shield(self.db.release_order_slot(token))
            finally:
                self.active.discard(user_id)
