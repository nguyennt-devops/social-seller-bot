"""Reject overlapping checkout/download callbacks before the FSM can queue them."""

import re

from aiogram import BaseMiddleware
from aiogram.types import Message

from app.errors import ShopError
from app.i18n import tr, using_language
from app.telegram.callbacks import answer_callback
from app.telegram.ui import back_menu, support_footer


class OrderAdmissionMiddleware(BaseMiddleware):
    def __init__(self, context):
        self.context = context

    async def __call__(self, handler, update, data):
        call = update.callback_query
        if (
            not call
            or not isinstance(call.message, Message)
            or call.message.chat.type != 'private'
            or call.from_user.is_bot
            or call.from_user.id in self.context.cfg.admin_ids
            or not re.fullmatch(r'(checkout:[a-f0-9]{24}|order:[0-9]{1,12})', call.data or '')
        ):
            return await handler(update, data)
        try:
            async with self.context.orders.operation(call.from_user.id):
                return await handler(update, data)
        except ShopError as exc:
            user = await self.context.db.user(call.from_user.id)
            with using_language(user['language'] if user else 'vi'):
                if exc.code != 'order_timeout':
                    # An alert leaves the in-flight order's page intact.
                    await answer_callback(call, tr(str(exc)), show_alert=True)
                else:
                    message = await data['bot'].send_message(
                        call.message.chat.id,
                        tr(str(exc)) + support_footer(self.context.cfg),
                        reply_markup=back_menu(),
                    )
                    await self.context.db.remember_ui_page(call.from_user.id, message.message_id)
