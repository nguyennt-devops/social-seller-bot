import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock

from aiogram.exceptions import TelegramBadRequest, TelegramNetworkError
from aiogram.methods import AnswerCallbackQuery

from app.telegram.callbacks import answer_callback


class CallbackAnswerTests(unittest.IsolatedAsyncioTestCase):
    async def test_valid_answer_keeps_alert_options(self):
        call = SimpleNamespace(answer=AsyncMock(return_value=True))
        self.assertTrue(await answer_callback(call, 'Busy', show_alert=True))
        call.answer.assert_awaited_once_with('Busy', show_alert=True)

    async def test_expired_queries_are_not_retried(self):
        for message in (
            'Bad Request: query is too old and response timeout expired or query ID is invalid',
            'Bad Request: query ID is invalid',
            'Bad Request: QUERY_ID_INVALID',
        ):
            with self.subTest(message=message):
                error = TelegramBadRequest(
                    method=AnswerCallbackQuery(callback_query_id='test'), message=message
                )
                call = SimpleNamespace(answer=AsyncMock(side_effect=error))
                self.assertFalse(await answer_callback(call))
                call.answer.assert_awaited_once()

    async def test_other_bad_requests_and_network_errors_still_propagate(self):
        for error_type, message in (
            (TelegramBadRequest, 'Bad Request: message text is empty'),
            (TelegramNetworkError, 'Connection lost'),
        ):
            error = error_type(
                method=AnswerCallbackQuery(callback_query_id='test'), message=message
            )
            call = SimpleNamespace(answer=AsyncMock(side_effect=error))
            with self.assertRaises(error_type):
                await answer_callback(call)
