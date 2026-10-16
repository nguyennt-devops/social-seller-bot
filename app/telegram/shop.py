"""Compose feature handlers and expose the bot's dispatcher."""

from aiogram import Dispatcher

from app.config import Config
from app.storage.database import Database
from app.telegram.context import BotContext
from app.telegram.handlers.accounts import AccountHandlers
from app.telegram.handlers.admin import AdminHandlers
from app.telegram.handlers.catalog import CatalogHandlers
from app.telegram.handlers.navigation import NavigationHandlers
from app.telegram.handlers.orders import OrderHandlers
from app.telegram.handlers.payments import PaymentHandlers
from app.telegram.routing import create_dispatcher


class Shop:
    def __init__(self, cfg: Config, db: Database):
        self.context = BotContext(cfg, db)
        self.accounts = AccountHandlers(self.context)
        self.catalog = CatalogHandlers(self.context, self.accounts)
        self.orders = OrderHandlers(self.context)
        self.payments = PaymentHandlers(self.context)
        self.admin = AdminHandlers(self.context)
        self.navigation = NavigationHandlers(
            self.context, self.accounts, self.catalog, self.orders, self.payments
        )

    @property
    def cfg(self) -> Config:
        return self.context.cfg

    @cfg.setter
    def cfg(self, value: Config):
        self.context.cfg = value

    @property
    def db(self) -> Database:
        return self.context.db

    def dispatcher(self) -> Dispatcher:
        return create_dispatcher(self)
