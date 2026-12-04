"""Compose feature handlers and expose the bot's dispatcher."""

from aiogram import Dispatcher

from app.core.config import Config
from app.storage.database import Database
from app.telegram.context import BotContext
from app.telegram.handlers.accounts_handler import AccountHandlers
from app.telegram.handlers.admin_handler import AdminHandlers
from app.telegram.handlers.catalog_handler import CatalogHandlers
from app.telegram.handlers.navigation_handler import NavigationHandlers
from app.telegram.handlers.orders_handler import OrderHandlers
from app.telegram.handlers.payments_handler import PaymentHandlers
from app.telegram.router import create_dispatcher


class Shop:
    def __init__(self, configuration: Config, database: Database):
        self.context = BotContext(configuration, database)
        self.accounts = AccountHandlers(self.context)
        self.catalog = CatalogHandlers(self.context, self.accounts)
        self.orders = OrderHandlers(self.context)
        self.payments = PaymentHandlers(self.context)
        self.admin = AdminHandlers(self.context)
        self.navigation = NavigationHandlers(
            self.context, self.accounts, self.catalog, self.orders, self.payments
        )

    @property
    def configuration(self) -> Config:
        return self.context.configuration

    @configuration.setter
    def configuration(self, value: Config):
        self.context.configuration = value

    @property
    def database(self) -> Database:
        return self.context.database

    def dispatcher(self) -> Dispatcher:
        return create_dispatcher(self)
