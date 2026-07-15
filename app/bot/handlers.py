from __future__ import annotations

import asyncio
from typing import Any

from aiogram import Bot, Dispatcher, F, Router
from aiogram.filters import Command, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.advice import build_advice
from app.analysis import (
    analyze_deck,
    format_analysis_message,
    resolve_and_analyze,
)
from app.bot.keyboards import archetype_keyboard, main_menu, simulate_keyboard
from app.bot.states import AnalyzeStates
from app.catalog import LandCatalogService, format_lands_message
from app.config import Settings
from app.db import repo
from app.domain import Archetype, Deck, FormatName
from app.ingest import parse_decklist_text, parse_file_bytes
from app.logging_setup import get_logger
from app.scryfall import CardResolver, ScryfallClient
from app.simulation import SimConfig, format_sim_message, run_simulation

log = get_logger(__name__)
router = Router(name="main")

HELP_TEXT = """\
<b>ManaCalc</b> — Standard mana base helper

Commands:
/analyze — paste a decklist or upload .txt/.docx/.pdf/.rtf
/simulate — Monte Carlo land drops & castability
/lands — Standard lands for your colors
/advice — practical tips (AI if enabled)
/privacy — privacy & fan content policy
/delete_my_data — wipe your stored decks
/help — this message

Format v1: <b>Standard only</b>.
"""

PRIVACY_TEXT = """\
<b>Privacy</b>
We store your Telegram user id and the last deck you analyzed (to power /simulate).
Use /delete_my_data to remove it.

Card data via Scryfall. Not affiliated with Wizards of the Coast or Scryfall.
Subject to Wizards Fan Content Policy and Scryfall API terms.
"""


def _session_factory(data: dict[str, Any]) -> async_sessionmaker[AsyncSession]:
    return data["session_factory"]


def _settings(data: dict[str, Any]) -> Settings:
    return data["settings"]


def _scryfall(data: dict[str, Any]) -> ScryfallClient:
    return data["scryfall"]


def _sim_sem(data: dict[str, Any]) -> asyncio.Semaphore:
    return data["sim_semaphore"]


@router.message(CommandStart())
async def cmd_start(message: Message, **data: Any) -> None:
    session_factory = _session_factory(data)
    if message.from_user:
        async with session_factory() as session:
            await repo.upsert_user(session, message.from_user.id)
    await message.answer(
        "Welcome to <b>ManaCalc</b> — MTG Standard mana base analysis.\n\n" + HELP_TEXT,
        reply_markup=main_menu(),
    )


@router.message(Command("help"))
async def cmd_help(message: Message) -> None:
    await message.answer(HELP_TEXT, reply_markup=main_menu())


@router.message(Command("privacy"))
async def cmd_privacy(message: Message) -> None:
    await message.answer(PRIVACY_TEXT)


@router.message(Command("delete_my_data"))
async def cmd_delete(message: Message, **data: Any) -> None:
    if not message.from_user:
        return
    session_factory = _session_factory(data)
    async with session_factory() as session:
        n = await repo.delete_user_data(session, message.from_user.id)
    await message.answer(f"Deleted your stored data ({n} records).")


@router.message(Command("analyze"))
async def cmd_analyze(message: Message, state: FSMContext) -> None:
    await state.set_state(AnalyzeStates.waiting_deck)
    await message.answer(
        "Send your decklist as text or a file (.txt, .docx, .pdf, .rtf).\n"
        "Format is locked to <b>Standard</b>."
    )


@router.message(AnalyzeStates.waiting_deck, F.document)
async def on_deck_document(message: Message, state: FSMContext, bot: Bot, **data: Any) -> None:
    settings = _settings(data)
    doc = message.document
    if not doc:
        return
    if doc.file_size and doc.file_size > settings.max_upload_bytes:
        await message.answer(
            f"File too large (max {settings.max_upload_bytes // 1024} KB). "
            "Paste text or send a smaller file."
        )
        return
    file = await bot.get_file(doc.file_id)
    buf = await bot.download_file(file.file_path)  # type: ignore[arg-type]
    raw = buf.read() if buf else b""
    filename = doc.file_name or "deck.txt"
    parsed = parse_file_bytes(filename, raw)
    # Best-effort: reconstruct text from parsed lines for storage
    stored = "\n".join(
        f"{line.quantity} {line.name}"
        + ("" if line.board == "main" else "")
        for line in parsed.lines
    )
    if any(line.board == "side" for line in parsed.lines):
        main_lines = [f"{l.quantity} {l.name}" for l in parsed.lines if l.board == "main"]
        side_lines = [f"{l.quantity} {l.name}" for l in parsed.lines if l.board == "side"]
        stored = "\n".join(main_lines + ["Sideboard"] + side_lines)
    await _process_parsed(message, state, parsed, raw_text=stored, data=data)


