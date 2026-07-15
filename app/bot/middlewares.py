from __future__ import annotations

import time
from collections.abc import Awaitable, Callable
from typing import Any

from aiogram import BaseMiddleware
from aiogram.types import Message, TelegramObject

from app.logging_setup import get_logger

log = get_logger(__name__)


class AntiFloodMiddleware(BaseMiddleware):
    """Simple per-user cooldown."""

    def __init__(self, cooldown_seconds: float = 1.0) -> None:
        self.cooldown = cooldown_seconds
        self._last: dict[int, float] = {}

    async def __call__(
        self,
        handler: Callable[[TelegramObject, dict[str, Any]], Awaitable[Any]],
        event: TelegramObject,
        data: dict[str, Any],
    ) -> Any:
        user = data.get("event_from_user")
        if user is None and isinstance(event, Message):
            user = event.from_user
        if user is not None:
            uid = user.id
            now = time.monotonic()
            last = self._last.get(uid, 0.0)
            if now - last < self.cooldown:
                if isinstance(event, Message):
                    await event.answer("Slow down a bit — try again in a second.")
                return None
            self._last[uid] = now
        return await handler(event, data)


class InjectMiddleware(BaseMiddleware):
    """Inject shared app services into handler data."""

    def __init__(self, **services: Any) -> None:
        self.services = services

    async def __call__(
        self,
        handler: Callable[[TelegramObject, dict[str, Any]], Awaitable[Any]],
        event: TelegramObject,
        data: dict[str, Any],
    ) -> Any:
        data.update(self.services)
        return await handler(event, data)
