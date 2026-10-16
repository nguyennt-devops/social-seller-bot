"""Shared dependencies for Telegram handlers."""

from dataclasses import dataclass, field

from app.config import Config
from app.orders import OrderLimiter
from app.storage.database import Database


@dataclass
class BotContext:
    cfg: Config
    db: Database
    orders: OrderLimiter = field(init=False)

    def __post_init__(self):
        self.db.max_order_bytes = self.cfg.order_max_export_mb * 1024 * 1024
        self.orders = OrderLimiter(self.db, self.cfg)


class HandlerGroup:
    """Provide handlers with the same configuration and database."""

    def __init__(self, context: BotContext):
        self.context = context

    @property
    def cfg(self) -> Config:
        return self.context.cfg

    @property
    def db(self) -> Database:
        return self.context.db
