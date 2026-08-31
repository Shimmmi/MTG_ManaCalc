from __future__ import annotations

import asyncio
from typing import Any

from aiogram import Bot, Dispatcher, F, Router
from aiogram.exceptions import TelegramBadRequest, TelegramNetworkError
from aiogram.filters import Command, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message, User
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.advice import build_advice
from app.analysis import (
    analyze_deck,
    format_analysis_message,
    resolve_and_analyze,
)
from app.bot.keyboards import (
    adjust_keyboard,
    ai_advice_keyboard,
    analyze_mode_keyboard,
    archetype_keyboard,
    main_menu,
    model_picker_keyboard,
    reasoning_model_keyboard,
    set_picker_keyboard,
    simulate_keyboard,
    simulate_result_keyboard,
    sync_cards_keyboard,
)
from app.bot.states import AnalyzeStates, BydStates, AnalyzeCardStates
from app.catalog import LandCatalogService
from app.config import Settings
from app.db import repo
from app.domain import Archetype, Deck, FormatName
from app.ingest import parse_decklist_text, parse_file_bytes
from app.logging_setup import get_logger
from app.scryfall import CardResolver, ScryfallClient
from app.simulation import SimConfig, SimResult, format_sim_message, run_simulation

log = get_logger(__name__)
router = Router(name="main")

def help_text(settings: Settings | None = None) -> str:
    builder = bool(settings and settings.enable_manabase_builder)
    scenario = (
        "1. /analyze — загрузить колоду (текст, файл, список без количеств)\n"
        "2. /simulate — OTP/OTD · 5k/10k · промахи curve / color / tapped\n"
        "3. ИИ-разбор симуляции (если включён AI) — без подбора земель\n"
        "4. /export — Arena"
    )
    extra_cmds = ""
    if builder:
        scenario += "\n5. /adjust · /lands · /byd — подбор манабазы (опционально)"
        extra_cmds = (
            "/adjust — хирургия манабазы\n"
            "/lands — добрать земли к текущей колоде\n"
            "/byd — build your deck вокруг карты (нужен card intel)\n"
        )
    important = (
        "• После /analyze — детерминированный отчёт; ИИ интерпретирует симуляцию, "
        "не собирает колоду и не предлагает замены земель\n"
        "• Meta — magic.gg Standard ranked (+ paper tops); Spicerack shut down"
    )
    if builder:
        important = (
            "• После /analyze AI не предлагается (ротация); AI маны — в /adjust\n"
            "• Card intel + /byd опираются на каталог legal:standard\n"
            "• Meta — magic.gg Standard ranked (+ paper tops); Spicerack shut down"
        )
    return f"""\
<b>ManaCalc</b> — симуляция маны и ИИ-анализ (Standard)

<b>Сценарий</b>
{scenario}

<b>Команды</b>
/start — приветствие и это меню
/help — справка
/analyze — загрузка колоды (сет — админ)
/simulate — симуляция OTP/OTD, 5000 или 10000 игр
{extra_cmds}/export — экспорт в MTG Arena
/advice — локальные tips
/analyze_card Name — AI-разбор одной карты → БД (reasoning-модель)
/privacy — политика данных
/delete_my_data — удалить сохранённую колоду/профиль

<b>Админ</b>
Порядок sync: /sync_lands → /sync_cards → /sync_meta
/sync_lands — каталог земель Standard
/sync_cards — каталог legal:standard
/sync_meta — meta-ставки (magic.gg)
/analyze_set — high-reasoning анализ карт по сету (пикер + модель)
/cancel_analyze_set [SET|#id] — остановить running/pending job (после текущей карты)
/export_intel_md [SET] — выгрузить card intel из БД в docs/ (без AI)
Модели: ROUTERAI_REASONING_MODELS в .env

<b>Важно</b>
{important}
"""


HELP_TEXT = help_text()

PRIVACY_TEXT = """\
<b>Конфиденциальность</b>
Храним Telegram user id, последнюю колоду и card intelligence (анализы карт).
Удалить колоду/профиль: /delete_my_data

Карты — Scryfall. Meta — magic.gg.
Не связаны с Wizards of the Coast.
"""


def _session_factory(data: dict[str, Any]) -> async_sessionmaker[AsyncSession]:
    return data["session_factory"]


def _settings(data: dict[str, Any]) -> Settings:
    return data["settings"]


def _builder_enabled(data: dict[str, Any]) -> bool:
    return bool(_settings(data).enable_manabase_builder)


def _builder_disabled_message() -> str:
    return (
        "Подбор манабазы и генерация колод отключены. "
        "Загрузите список через /analyze и запустите /simulate."
    )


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
        "Добро пожаловать в <b>ManaCalc</b>.\n\n" + help_text(_settings(data)),
        reply_markup=main_menu(_builder_enabled(data)),
    )


@router.message(Command("help"))
async def cmd_help(message: Message, **data: Any) -> None:
    await message.answer(
        help_text(_settings(data)),
        reply_markup=main_menu(_builder_enabled(data)),
    )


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
async def cmd_analyze(message: Message, state: FSMContext, **data: Any) -> None:
    settings = _settings(data)
    show_set = bool(message.from_user and message.from_user.id in settings.admin_ids)
    await message.answer(
        "Что анализировать?",
        reply_markup=analyze_mode_keyboard(show_set=show_set),
    )


