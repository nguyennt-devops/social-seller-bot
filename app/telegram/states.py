from __future__ import annotations

from aiogram.fsm.state import State, StatesGroup


class ShopStates(StatesGroup):
    quantity = State()
    topup_amount = State()
    inventory = State()