@router.message(AnalyzeStates.waiting_deck, F.text)
async def on_deck_text(message: Message, state: FSMContext, **data: Any) -> None:
    text = message.text or ""
    if text.startswith("/"):
        return
    parsed = parse_decklist_text(text)
    await _process_parsed(message, state, parsed, raw_text=text, data=data)


async def _process_parsed(
    message: Message,
    state: FSMContext,
    parsed,
    raw_text: str,
    data: dict[str, Any],
) -> None:
    if not parsed.lines and parsed.errors:
        await message.answer("Could not parse decklist:\n" + "\n".join(parsed.errors[:5]))
        return
    if not parsed.lines:
        await message.answer("No cards found. Send lines like:\n<code>4 Lightning Bolt</code>")
        return

    await message.answer(f"Resolving {len(parsed.lines)} lines via Scryfall…")
    session_factory = _session_factory(data)
    scryfall = _scryfall(data)
    settings = _settings(data)

    async with session_factory() as session:
        resolver = CardResolver(session, scryfall)
        try:
            deck, report = await resolve_and_analyze(
                parsed, resolver, format_name=FormatName.STANDARD
            )
        except Exception as exc:  # noqa: BLE001
            log.exception("analyze_failed", error=str(exc))
            await message.answer(f"Analysis failed: {exc}")
            return

        if message.from_user:
            await repo.upsert_user(session, message.from_user.id)
            await repo.save_deck(
                session,
                message.from_user.id,
                raw_text=raw_text or message.text or "",
                deck_json=deck.to_serializable(),
                analysis_json=report.to_dict(),
                format_name=deck.format_name.value,
                archetype=deck.archetype.value,
            )

    await state.clear()
    await state.update_data(
        last_deck=deck.to_serializable(),
        last_analysis=report.to_dict(),
    )
    await message.answer(
        format_analysis_message(deck, report),
        reply_markup=archetype_keyboard(),
    )

    # Local advice snippet
    advice = await build_advice(settings, deck, report)
    await message.answer(advice)


@router.callback_query(F.data.startswith("arch:"))
async def on_archetype(callback: CallbackQuery, state: FSMContext, **data: Any) -> None:
    choice = (callback.data or "").split(":", 1)[-1]
    fsm_data = await state.get_data()
    deck_data = fsm_data.get("last_deck")
    if not deck_data and callback.from_user:
        session_factory = _session_factory(data)
        async with session_factory() as session:
            stored = await repo.get_latest_deck(session, callback.from_user.id)
            if stored:
                deck_data = stored.deck_json
    if not deck_data:
        await callback.answer("Analyze a deck first (/analyze).", show_alert=True)
        return
    if choice != "keep":
        try:
            arch = Archetype(choice)
        except ValueError:
            await callback.answer("Unknown archetype")
            return
        deck_data = dict(deck_data)
        deck_data["archetype"] = arch.value
        await state.update_data(last_deck=deck_data)
        if callback.from_user:
            session_factory = _session_factory(data)
            async with session_factory() as session:
                stored = await repo.get_latest_deck(session, callback.from_user.id)
                if stored:
                    stored.archetype = arch.value
                    stored.deck_json = deck_data
                    await session.commit()
        await callback.message.answer(f"Archetype set to <b>{arch.value}</b>.")  # type: ignore[union-attr]
    await callback.answer()


@router.message(Command("simulate"))
async def cmd_simulate(message: Message, state: FSMContext, **data: Any) -> None:
    deck = await _load_deck(message, state, data)
    if not deck:
        await message.answer("No deck saved. Run /analyze first.")
        return
    await message.answer(
        f"Simulate mana for <b>{deck.main_size}</b> cards. Choose parameters:",
        reply_markup=simulate_keyboard(),
    )


@router.callback_query(F.data.startswith("sim:"))
async def on_sim(callback: CallbackQuery, state: FSMContext, **data: Any) -> None:
    parts = (callback.data or "").split(":")
    # sim:otp:5000
    if len(parts) != 3:
        await callback.answer("Bad params")
        return
    _, side, runs_s = parts
    settings = _settings(data)
    try:
        runs = int(runs_s)
    except ValueError:
        await callback.answer("Bad run count")
        return
    runs = max(100, min(runs, settings.sim_max_runs))
    otp = side == "otp"

    deck = await _load_deck_from_callback(callback, state, data)
    if not deck:
        await callback.answer("Analyze a deck first.", show_alert=True)
        return

    await callback.answer()
    status = await callback.message.answer(  # type: ignore[union-attr]
        f"Running {runs} simulations ({'OTP' if otp else 'OTD'})…"
    )

    fsm_data = await state.get_data()
    analysis = fsm_data.get("last_analysis") or {}
    karsten = analysis.get("karsten_lands")
    if karsten is None and callback.from_user:
        session_factory = _session_factory(data)
        async with session_factory() as session:
            stored = await repo.get_latest_deck(session, callback.from_user.id)
            if stored and stored.analysis_json:
                karsten = stored.analysis_json.get("karsten_lands")

    cfg = SimConfig(runs=runs, on_the_play=otp, seed=None)
    sem = _sim_sem(data)

    async with sem:
        result = await asyncio.to_thread(run_simulation, deck, cfg, karsten)

    await state.update_data(last_sim=result.to_dict())
    try:
        await status.edit_text(format_sim_message(result))
    except Exception:  # noqa: BLE001
        await callback.message.answer(format_sim_message(result))  # type: ignore[union-attr]


