from __future__ import annotations

import asyncio
import sys

from aiogram import Bot
from aiogram.exceptions import TelegramNetworkError
from aiogram.webhook.aiohttp_server import SimpleRequestHandler, setup_application
from aiohttp import web

from app.bot import setup_dispatcher
from app.bot.middlewares import AntiFloodMiddleware, InjectMiddleware
from app.bot.telegram import build_bot
from app.config import get_settings
from app.db import create_engine, create_session_factory, init_db
from app.logging_setup import get_logger, setup_logging
from app.meta import maybe_sync_meta_background
from app.scryfall import ScryfallClient

log = get_logger(__name__)

_NETWORK_HINT = (
    "Cannot reach Telegram Bot API from this host (api.telegram.org often blocked). "
    "Set TELEGRAM_API_BASE_URL (Cloudflare Worker) or TELEGRAM_BOT_PROXY "
    "(socks5://… / http://…) in .env — same pattern as other bots on this VPS."
)


async def on_startup(bot: Bot, settings, scryfall: ScryfallClient) -> None:
    try:
        me = await bot.get_me()
        log.info("bot_started", username=me.username, mode=settings.bot_mode)
    except TelegramNetworkError as exc:
        log.error("telegram_unreachable", error=str(exc), hint=_NETWORK_HINT)
        raise SystemExit(2) from exc

    if settings.is_webhook:
        if not settings.webhook_url:
            raise RuntimeError("WEBHOOK_URL required when BOT_MODE=webhook")
        await bot.set_webhook(
            url=settings.webhook_url,
            secret_token=settings.webhook_secret or None,
            drop_pending_updates=True,
        )
        log.info("webhook_set", url=settings.webhook_url)


async def on_shutdown(bot: Bot, settings, scryfall: ScryfallClient) -> None:
    if settings.is_webhook:
        try:
            await bot.delete_webhook(drop_pending_updates=False)
        except TelegramNetworkError:
            log.warning("webhook_delete_failed_network")
    await scryfall.__aexit__(None, None, None)
    await bot.session.close()
    log.info("bot_stopped")


async def run() -> None:
    settings = get_settings()
    setup_logging(settings.log_level, settings.log_json)

    if not settings.bot_token or settings.bot_token.startswith("changeme"):
        log.error("BOT_TOKEN is missing or placeholder. Set it in .env")
        sys.exit(1)

    if not settings.telegram_api_base_url and not settings.telegram_bot_proxy:
        log.warning(
            "no_telegram_egress_override",
            hint="If startup times out, set TELEGRAM_API_BASE_URL or TELEGRAM_BOT_PROXY",
        )

    engine = create_engine(settings)
    await init_db(engine)
    session_factory = create_session_factory(engine)

    scryfall = ScryfallClient(
        user_agent=settings.scryfall_user_agent,
        min_interval_ms=settings.scryfall_min_interval_ms,
        base_url=settings.scryfall_base_url,
    )
    await scryfall.__aenter__()

    bot = build_bot(settings)
    dp = setup_dispatcher()
    sim_sem = asyncio.Semaphore(settings.sim_max_concurrent)

    dp.update.middleware(AntiFloodMiddleware(1.0))
    dp.update.middleware(
        InjectMiddleware(
            settings=settings,
            session_factory=session_factory,
            scryfall=scryfall,
            sim_semaphore=sim_sem,
        )
    )

    async def _startup() -> None:
        await on_startup(bot, settings, scryfall)
        # Fire-and-forget meta sync if stale (single-flight inside)
        asyncio.create_task(
            maybe_sync_meta_background(session_factory, settings),
            name="meta_sync_startup",
        )

        async def _periodic_meta() -> None:
            while True:
                await asyncio.sleep(max(3600, settings.meta_sync_interval_hours * 1800))
                await maybe_sync_meta_background(session_factory, settings)

        asyncio.create_task(_periodic_meta(), name="meta_sync_periodic")

    async def _shutdown() -> None:
        await on_shutdown(bot, settings, scryfall)
        await engine.dispose()

    dp.startup.register(_startup)
    dp.shutdown.register(_shutdown)

    if settings.is_webhook:
        app = web.Application()
        handler = SimpleRequestHandler(
            dispatcher=dp,
            bot=bot,
            secret_token=settings.webhook_secret or None,
        )
        handler.register(app, path="/webhook")
        setup_application(app, dp, bot=bot)

        async def health(_request: web.Request) -> web.Response:
            return web.json_response({"status": "ok", "service": "manacalc"})

        app.router.add_get("/health", health)
        log.info(
            "starting_webhook",
            host=settings.webhook_host,
            port=settings.webhook_port,
        )
        runner = web.AppRunner(app)
        await runner.setup()
        site = web.TCPSite(runner, settings.webhook_host, settings.webhook_port)
        await site.start()
        try:
            await asyncio.Event().wait()
        finally:
            await runner.cleanup()
    else:
        log.info("starting_polling")
        await dp.start_polling(bot)


def main() -> None:
    try:
        asyncio.run(run())
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
