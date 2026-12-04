"""Shared dependencies for Telegram handlers."""

from dataclasses import dataclass, field

from app.core.config import Config
from app.core.order_limiter import OrderLimiter
from app.storage.database import Database


@dataclass
class BotContext:
    configuration: Config
    database: Database
    orders: OrderLimiter = field(init=False)

    def __post_init__(self):
        self.database.max_order_bytes = self.configuration.order_max_export_mb * 1024 * 1024
        self.orders = OrderLimiter(self.database, self.configuration)


class HandlerGroup:
    """Provide handlers with the same configuration and database."""

    def __init__(self, context: BotContext):
        self.context = context

    @property
    def configuration(self) -> Config:
        return self.context.configuration

    @property
    def database(self) -> Database:
        return self.context.database
