from __future__ import annotations

from aiogram import Bot
from aiogram.client.default import DefaultBotProperties
from aiogram.client.session.aiohttp import AiohttpSession
from aiogram.client.telegram import TelegramAPIServer
from aiogram.enums import ParseMode

from app.config import Settings
from app.logging_setup import get_logger

log = get_logger(__name__)


def build_bot(settings: Settings) -> Bot:
    """Build Bot with optional CF Worker base URL or SOCKS/HTTP proxy.

    On this VPS api.telegram.org is often unreachable; use the same egress
    pattern as other bots: TELEGRAM_API_BASE_URL or TELEGRAM_BOT_PROXY.
    """
    props = DefaultBotProperties(parse_mode=ParseMode.HTML)
    api_base = (settings.telegram_api_base_url or "").strip().rstrip("/")
    if api_base:
        api = TelegramAPIServer.from_base(api_base)
        session = AiohttpSession(api=api)
        host = api_base.split("://", 1)[-1].split("/", 1)[0]
        log.info("telegram_api_via_base_url", host=host)
        return Bot(token=settings.bot_token, session=session, default=props)

    proxy = (settings.telegram_bot_proxy or "").strip()
    if proxy:
        try:
            session = AiohttpSession(proxy=proxy)
        except ImportError as exc:
            raise RuntimeError(
                "TELEGRAM_BOT_PROXY is set but aiohttp-socks is not installed. "
                "Run: pip install aiohttp-socks"
            ) from exc
        scheme = proxy.split("://", 1)[0] if "://" in proxy else "?"
        log.info("telegram_api_via_proxy", scheme=scheme)
        return Bot(token=settings.bot_token, session=session, default=props)

    return Bot(token=settings.bot_token, default=props)
