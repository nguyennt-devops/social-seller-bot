from __future__ import annotations

import asyncio
import logging
from contextlib import suppress

import uvicorn
from aiogram import Bot
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.types import LinkPreviewOptions

from app.api.app_factory import create_app
from app.core.config import load_config
from app.core.i18n import translate, using_language
from app.payments.usdt_watcher import UsdtBep20Watcher
from app.storage.database import Database
from app.storage.r2_backup import R2BackupWatcher
from app.telegram.bot_app import Shop
from app.telegram.commands import setup_commands
from app.telegram.keyboards import money
from app.telegram.restock_notifier import RestockNotifier

logger = logging.getLogger(__name__)


async def start_services(bot: Bot, shop: Shop):
    dispatcher = shop.dispatcher()

    async def notify_topup(user_id: int, amount: int, reference: str):
        user = await shop.database.user(user_id)
        with using_language(user['language'] if user else 'vi'):
            await bot.send_message(
                user_id,
                translate(
                    '✅ Nạp tiền thành công\nĐã cộng: <b>{p0}</b>\n'
                    'Mã nạp: {p1}\n\nDùng /balance để xem số dư.',
                    p0=money(amount),
                    p1=reference,
                ),
            )

    usdt_watcher = UsdtBep20Watcher(
        shop.configuration,
        shop.database,
        notify_topup=notify_topup,
        interval=float(shop.configuration.usdt_poll_interval),
    )
    r2_backup_watcher = R2BackupWatcher(shop.configuration, database=shop.database)

    if not shop.configuration.api_enabled:
        restock_notifier = RestockNotifier(shop.database, shop.configuration.admin_ids)
        try:
            await usdt_watcher.start()
            await r2_backup_watcher.start()
            await restock_notifier.start(bot)
            await dispatcher.start_polling(bot, close_bot_session=False)
        finally:
            await restock_notifier.stop()
            await r2_backup_watcher.stop()
            await usdt_watcher.stop()
        return

    async def notify_topup_decision(user_id: int, amount: int, reference: str, approve: bool):
        user = await shop.database.user(user_id)
        with using_language(user['language'] if user else 'vi'):
            action = translate('đã được cộng ví') if approve else translate('đã bị từ chối')
            await bot.send_message(
                user_id,
                translate(
                    'Yêu cầu nạp {p0} ({p1}) {p2}.', p0=reference, p1=money(amount), p2=action
                ),
            )

    server = uvicorn.Server(
        uvicorn.Config(
            create_app(
                shop.configuration,
                shop.database,
                notify_topup=notify_topup,
                notify_topup_decision=notify_topup_decision,
                telegram_bot=bot,
            ),
            host=shop.configuration.api_bind_host,
            port=shop.configuration.api_bind_port,
            access_log=False,
            log_level='info',
        )
    )
    api_task = asyncio.create_task(server.serve(), name='shop-api')
    polling_task = None
    try:
        while not server.started:
            if api_task.done():
                await api_task
                raise RuntimeError('API failed to start')
            await asyncio.sleep(0.05)
        logger.info('API ready at %s', shop.configuration.api_base_url)
        await usdt_watcher.start()
        await r2_backup_watcher.start()
        polling_task = asyncio.create_task(
            dispatcher.start_polling(
                bot,
                close_bot_session=False,
                handle_signals=False,
            ),
            name='shop-telegram',
        )
        done, _ = await asyncio.wait((api_task, polling_task), return_when=asyncio.FIRST_COMPLETED)
        for task in done:
            await task
    finally:
        await r2_backup_watcher.stop()
        await usdt_watcher.stop()
        server.should_exit = True
        if polling_task is not None:
            polling_task.cancel()
            await asyncio.gather(polling_task, return_exceptions=True)
        if not api_task.done():
            with suppress(asyncio.TimeoutError):
                await asyncio.wait_for(asyncio.shield(api_task), timeout=10)
        if not api_task.done():
            api_task.cancel()
        await asyncio.gather(api_task, return_exceptions=True)
        await dispatcher.storage.close()


async def main():
    configuration = load_config()
    database = Database(configuration.database_path)
    await database.initialize()
    shop = Shop(configuration, database)
    async with Bot(
        configuration.bot_token,
        default=DefaultBotProperties(
            parse_mode=ParseMode.HTML,
            link_preview=LinkPreviewOptions(is_disabled=True),
        ),
    ) as bot:
        await setup_commands(bot, configuration.admin_ids)
        # Long polling; preserve queued updates and do not change webhook configuration silently.
        webhook = await bot.get_webhook_info()
        if webhook.url:
            raise ValueError(
                'Telegram webhook is currently configured; remove the webhook before running long polling.'
            )
        await start_services(bot, shop)


def run_bot():
    logging.basicConfig(
        level=logging.INFO, format='%(asctime)s %(levelname)s %(name)s: %(message)s'
    )
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
    except (ValueError, OSError) as error:
        raise SystemExit(str(error)) from None


def run_api():
    configuration = load_config()
    uvicorn.run(
        create_app(configuration),
        host=configuration.api_bind_host,
        port=configuration.api_bind_port,
        access_log=False,
    )
