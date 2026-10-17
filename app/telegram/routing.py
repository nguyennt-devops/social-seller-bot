from __future__ import annotations

from typing import TYPE_CHECKING

from aiogram import Dispatcher, F, Router
from aiogram.filters import Command, CommandStart
from aiogram.fsm.storage.memory import SimpleEventIsolation

from app.telegram.admission import OrderAdmissionMiddleware
from app.telegram.middleware import PrivateShopMiddleware
from app.telegram.states import ShopStates

if TYPE_CHECKING:
    from app.telegram.shop import Shop


def create_dispatcher(shop: Shop) -> Dispatcher:
    router = Router()
    guard = PrivateShopMiddleware(shop.context)
    router.message.outer_middleware(guard)
    router.callback_query.outer_middleware(guard)
    router.message.register(shop.accounts.home, CommandStart())
    for handler, commands in (
        (shop.catalog.catalog, ('menu', 'product', 'buy', 'mua')),
        (shop.accounts.balance, ('balance',)),
        (shop.payments.topup_menu, ('topup', 'nap')),
        (shop.orders.history, ('history',)),
        (shop.accounts.api_key, ('api',)),
        (shop.accounts.api_docs, ('apidocs',)),
        (shop.navigation.cancel, ('cancel',)),
        (shop.navigation.language_menu, ('language',)),
        (shop.navigation.whoami, ('id',)),
        (shop.admin.admin_help, ('admin_admin',)),
        (shop.admin.add_product, ('addproduct_admin',)),
        (shop.admin.admin_products, ('products_admin', 'stock_admin')),
        (shop.admin.edit_product, ('price_admin', 'active_admin')),
        (shop.admin.set_format, ('format_admin',)),
        (shop.admin.set_product_type, ('type_admin',)),
        (shop.admin.import_start, ('import_admin',)),
        (shop.admin.pending, ('pending_admin',)),
        (shop.admin.process_topup, ('approve_admin', 'reject_admin')),
        (shop.admin.payment_issues, ('paymentissues_admin',)),
    ):
        router.message.register(handler, Command(*commands))
    router.message.register(shop.admin.import_file, ShopStates.inventory, F.document)
    router.message.register(shop.orders.quantity, ShopStates.quantity, F.text)
    router.message.register(shop.payments.topup_amount, ShopStates.topup_amount, F.text)
    for handler, pattern in (
        (
            shop.navigation.navigation,
            r'^menu:(home|products|balance|topup|history|guide|warranty|api|language)$',
        ),
        (shop.navigation.set_language, r'^language:(vi|en)$'),
        # Old messages may retain this button: it now only shows the fixed key.
        (shop.accounts.api_key, r'^api:reset$'),
        (shop.accounts.api_docs, r'^api:docs$'),
        # Old section buttons now open the same complete guide.
        (shop.accounts.api_docs, r'^guide:(overview|start|balance|products|buy|orders|errors)$'),
        (shop.catalog.product, r'^product:[0-9]{1,12}$'),
        (shop.orders.ask_quantity, r'^quantity:[0-9]{1,12}$'),
        (shop.catalog.product_action, r'^product_action:[0-9]{1,12}:(guide|warranty|api)$'),
        (shop.orders.checkout, r'^checkout:[a-f0-9]{24}$'),
        (shop.orders.order, r'^order:[0-9]{1,12}$'),
        (shop.payments.topup_choice, r'^topup:(custom|[0-9]{1,8})$'),
        (shop.payments.topup_history, r'^topups:[0-9]{1,6}$'),
        (shop.catalog.page_catalog, r'^catalog:[0-9]{1,6}$'),
        (shop.orders.page_history, r'^history:[0-9]{1,6}$'),
    ):
        router.callback_query.register(handler, F.data.regexp(pattern))
    router.message.register(shop.navigation.fallback)
    dispatcher = Dispatcher(events_isolation=SimpleEventIsolation())
    dispatcher.update.outer_middleware.unregister(dispatcher.fsm)
    dispatcher.update.outer_middleware(OrderAdmissionMiddleware(shop.context))
    dispatcher.update.outer_middleware(dispatcher.fsm)
    dispatcher.include_router(router)
    return dispatcher