@router.callback_query(F.data.startswith("anlz:"))
async def on_analyze_mode(callback: CallbackQuery, state: FSMContext, **data: Any) -> None:
    try:
        await callback.answer()
    except TelegramBadRequest:
        pass
    if not callback.message:
        return
    action = (callback.data or "").split(":", 1)[-1]
    if action == "deck":
        await state.set_state(AnalyzeStates.waiting_deck)
        await callback.message.answer(
            "Пришлите деклист текстом или файлом (.txt, .docx, .pdf, .rtf).\n"
            "Форматы: Arena/MTGO, <code>4 Lightning Bolt</code>, "
            "<code>Lightning Bolt x4</code> или просто имена по строкам.\n"
            "Формат заблокирован на <b>Standard</b>."
        )
        return
    if action == "set":
        await _start_analyze_set(callback.message, state, data, from_user=callback.from_user)
        return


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
        await message.answer(
            "Карты не найдены. Примеры:\n"
            "<code>4 Lightning Bolt</code>\n"
            "<code>Lightning Bolt</code>\n"
            "<code>Shock x4</code>"
        )
        return

    await message.answer(f"Resolving {len(parsed.lines)} lines via Scryfall…")
    session_factory = _session_factory(data)
    scryfall = _scryfall(data)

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
    analysis_text = format_analysis_message(
        deck, report, include_builder_commands=_builder_enabled(data)
    )
    # Enrich with effective MV + composition from card intelligence
    try:
        from app.analysis.composition import analyze_composition, format_composition_message
        from app.intelligence import get_intelligence
        from app.meta import spell_rates_for_colors

        async with session_factory() as session:
            notes: list[str] = []
            intel_map = {}
            for e in deck.nonland_entries()[:40]:
                if not e.card.oracle_id:
                    continue
                intel = await get_intelligence(session, e.card.oracle_id)
                if not intel or intel.stale:
                    continue
                intel_map[e.card.oracle_id] = intel
                if abs(intel.effective_mv_typical - intel.printed_mv) >= 1.5:
                    notes.append(
                        f"{e.card.name}: effective MV ≈ {intel.effective_mv_typical:.1f} "
                        f"(printed {intel.printed_mv:.0f})"
                    )
            if notes:
                analysis_text += "\n\n<b>Effective MV (card intel)</b>\n"
                analysis_text += "\n".join(f"• {n}" for n in notes[:6])
            if intel_map:
                from app.catalog.standard_cards import StandardCatalogService

                svc = StandardCatalogService(session, scryfall)
                nonlands = {
                    r.name.split("//")[0].strip()
                    for r in await svc.all_legal()
                    if not r.is_land
                }
                rates = await spell_rates_for_colors(
                    session, report.color_identity, spell_whitelist=nonlands
                )
                deck_names = {
                    e.card.name.split("//")[0].strip() for e in deck.nonland_entries()
                }
                comp = analyze_composition(
                    deck,
                    intel_map,
                    archetype=deck.archetype,
                    spell_rates=rates,
                    deck_names=deck_names,
                )
                analysis_text += "\n\n" + format_composition_message(comp)
    except Exception:  # noqa: BLE001
        pass

    await message.answer(
        analysis_text,
        reply_markup=archetype_keyboard(),
    )
    if _builder_enabled(data):
        await message.answer(
            "Дальше: /simulate · /adjust · /byd · /export\n"
            "<i>AI-советы после загрузки отключены (модели устаревают по ротации). "
            "Используйте /adjust или /byd на базе каталога Standard.</i>"
        )
    else:
        await message.answer(
            "Дальше: /simulate (OTP/OTD · 5k/10k). "
            "ИИ разберёт результаты симуляции, без подбора земель."
        )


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
        await message.answer("Сначала выполните /analyze — нет сохранённой колоды.")
        return
    await message.answer(
        f"Симуляция маны для колоды на <b>{deck.main_size}</b> карт.\n"
        "<b>OTP</b> — ход первым (без добора на T1).\n"
        "<b>OTD</b> — ход вторым (с добором на T1).\n"
        "Выберите параметры:",
        reply_markup=simulate_keyboard(),
    )