@router.message(Command("lands"))
async def cmd_lands(message: Message, state: FSMContext, **data: Any) -> None:
    deck = await _load_deck(message, state, data)
    colors: list[str] = []
    if deck:
        from app.analysis import analyze_deck

        report = analyze_deck(deck)
        colors = report.color_identity

    session_factory = _session_factory(data)
    scryfall = _scryfall(data)
    async with session_factory() as session:
        catalog = LandCatalogService(session, scryfall)
        n = await catalog.count()
        if n == 0:
            await message.answer("Land catalog empty — syncing from Scryfall (may take a minute)…")
            try:
                n = await catalog.sync_standard_lands()
            except Exception as exc:  # noqa: BLE001
                await message.answer(f"Sync failed: {exc}")
                return
            await message.answer(f"Synced {n} Standard lands.")
        entries = await catalog.suggest_for_colors(colors, limit=30)
    await message.answer(format_lands_message(entries, colors))


@router.message(Command("advice"))
async def cmd_advice(message: Message, state: FSMContext, **data: Any) -> None:
    settings = _settings(data)
    deck = await _load_deck(message, state, data)
    if not deck:
        await message.answer("No deck saved. Run /analyze first.")
        return
    report = analyze_deck(deck)
    fsm = await state.get_data()
    sim = None
    if fsm.get("last_sim"):
        from app.simulation import SimResult

        d = fsm["last_sim"]
        sim = SimResult(
            runs=d["runs"],
            on_the_play=d["on_the_play"],
            land_drop_rate={int(k): v for k, v in d["land_drop_rate"].items()},
            avg_lands_in_hand_opener=d["avg_lands_in_hand_opener"],
            keep_rate_by_size={int(k): v for k, v in d["keep_rate_by_size"].items()},
            cast_on_curve=d["cast_on_curve"],
            miss_land_drop_by_turn={int(k): v for k, v in d["miss_land_drop_by_turn"].items()},
            recommended_note=d["recommended_note"],
            karsten_lands=d.get("karsten_lands"),
            current_lands=d.get("current_lands", 0),
        )
    text = await build_advice(settings, deck, report, sim)
    await message.answer(text)


@router.message(Command("sync_lands"))
async def cmd_sync_lands(message: Message, **data: Any) -> None:
    settings = _settings(data)
    if not message.from_user or message.from_user.id not in settings.admin_ids:
        await message.answer("Admin only.")
        return
    session_factory = _session_factory(data)
    scryfall = _scryfall(data)
    await message.answer("Syncing Standard lands…")
    async with session_factory() as session:
        catalog = LandCatalogService(session, scryfall)
        n = await catalog.sync_standard_lands()
    await message.answer(f"Done. {n} lands in catalog.")


async def _load_deck(
    message: Message, state: FSMContext, data: dict[str, Any]
) -> Deck | None:
    fsm = await state.get_data()
    if fsm.get("last_deck"):
        return Deck.from_serializable(fsm["last_deck"])
    if not message.from_user:
        return None
    session_factory = _session_factory(data)
    async with session_factory() as session:
        stored = await repo.get_latest_deck(session, message.from_user.id)
        if stored and stored.deck_json:
            await state.update_data(
                last_deck=stored.deck_json,
                last_analysis=stored.analysis_json,
            )
            return Deck.from_serializable(stored.deck_json)
    return None


async def _load_deck_from_callback(
    callback: CallbackQuery, state: FSMContext, data: dict[str, Any]
) -> Deck | None:
    fsm = await state.get_data()
    if fsm.get("last_deck"):
        return Deck.from_serializable(fsm["last_deck"])
    if not callback.from_user:
        return None
    session_factory = _session_factory(data)
    async with session_factory() as session:
        stored = await repo.get_latest_deck(session, callback.from_user.id)
        if stored and stored.deck_json:
            return Deck.from_serializable(stored.deck_json)
    return None


def setup_router() -> Router:
    return router
