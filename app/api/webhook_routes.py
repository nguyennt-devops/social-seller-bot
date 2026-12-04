from __future__ import annotations

import json
import logging
import secrets
from collections.abc import Awaitable, Callable

from fastapi import APIRouter, BackgroundTasks, Request
from fastapi.responses import JSONResponse
from pydantic import ValidationError

from app.core.config import Config
from app.core.errors import ShopError
from app.payments.pay2s_webhook import HOOK_PATH, parse_payload
from app.storage.database import Database

TopupNotifier = Callable[[int, int, str], Awaitable[None]]
logger = logging.getLogger(__name__)


def create_webhook_router(
    configuration: Config, database: Database, notify_topup: TopupNotifier | None = None
) -> APIRouter:
    """Authenticate Pay2S, persist the transaction, then acknowledge and notify."""
    router = APIRouter()

    async def notify_credit(user_id: int, amount: int, reference: str):
        if notify_topup is not None:
            try:
                await notify_topup(user_id, amount, reference)
            except Exception:
                # A Telegram delivery failure must never roll back payment or
                # make provider retries credit the same money again.
                logger.warning('Pay2S credit saved; Telegram notification failed')

    @router.post(HOOK_PATH, include_in_schema=False)
    async def pay2s_webhook(request: Request, background: BackgroundTasks):
        if not configuration.pay2s_webhook_enabled:
            return JSONResponse(status_code=503, content={'success': False})
        if not configuration.pay2s_webhook_token:
            return JSONResponse(status_code=503, content={'success': False})
        auth = request.headers.get('Authorization', '').split()
        if (
            len(auth) != 2
            or auth[0].lower() != 'bearer'
            or not secrets.compare_digest(
                auth[1].encode('utf-8'), configuration.pay2s_webhook_token.encode('utf-8')
            )
        ):
            return JSONResponse(status_code=401, content={'success': False})
        # Authenticate before reading sensitive bank payloads.
        body = bytearray()
        async for chunk in request.stream():
            body.extend(chunk)
            if len(body) > 1024 * 1024:
                return JSONResponse(status_code=413, content={'success': False})
        try:
            payload = parse_payload(json.loads(body))
        except (ValueError, ValidationError):
            return JSONResponse(status_code=400, content={'success': False})
        try:
            bank_configuration = await database.bank_config(configuration)
            credits = await database.apply_pay2s_transactions(
                payload.transactions,
                bank_configuration.bank_account,
                bank_configuration.pay2s_gateway,
            )
        except ShopError as error:
            return JSONResponse(
                status_code=error.status_code, content={'success': False, 'error': error.code}
            )
        except Exception:
            logger.error('Pay2S database processing failed; transaction rolled back')
            return JSONResponse(status_code=500, content={'success': False})
        for credit in credits:
            background.add_task(
                notify_credit, credit['user_id'], credit['amount'], credit['reference']
            )
        return {'success': True}

    return router