@router.callback_query(F.data.startswith("sim:"))
async def on_sim(callback: CallbackQuery, state: FSMContext, **data: Any) -> None:
    # Answer immediately so Telegram spinner clears even if polling was delayed.
    try:
        await callback.answer()
    except TelegramBadRequest as exc:
        log.warning("callback_answer_failed", error=str(exc))

    parts = (callback.data or "").split(":")
    # sim:otp:5000
    if len(parts) != 3:
        if callback.message:
            await callback.message.answer("Некорректные параметры симуляции.")
        return
    _, side, runs_s = parts
    settings = _settings(data)
    try:
        runs = int(runs_s)
    except ValueError:
        if callback.message:
            await callback.message.answer("Некорректное число прогонов.")
        return
    runs = max(100, min(runs, settings.sim_max_runs))
    otp = side == "otp"
    side_label = "OTP (ход первым)" if otp else "OTD (ход вторым)"

    if not callback.message:
        return

    try:
        deck = await _load_deck_from_callback(callback, state, data)
        if not deck:
            await callback.message.answer("Сначала выполните /analyze — нет сохранённой колоды.")
            return

        status = await callback.message.answer(
            f"Запускаю <b>{runs}</b> симуляций ({side_label})…"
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
        text = format_sim_message(result)
        ai_on = bool(settings.enable_ai_advice and settings.effective_ai_api_key)
        kb = simulate_result_keyboard(ai_enabled=ai_on)
        try:
            if kb:
                await status.edit_text(text, reply_markup=kb)
            else:
                await status.edit_text(text)
        except TelegramBadRequest:
            await callback.message.answer(text, reply_markup=kb)
    except Exception as exc:  # noqa: BLE001
        log.exception("simulate_failed", error=str(exc))
        await callback.message.answer(f"Симуляция не удалась: {exc}")


@router.callback_query(F.data == "simai:go")
async def on_sim_ai(callback: CallbackQuery, state: FSMContext, **data: Any) -> None:
    try:
        await callback.answer()
    except TelegramBadRequest:
        pass
    if not callback.message:
        return
    settings = _settings(data)
    if not settings.enable_ai_advice or not settings.effective_ai_api_key:
        await callback.message.answer("ИИ-разбор выключен (ENABLE_AI_ADVICE / нет ключа).")
        return
    fsm = await state.get_data()
    sim_data = fsm.get("last_sim")
    if not sim_data:
        await callback.message.answer("Сначала выполните /simulate.")
        return
    deck = await _load_deck_from_callback(callback, state, data)
    if not deck:
        await callback.message.answer("Сначала выполните /analyze.")
        return
    if callback.from_user:
        session_factory = _session_factory(data)
        async with session_factory() as session:
            allowed = await _check_ai_usage(session, callback.from_user.id, settings)
            if not allowed:
                await callback.message.answer("Дневной лимит ИИ исчерпан.")
                return
    from app.ai.routerai import narrate_sim

    analysis = fsm.get("last_analysis") or {}
    status = await callback.message.answer("ИИ разбирает симуляцию…")
    try:
        text = await narrate_sim(
            settings,
            sim=sim_data,
            analysis=analysis,
            land_plugins=sim_data.get("land_plugins") or [],
        )
    except Exception as exc:  # noqa: BLE001
        log.exception("narrate_sim_failed", error=str(exc))
        await status.edit_text(f"ИИ-разбор не удался: {exc}")
        return
    if not text:
        await status.edit_text("ИИ не вернул разбор.")
        return
    try:
        await status.edit_text(text[:4000])
    except TelegramBadRequest:
        await callback.message.answer(text[:4000])


async def _check_ai_usage(session, telegram_id: int, settings: Settings) -> bool:
    from app.ai.routerai import check_and_increment_usage

    return await check_and_increment_usage(session, telegram_id, settings.ai_user_daily_limit)


@router.message(Command("lands"))
async def cmd_lands(message: Message, state: FSMContext, **data: Any) -> None:
    if not _builder_enabled(data):
        await message.answer(_builder_disabled_message())
        return
    deck = await _load_deck(message, state, data)
    if not deck:
        await message.answer("Сначала выполните /analyze.")
        return

    from app.catalog.manabase import build_manabase, format_manabase_messages
    from app.meta import land_rates_for_colors

    report = analyze_deck(deck)
    session_factory = _session_factory(data)
    scryfall = _scryfall(data)
    async with session_factory() as session:
        catalog_svc = LandCatalogService(session, scryfall)
        n = await catalog_svc.count()
        if n == 0:
            await message.answer(
                "Каталог земель пуст — синхронизация со Scryfall (может занять минуту)…"
            )
            try:
                n = await catalog_svc.sync_standard_lands()
            except Exception as exc:  # noqa: BLE001
                await message.answer(f"Sync failed: {exc}")
                return
            await message.answer(f"Synced {n} Standard lands.")
        catalog = await catalog_svc.all_legal()
        wl = {e.name.split("//")[0].strip() for e in catalog}
        meta_rates = await land_rates_for_colors(
            session, report.color_identity, land_whitelist=wl
        )

    plan = build_manabase(deck, report, catalog, meta_rates=meta_rates)
    for chunk in format_manabase_messages(deck, plan):
        await message.answer(chunk)


@router.message(Command("adjust"))
async def cmd_adjust(message: Message, state: FSMContext, **data: Any) -> None:
    if not _builder_enabled(data):
        await message.answer(_builder_disabled_message())
        return
    settings = _settings(data)
    deck = await _load_deck(message, state, data)
    if not deck:
        await message.answer("Сначала выполните /analyze.")
        return

    from app.analysis.mana_sources import analyze_mana_sources, format_mana_sources_full
    from app.catalog.manabase import (
        format_decklist_from_diff,
        format_diff_message,
        surgical_adjust,
    )
    from app.meta import land_rates_for_colors

    report = analyze_deck(deck)
    session_factory = _session_factory(data)
    scryfall = _scryfall(data)
    async with session_factory() as session:
        catalog_svc = LandCatalogService(session, scryfall)
        if await catalog_svc.count() == 0:
            await message.answer("Синхронизация каталога земель…")
            try:
                await catalog_svc.sync_standard_lands()
            except Exception as exc:  # noqa: BLE001
                await message.answer(f"Sync failed: {exc}")
                return
        catalog = await catalog_svc.all_legal()
        wl = {e.name.split("//")[0].strip() for e in catalog}
        meta_rates = await land_rates_for_colors(
            session, report.color_identity, land_whitelist=wl
        )

    sources = analyze_mana_sources(deck)
    diff = surgical_adjust(deck, report, catalog, meta_rates=meta_rates)
    await state.update_data(
        last_diff=diff.to_dict(),
        last_adjust_deck=deck.to_serializable(),
        candidate_whitelist=diff.candidate_whitelist,
    )

    await message.answer(format_mana_sources_full(sources))
    deck_text = format_decklist_from_diff(deck, diff)
    text = (
        format_diff_message(diff)
        + f"\n\n<b>Предложенный деклист</b>\n<pre>"
        + deck_text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
        + "</pre>"
    )
    # Split if too long
    if len(text) > 4000:
        await message.answer(format_diff_message(diff))
        await message.answer(
            f"<b>Предложенный деклист</b>\n<pre>"
            + deck_text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
            + "</pre>",
            reply_markup=adjust_keyboard(ai_enabled=settings.enable_ai_advice),
        )
    else:
        await message.answer(
            text,
            reply_markup=adjust_keyboard(ai_enabled=settings.enable_ai_advice),
        )


@router.callback_query(F.data.startswith("adj:"))
async def on_adjust_cb(callback: CallbackQuery, state: FSMContext, **data: Any) -> None:
    try:
        await callback.answer()
    except TelegramBadRequest:
        pass
    if not callback.message:
        return
    action = (callback.data or "").split(":", 1)[-1]
    settings = _settings(data)
    fsm = await state.get_data()

    if action == "model":
        models = settings.routerai_models or [settings.effective_ai_model]
        await state.update_data(model_choices=models)
        await callback.message.answer(
            "Выберите модель RouterAI:",
            reply_markup=model_picker_keyboard(models),
        )
        return

    if action == "back":
        await callback.message.answer(
            "Действия:",
            reply_markup=adjust_keyboard(ai_enabled=settings.enable_ai_advice),
        )
        return

    deck = await _load_deck_from_callback(callback, state, data)
    if not deck:
        await callback.message.answer("Сначала /analyze.")
        return

    if action == "apply":
        from app.catalog.manabase import ManabaseDiff, apply_diff_to_deck

        raw = fsm.get("last_diff")
        if not raw:
            await callback.message.answer("Нет diff — снова /adjust.")
            return
        diff = ManabaseDiff(
            keeps=[tuple(x) for x in raw.get("keeps", [])],  # type: ignore[misc]
            cuts=[tuple(x) for x in raw.get("cuts", [])],  # type: ignore[misc]
            adds=[tuple(x) for x in raw.get("adds", [])],  # type: ignore[misc]
            target_lands=raw.get("target_lands", 0),
            karsten_lands=raw.get("karsten_lands", 0),
            notes=list(raw.get("notes") or []),
            resulting_lands=[tuple(x) for x in raw.get("resulting_lands", [])],  # type: ignore[misc]
            candidate_whitelist=list(raw.get("candidate_whitelist") or []),
        )
        adjusted = apply_diff_to_deck(deck, diff)
        await state.update_data(
            last_deck=adjusted.to_serializable(),
            last_adjusted_deck=adjusted.to_serializable(),
        )
        if callback.from_user:
            session_factory = _session_factory(data)
            async with session_factory() as session:
                await repo.save_deck(
                    session,
                    callback.from_user.id,
                    raw_text="",
                    deck_json=adjusted.to_serializable(),
                    analysis_json=analyze_deck(adjusted).to_dict(),
                    format_name=adjusted.format_name.value,
                    archetype=adjusted.archetype.value,
                )
        await callback.message.answer(
            f"Применено. Main ≈ {adjusted.main_size}. Можно /simulate или /export."
        )
        return

    if action == "rewrite":
        from app.catalog.manabase import format_manabase_messages, rewrite_manabase
        from app.meta import land_rates_for_colors

        report = analyze_deck(deck)
        session_factory = _session_factory(data)
        scryfall = _scryfall(data)
        async with session_factory() as session:
            catalog_svc = LandCatalogService(session, scryfall)
            catalog = await catalog_svc.all_legal()
            wl = {e.name.split("//")[0].strip() for e in catalog}
            meta_rates = await land_rates_for_colors(
                session, report.color_identity, land_whitelist=wl
            )
        plan = rewrite_manabase(deck, report, catalog, meta_rates=meta_rates)
        await state.update_data(last_plan=plan.picks, last_plan_mode="rewrite")
        for chunk in format_manabase_messages(deck, plan):
            await callback.message.answer(chunk)
        # Build adjusted deck from rewrite
        from app.catalog.manabase import ManabaseDiff, apply_diff_to_deck

        diff = ManabaseDiff(
            resulting_lands=list(plan.picks),
            target_lands=plan.target_lands,
            karsten_lands=plan.karsten_lands,
            notes=plan.notes,
            candidate_whitelist=list(wl),
            adds=list(plan.picks),
        )
        adjusted = apply_diff_to_deck(deck, diff)
        await state.update_data(
            last_adjusted_deck=adjusted.to_serializable(),
            last_diff=diff.to_dict(),
        )
        await callback.message.answer(
            "Rewrite готов. Нажмите «Применить», чтобы сохранить, или /export.",
            reply_markup=adjust_keyboard(ai_enabled=settings.enable_ai_advice),
        )
        return

    if action == "export":
        await _send_arena_export(callback.message, state, data, prefer_adjusted=True)
        return

    if action == "ai":
        await _run_adjust_ai(callback.message, state, data, deck)
        return


@router.callback_query(F.data.startswith("model:"))
async def on_model_pick(callback: CallbackQuery, state: FSMContext, **data: Any) -> None:
    try:
        await callback.answer()
    except TelegramBadRequest:
        pass
    settings = _settings(data)
    fsm = await state.get_data()
    models = fsm.get("model_choices") or settings.routerai_models
    try:
        idx = int((callback.data or "").split(":")[-1])
        model = models[idx]
    except (ValueError, IndexError, TypeError):
        if callback.message:
            await callback.message.answer("Некорректная модель.")
        return
    await state.update_data(preferred_model=model)
    if callback.message:
        await callback.message.answer(
            f"Модель: <code>{model}</code>",
            reply_markup=adjust_keyboard(ai_enabled=settings.enable_ai_advice),
        )


async def _run_adjust_ai(
    message: Message,
    state: FSMContext,
    data: dict[str, Any],
    deck: Deck,
) -> None:
    settings = _settings(data)
    if not settings.enable_ai_advice:
        await message.answer("AI выключен (ENABLE_AI_ADVICE).")
        return
    if not message.from_user:
        return
    session_factory = _session_factory(data)
    async with session_factory() as session:
        from app.ai.routerai import check_and_increment_usage, narrate_adjust

        ok = await check_and_increment_usage(
            session, message.from_user.id, settings.ai_user_daily_limit
        )
        if not ok:
            await message.answer("Дневной лимит AI исчерпан.")
            return

    fsm = await state.get_data()
    report = analyze_deck(deck)
    from app.analysis.mana_sources import analyze_mana_sources

    sources = analyze_mana_sources(deck)
    whitelist = list(fsm.get("candidate_whitelist") or [])
    model = fsm.get("preferred_model")
    status = await message.answer("Генерирую AI-разбор…")
    text, swaps, rejected = await narrate_adjust(
        settings,
        model=model,
        context={
            "analysis": report.to_dict(),
            "mana_sources": sources.to_dict(),
            "diff": fsm.get("last_diff"),
            "archetype": report.archetype.value,
        },
        whitelist=whitelist,
    )
    if not text:
        await status.edit_text("AI недоступен — используйте детерминированный diff выше.")
        return
    if swaps:
        text += "\n\n<b>AI swaps (validated)</b>\n"
        text += "\n".join(
            f"• −{s.get('cut') or '—'} → +{s.get('qty')} {s.get('add')}" for s in swaps[:8]
        )
        await state.update_data(last_ai_swaps=swaps)
        markup = ai_advice_keyboard()
    else:
        await state.update_data(last_ai_swaps=[])
        markup = None
    try:
        await status.edit_text(text[:4000], reply_markup=markup)
    except TelegramBadRequest:
        await message.answer(text[:4000], reply_markup=markup)


@router.callback_query(F.data.startswith("aiadv:"))
async def on_ai_advice(callback: CallbackQuery, state: FSMContext, **data: Any) -> None:
    try:
        await callback.answer()
    except TelegramBadRequest:
        pass
    if not callback.message:
        return
    action = (callback.data or "").split(":", 1)[-1]
    fsm = await state.get_data()

    if action == "reject":
        await state.update_data(last_ai_swaps=[])
        try:
            await callback.message.edit_reply_markup(reply_markup=None)
        except TelegramBadRequest:
            pass
        await callback.message.answer("AI-советы отклонены.")
        return

    if action != "accept":
        return

    swaps = list(fsm.get("last_ai_swaps") or [])
    if not swaps:
        await callback.message.answer("Нет сохранённых AI swaps — снова AI-разбор.")
        return

    deck = await _load_deck_from_callback(callback, state, data)
    if not deck:
        await callback.message.answer("Сначала /analyze.")
        return

    from app.catalog.manabase import apply_ai_swaps

    # Resolve add names not already in the deck
    need_names: list[str] = []
    deck_names = {e.card.name.split("//")[0].strip().lower() for e in deck.mainboard}
    for s in swaps:
        add = str(s.get("add") or "").strip()
        if add and add.split("//")[0].strip().lower() not in deck_names:
            need_names.append(add)

    card_by_name: dict[str, Any] = {}
    if need_names:
        session_factory = _session_factory(data)
        scryfall = _scryfall(data)
        async with session_factory() as session:
            resolver = CardResolver(session, scryfall)
            resolved, _unresolved = await resolver.resolve_names(need_names)
            for name, card in resolved.items():
                card_by_name[name] = card

    adjusted = apply_ai_swaps(deck, swaps, card_by_name=card_by_name)
    await state.update_data(
        last_deck=adjusted.to_serializable(),
        last_adjusted_deck=adjusted.to_serializable(),
        last_ai_swaps=[],
    )
    if callback.from_user:
        session_factory = _session_factory(data)
        async with session_factory() as session:
            await repo.save_deck(
                session,
                callback.from_user.id,
                raw_text="",
                deck_json=adjusted.to_serializable(),
                analysis_json=analyze_deck(adjusted).to_dict(),
                format_name=adjusted.format_name.value,
                archetype=adjusted.archetype.value,
            )
    try:
        await callback.message.edit_reply_markup(reply_markup=None)
    except TelegramBadRequest:
        pass
    await callback.message.answer(
        f"AI swaps применены. Main ≈ {adjusted.main_size}. "
        "Можно /simulate или /export."
    )


@router.message(Command("export"))
async def cmd_export(message: Message, state: FSMContext, **data: Any) -> None:
    await _send_arena_export(message, state, data, prefer_adjusted=True)


async def _send_arena_export(
    message: Message,
    state: FSMContext,
    data: dict[str, Any],
    *,
    prefer_adjusted: bool,
) -> None:
    from aiogram.types import BufferedInputFile

    from app.export.arena import build_arena_export

    fsm = await state.get_data()
    deck = None
    if prefer_adjusted and fsm.get("last_adjusted_deck"):
        deck = Deck.from_serializable(fsm["last_adjusted_deck"])
    if deck is None:
        if fsm.get("last_deck"):
            deck = Deck.from_serializable(fsm["last_deck"])
    if deck is None and message.from_user:
        session_factory = _session_factory(data)
        async with session_factory() as session:
            stored = await repo.get_latest_deck(session, message.from_user.id)
            if stored and stored.deck_json:
                deck = Deck.from_serializable(stored.deck_json)
    if not deck:
        await message.answer("Нет колоды. Сначала /analyze.")
        return

    scryfall = _scryfall(data)
    text = await build_arena_export(deck, scryfall)
    if len(text) < 3500:
        await message.answer(
            "<b>MTG Arena</b>\n<pre>"
            + text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
            + "</pre>"
        )
    else:
        await message.answer_document(
            BufferedInputFile(text.encode("utf-8"), filename="deck_arena.txt"),
            caption="MTG Arena decklist",
        )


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
        sim = SimResult.from_dict(d)
    # Local-only by default (no free-form AI inventing rotated cards)
    text = await build_advice(settings, deck, report, sim, allow_ai=False)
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


@router.message(Command("sync_cards"))
async def cmd_sync_cards(message: Message, **data: Any) -> None:
    settings = _settings(data)
    if not message.from_user or message.from_user.id not in settings.admin_ids:
        await message.answer("Admin only.")
        return
    await message.answer("Syncing legal:standard cards from Scryfall (может занять минуту)…")
    await _run_sync_cards(message, data)


async def _run_sync_cards(message: Message, data: dict[str, Any]) -> None:
    from app.catalog.standard_cards import StandardCatalogService
    from app.intelligence import mark_stale_outside_catalog

    session_factory = _session_factory(data)
    scryfall = _scryfall(data)
    async with session_factory() as session:
        svc = StandardCatalogService(session, scryfall)
        try:
            snap = await svc.sync_standard_cards()
            stale = await mark_stale_outside_catalog(session)
        except Exception as exc:  # noqa: BLE001
            await message.answer(f"Sync failed: {exc}")
            return
    await message.answer(
        f"Standard catalog: <b>{snap.card_count}</b> cards "
        f"(snapshot #{snap.id}). Stale intel marked: {stale}."
    )


@router.callback_query(F.data == "sync:cards")
async def on_sync_cards_button(callback: CallbackQuery, **data: Any) -> None:
    settings = _settings(data)
    if not callback.from_user or callback.from_user.id not in settings.admin_ids:
        try:
            await callback.answer("Admin only.", show_alert=True)
        except TelegramBadRequest:
            pass
        return
    try:
        await callback.answer()
    except TelegramBadRequest:
        pass
    if not callback.message:
        return
    await callback.message.answer(
        "Syncing legal:standard cards from Scryfall (может занять минуту)…"
    )
    await _run_sync_cards(callback.message, data)


@router.message(Command("sync_meta"))
async def cmd_sync_meta(message: Message, **data: Any) -> None:
    settings = _settings(data)
    if not message.from_user or message.from_user.id not in settings.admin_ids:
        await message.answer("Admin only.")
        return
    from app.meta import sync_meta

    await message.answer("Syncing Standard meta from magic.gg…")
    session_factory = _session_factory(data)
    try:
        async with session_factory() as session:
            snap = await sync_meta(
                session, settings, locked_by=f"admin:{message.from_user.id}"
            )
        await message.answer(
            f"Meta sync {snap.status}: {snap.num_decks} decks "
            f"(source {snap.source}, lookback {snap.lookback_days}d)."
        )
    except Exception as exc:  # noqa: BLE001
        from app.meta.spicerack import format_http_error

        if isinstance(exc, RuntimeError) and str(exc).strip():
            err_text = str(exc).strip()
        else:
            err_text = format_http_error(
                exc, host_hint=settings.magicgg_base_url or "magic.gg"
            )
        await message.answer(f"Meta sync failed: {err_text}")


@router.message(Command("export_intel_md"))
async def cmd_export_intel_md(message: Message, **data: Any) -> None:
    """Dump existing card_intelligence from DB to docs/ Markdown (no AI)."""
    settings = _settings(data)
    if not message.from_user or message.from_user.id not in settings.admin_ids:
        await message.answer("Admin only.")
        return
    parts = (message.text or "").split(maxsplit=1)
    set_code = parts[1].strip().upper() if len(parts) >= 2 and parts[1].strip() else None
    from app.intelligence.markdown_export import export_intelligence_to_markdown

    status = await message.answer(
        f"Экспорт card intel → MD"
        + (f" (сет <b>{set_code}</b>)" if set_code else " (все сеты)")
        + "…"
    )
    session_factory = _session_factory(data)
    try:
        async with session_factory() as session:
            result = await export_intelligence_to_markdown(
                session,
                set_code=set_code,
                docs_root=settings.card_intel_docs_dir,
            )
        sets_bit = ", ".join(
            f"{code}={n}" for code, n in sorted(result.sets.items())[:12]
        )
        if len(result.sets) > 12:
            sets_bit += f" …(+{len(result.sets) - 12})"
        await status.edit_text(
            f"MD export ok: written <b>{result.written}</b>"
            f", skipped_stale {result.skipped_stale}"
            f", no_catalog {result.missing_catalog}"
            f", errors {len(result.errors)}.\n"
            f"Sets: {sets_bit or '—'}\n"
            f"<code>{settings.card_intel_docs_dir}</code>"
        )
    except Exception as exc:  # noqa: BLE001
        log.exception("export_intel_md_failed")
        await status.edit_text(f"MD export failed: {exc}")


async def _start_analyze_set(
    message: Message,
    state: FSMContext,
    data: dict[str, Any],
    *,
    from_user: User | None = None,
) -> None:
    settings = _settings(data)
    user = from_user or message.from_user
    if not user or user.id not in settings.admin_ids:
        await message.answer("Admin only.")
        return
    from app.catalog.standard_cards import StandardCatalogService

    try:
        session_factory = _session_factory(data)
        scryfall = _scryfall(data)
        async with session_factory() as session:
            svc = StandardCatalogService(session, scryfall)
            if await svc.count() == 0:
                await message.answer(
                    "Каталог Standard пуст.\n"
                    "Сначала синхронизируйте карты (/sync_cards), "
                    "затем снова /analyze_set.",
                    reply_markup=sync_cards_keyboard(),
                )
                return
            codes = await svc.set_codes()
        if not codes:
            await message.answer(
                "Нет set codes в каталоге.\n"
                "Запустите /sync_cards и повторите /analyze_set.",
                reply_markup=sync_cards_keyboard(),
            )
            return
        models = settings.routerai_reasoning_models or [settings.routerai_reasoning_model]
        await state.update_data(aset_models=models, aset_codes=codes)
        await message.answer(
            "Выберите сет для high-reasoning анализа карт:",
            reply_markup=set_picker_keyboard(codes),
        )
    except Exception as exc:  # noqa: BLE001
        log.exception("analyze_set_failed")
        await message.answer(f"Ошибка /analyze_set: {exc}")


@router.message(Command("analyze_set"))
async def cmd_analyze_set(message: Message, state: FSMContext, **data: Any) -> None:
    await _start_analyze_set(message, state, data)


@router.callback_query(F.data.startswith("asetpage:"))
async def on_analyze_set_page(callback: CallbackQuery, state: FSMContext, **data: Any) -> None:
    settings = _settings(data)
    if not callback.from_user or callback.from_user.id not in settings.admin_ids:
        try:
            await callback.answer("Admin only.", show_alert=True)
        except TelegramBadRequest:
            pass
        return
    raw = (callback.data or "").split(":", 1)[-1]
    if raw == "noop":
        try:
            await callback.answer()
        except TelegramBadRequest:
            pass
        return
    try:
        page = int(raw)
    except ValueError:
        try:
            await callback.answer()
        except TelegramBadRequest:
            pass
        return
    codes = (await state.get_data()).get("aset_codes") or []
    try:
        await callback.answer()
    except TelegramBadRequest:
        pass
    if callback.message:
        try:
            await callback.message.edit_reply_markup(
                reply_markup=set_picker_keyboard(codes, page=page)
            )
        except TelegramBadRequest:
            await callback.message.answer(
                "Выберите сет:",
                reply_markup=set_picker_keyboard(codes, page=page),
            )


@router.callback_query(F.data.startswith("aset:"))
async def on_analyze_set_pick(callback: CallbackQuery, state: FSMContext, **data: Any) -> None:
    settings = _settings(data)
    if not callback.from_user or callback.from_user.id not in settings.admin_ids:
        try:
            await callback.answer("Admin only.", show_alert=True)
        except TelegramBadRequest:
            pass
        return
    try:
        await callback.answer()
    except TelegramBadRequest:
        pass
    set_code = (callback.data or "").split(":", 1)[-1].upper()
    await state.update_data(aset_code=set_code)
    models = (await state.get_data()).get("aset_models") or [
        settings.routerai_reasoning_model
    ]
    if callback.message:
        await callback.message.answer(
            f"Сет <b>{set_code}</b>. Выберите reasoning-модель:",
            reply_markup=reasoning_model_keyboard(models),
        )


@router.callback_query(F.data.startswith("rmodel:"))
async def on_reasoning_model(callback: CallbackQuery, state: FSMContext, **data: Any) -> None:
    settings = _settings(data)
    if not callback.from_user or callback.from_user.id not in settings.admin_ids:
        try:
            await callback.answer("Admin only.", show_alert=True)
        except TelegramBadRequest:
            pass
        return
    try:
        await callback.answer()
    except TelegramBadRequest:
        pass
    if not callback.message:
        return
    fsm = await state.get_data()
    models = fsm.get("aset_models") or [settings.routerai_reasoning_model]
    set_code = fsm.get("aset_code")
    if not set_code:
        await callback.message.answer("Сначала выберите сет (/analyze_set).")
        return
    try:
        idx = int((callback.data or "").split(":")[-1])
        model = models[idx]
    except (ValueError, IndexError, TypeError):
        await callback.message.answer("Некорректная модель.")
        return

    from app.catalog.standard_cards import StandardCatalogService
    from app.intelligence import (
        CatalogCardRef,
        create_set_job,
        find_resumable_set_job,
        run_set_job,
    )

    session_factory = _session_factory(data)
    scryfall = _scryfall(data)
    status = await callback.message.answer(
        f"Запуск анализа сета <b>{set_code}</b> моделью <code>{model}</code>…"
    )

    async with session_factory() as session:
        svc = StandardCatalogService(session, scryfall)
        cards = await svc.cards_in_set(set_code)
        cards = sorted(cards, key=lambda c: (c.is_land, c.name))
        if not cards:
            await status.edit_text(f"В сете {set_code} нет карт в каталоге.")
            return
        refs = [CatalogCardRef.from_catalog(c) for c in cards]
        existing = await find_resumable_set_job(session, set_code, model=model)
        if existing is not None:
            job = existing
            # Keep total aligned with current catalog size
            if job.total != len(refs):
                job.total = len(refs)
                await session.commit()
            resumed = True
        else:
            job = await create_set_job(
                session,
                set_code,
                model=model,
                created_by=callback.from_user.id,
                cards=refs,
            )
            resumed = False
        job_id = job.id
        job_total = job.total

    if resumed:
        try:
            await status.edit_text(
                f"Продолжаю job #{job_id} {set_code}: "
                f"было {job.done_count}/{job_total} — пропускаю готовые, дальше AI…"
            )
        except TelegramBadRequest:
            pass

    async def progress(j, *, skipped_existing: int = 0) -> None:
        try:
            skip_bit = f" · skip {skipped_existing}" if skipped_existing else ""
            await status.edit_text(
                f"Job #{j.id} {set_code}: {j.done_count}/{j.total} "
                f"(fail {j.failed_count}){skip_bit} · last {j.cursor_name}"
            )
        except (TelegramBadRequest, TelegramNetworkError):
            pass
        except Exception:  # noqa: BLE001 — UX must never abort analyze_set
            pass

    job = await run_set_job(
        session_factory, settings, job_id, refs, progress_cb=progress
    )
    skipped = int(getattr(job, "skipped_existing", 0) or 0)
    try:
        if job.status == "cancelled":
            await status.edit_text(
                f"Остановлено job #{job.id} {set_code}: done {job.done_count}, "
                f"failed {job.failed_count}, skipped_existing {skipped}, total {job_total}."
            )
        elif job.status == "failed":
            err = (job.error or "RouterAI billing/auth").strip()
            await status.edit_text(
                f"Ошибка job #{job.id} {set_code}: {err}\n"
                f"done {job.done_count}, failed {job.failed_count}, "
                f"skipped_existing {skipped}, total {job_total}. "
                f"Пополните баланс RouterAI и повторите /analyze_set."
            )
        else:
            await status.edit_text(
                f"Готово job #{job.id}: done {job.done_count}, failed {job.failed_count}, "
                f"skipped_existing {skipped}, total {job_total}."
            )
    except (TelegramBadRequest, TelegramNetworkError):
        pass


@router.message(Command("cancel_analyze_set"))
async def cmd_cancel_analyze_set(message: Message, **data: Any) -> None:
    settings = _settings(data)
    if not message.from_user or message.from_user.id not in settings.admin_ids:
        await message.answer("Admin only.")
        return
    from app.intelligence import cancel_set_jobs

    parts = (message.text or "").split()
    arg = parts[1].strip() if len(parts) >= 2 else ""
    job_id: int | None = None
    set_code: str | None = None
    if arg.startswith("#") and arg[1:].isdigit():
        job_id = int(arg[1:])
    elif arg.isdigit():
        job_id = int(arg)
    elif arg:
        set_code = arg.upper()

    session_factory = _session_factory(data)
    async with session_factory() as session:
        jobs = await cancel_set_jobs(session, set_code=set_code, job_id=job_id)
    if not jobs:
        scope = (
            f"#{job_id}"
            if job_id is not None
            else (set_code or "все pending/running")
        )
        await message.answer(f"Нет активных analyze_set job ({scope}).")
        return
    lines = ["Остановка analyze_set — job помечен cancelled (выйдет после текущей карты):"]
    for j in jobs[:10]:
        lines.append(
            f"• #{j.id} {j.set_code} · {j.done_count}/{j.total} · {j.model}"
        )
    if len(jobs) > 10:
        lines.append(f"…ещё {len(jobs) - 10}")
    await message.answer("\n".join(lines))


@router.message(Command("analyze_card"))
async def cmd_analyze_card(message: Message, state: FSMContext, **data: Any) -> None:
    parts = (message.text or "").split(maxsplit=1)
    if len(parts) >= 2 and parts[1].strip():
        await _run_analyze_card(message, data, parts[1].strip())
        return
    await state.set_state(AnalyzeCardStates.waiting_card)
    await message.answer("Введите точное английское имя карты для AI-разбора в БД:")


@router.message(AnalyzeCardStates.waiting_card, F.text)
async def on_analyze_card_name(message: Message, state: FSMContext, **data: Any) -> None:
    text = (message.text or "").strip()
    if text.startswith("/"):
        return
    await state.clear()
    await _run_analyze_card(message, data, text)


async def _run_analyze_card(message: Message, data: dict[str, Any], name: str) -> None:
    settings = _settings(data)
    session_factory = _session_factory(data)
    scryfall = _scryfall(data)

    if message.from_user and message.from_user.id not in settings.admin_ids:
        async with session_factory() as session:
            from app.ai.routerai import check_and_increment_usage

            ok = await check_and_increment_usage(
                session, message.from_user.id, settings.ai_user_daily_limit
            )
            if not ok:
                await message.answer("Дневной лимит AI исчерпан.")
                return

    status = await message.answer(f"Анализирую <b>{name}</b>…")
    from app.catalog.standard_cards import StandardCatalogService
    from app.intelligence import CatalogCardRef, analyze_one_card

    async with session_factory() as session:
        svc = StandardCatalogService(session, scryfall)
        if await svc.count() == 0:
            await status.edit_text("Каталог пуст. Админ: /sync_cards.")
            return
        card = await svc.get_by_name(name)
        if not card:
            await status.edit_text(
                f"Карта не найдена в Standard catalog: {name}. "
                "Проверьте имя или /sync_cards."
            )
            return
        ref = CatalogCardRef.from_catalog(card)

    try:
        row = await analyze_one_card(session_factory, settings, ref)
    except Exception as exc:  # noqa: BLE001
        await status.edit_text(f"Ошибка: {exc}")
        return
    if not row:
        await status.edit_text("AI не вернул анализ. Проверьте ROUTERAI_API_KEY / модель.")
        return
    from app.intelligence.ontology import flatten_tags

    await status.edit_text(
        f"<b>{row.name}</b>\n"
        f"Roles: {', '.join(flatten_tags(row.roles)) or '—'}\n"
        f"Arch: {', '.join(flatten_tags(row.archetypes)) or '—'}\n"
        f"Printed MV {row.printed_mv:.0f} → effective ≈ {row.effective_mv_typical:.1f}\n"
        f"Needs: {', '.join(flatten_tags(row.needs_tags)) or '—'}\n"
        f"Provides: {', '.join(flatten_tags(row.provides_tags)) or '—'}\n"
        f"Modifiers: {', '.join(row.cost_modifiers or []) or '—'}\n"
        f"{row.notes_ru or ''}"
    )


@router.message(Command("byd"))
async def cmd_byd(message: Message, state: FSMContext, **data: Any) -> None:
    if not _builder_enabled(data):
        await message.answer(_builder_disabled_message())
        return
    parts = (message.text or "").split(maxsplit=1)
    if len(parts) >= 2 and parts[1].strip():
        await _run_byd(message, state, data, parts[1].strip())
        return
    await state.set_state(BydStates.waiting_card)
    await message.answer(
        "<b>Build Your Deck</b>\n"
        "Введите английское имя карты-якоря (должна быть в Standard catalog + card intelligence):"
    )


@router.message(BydStates.waiting_card, F.text)
async def on_byd_card(message: Message, state: FSMContext, **data: Any) -> None:
    text = (message.text or "").strip()
    if text.startswith("/"):
        return
    await state.clear()
    await _run_byd(message, state, data, text)


async def _run_byd(
    message: Message, state: FSMContext, data: dict[str, Any], name: str
) -> None:
    from app.byd import build_deck_around
    from app.catalog.standard_cards import StandardCatalogService
    from app.export.arena import format_arena_decklist
    from app.intelligence import get_intelligence

    session_factory = _session_factory(data)
    scryfall = _scryfall(data)
    status = await message.answer(f"Собираю колоду вокруг <b>{name}</b>…")

    async with session_factory() as session:
        svc = StandardCatalogService(session, scryfall)
        if await svc.count() == 0:
            await status.edit_text("Каталог пуст. Админ: /sync_cards.")
            return
        card = await svc.get_by_name(name)
        if not card:
            await status.edit_text(f"Нет в Standard catalog: {name}")
            return
        intel = await get_intelligence(session, card.oracle_id)
        if not intel or intel.stale:
            await status.edit_text(
                f"Нет card intelligence для <b>{card.name}</b>.\n"
                f"Сначала: /analyze_card {card.name} (или admin /analyze_set {card.set_code})."
            )
            return
        try:
            result = await build_deck_around(
                session, scryfall, anchor_catalog=card, anchor_intel=intel
            )
        except Exception as exc:  # noqa: BLE001
            log.exception("byd_failed", error=str(exc))
            await status.edit_text(f"BYD failed: {exc}")
            return

    if result.failed:
        lines = [f"<b>BYD · {result.anchor_name}</b> — не собрано", ""]
        if result.error:
            lines.append(result.error)
        lines.append("")
        lines.extend(f"• {r}" for r in result.rationale[:8])
        try:
            await status.edit_text("\n".join(lines)[:4000])
        except TelegramBadRequest:
            await message.answer("\n".join(lines)[:4000])
        return

    await state.update_data(
        last_deck=result.deck.to_serializable(),
        last_adjusted_deck=result.deck.to_serializable(),
    )
    if message.from_user:
        async with session_factory() as session:
            await repo.save_deck(
                session,
                message.from_user.id,
                raw_text="",
                deck_json=result.deck.to_serializable(),
                analysis_json=analyze_deck(result.deck).to_dict(),
                format_name=result.deck.format_name.value,
                archetype=result.deck.archetype.value,
            )

    lines = [f"<b>BYD · {result.anchor_name}</b>", ""]
    lines.extend(f"• {r}" for r in result.rationale)
    lines.append("")
    lines.append("<b>Top picks</b>")
    for n, q, sc in result.picks[:15]:
        lines.append(f"• {q} {n} <i>(score {sc:.1f})</i>")
    arena = format_arena_decklist(result.deck)
    lines.append("")
    lines.append("<b>Deck</b>")
    lines.append(
        "<pre>"
        + arena.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
        + "</pre>"
    )
    text = "\n".join(lines)
    try:
        await status.edit_text(text[:4000])
    except TelegramBadRequest:
        await message.answer(text[:4000])
    if len(text) > 4000:
        await message.answer(text[4000:8000])
    await message.answer("Сохранено. Дальше: /simulate · /adjust · /export")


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
