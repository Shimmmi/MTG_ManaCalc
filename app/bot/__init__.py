from __future__ import annotations

from aiogram import Dispatcher

from app.bot.handlers import setup_router


def setup_dispatcher() -> Dispatcher:
    dp = Dispatcher()
    dp.include_router(setup_router())
    return dp
