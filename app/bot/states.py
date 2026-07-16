from __future__ import annotations

from aiogram.fsm.state import State, StatesGroup


class AnalyzeStates(StatesGroup):
    waiting_deck = State()


class SimulateStates(StatesGroup):
    choosing_params = State()


class BydStates(StatesGroup):
    waiting_card = State()


class AnalyzeCardStates(StatesGroup):
    waiting_card = State()
