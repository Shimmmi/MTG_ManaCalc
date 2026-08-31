from __future__ import annotations

import json
import re
from datetime import date
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings
from app.db.models import AiUsageCounter
from app.logging_setup import get_logger

log = get_logger(__name__)


class RouterAIBillingError(RuntimeError):
    """RouterAI rejected the request due to missing funds / auth (401/402)."""


def build_client(settings: Settings, *, timeout: float | None = None):
    from openai import AsyncOpenAI

    key = settings.effective_ai_api_key
    if not key:
        raise RuntimeError("No RouterAI/OpenAI API key configured")
    kwargs: dict[str, Any] = {"api_key": key, "base_url": settings.routerai_base_url}
    if timeout is not None:
        kwargs["timeout"] = timeout
    return AsyncOpenAI(**kwargs)


def _http_status(exc: BaseException) -> int | None:
    status = getattr(exc, "status_code", None)
    if isinstance(status, int):
        return status
    resp = getattr(exc, "response", None)
    status = getattr(resp, "status_code", None) if resp is not None else None
    return status if isinstance(status, int) else None


def is_billing_error(exc: BaseException) -> bool:
    """True for HTTP 401/402 or RouterAI balance/funds messages."""
    code = _http_status(exc)
    if code in (401, 402):
        return True
    msg = str(exc).lower()
    markers = (
        "недостаточно средств",
        "пополните счет",
        "пополните счёт",
        "payment required",
        "insufficient",
        "balance",
        "funds",
    )
    return any(m in msg for m in markers)


def _is_response_format_error(exc: BaseException) -> bool:
    msg = str(exc).lower()
    return "response_format" in msg or "json_object" in msg


def _raise_if_billing(exc: BaseException) -> None:
    if is_billing_error(exc):
        raise RouterAIBillingError(str(exc).strip() or "RouterAI billing/auth error") from exc


async def check_and_increment_usage(
    session: AsyncSession,
    telegram_id: int,
    limit: int,
) -> bool:
    """Return True if under daily limit (and increment). False if exhausted."""
    day = date.today().isoformat()
    result = await session.execute(
        select(AiUsageCounter).where(
            AiUsageCounter.telegram_id == telegram_id,
            AiUsageCounter.day == day,
        )
    )
    row = result.scalar_one_or_none()
    if row is None:
        session.add(AiUsageCounter(telegram_id=telegram_id, day=day, count=1))
        await session.commit()
        return True
    if row.count >= limit:
        return False
    row.count += 1
    await session.commit()
    return True


def validate_swaps(
    proposed: list[dict[str, Any]],
    whitelist: set[str],
) -> tuple[list[dict[str, Any]], list[str]]:
    """Keep only swaps whose card names are in whitelist (case-insensitive)."""
    wl = {n.lower(): n for n in whitelist}
    ok: list[dict[str, Any]] = []
    rejected: list[str] = []
    for item in proposed:
        cut = str(item.get("cut") or item.get("remove") or "").strip()
        add = str(item.get("add") or item.get("include") or "").strip()
        qty = int(item.get("qty") or item.get("quantity") or 1)
        if add and add.lower() not in wl:
            rejected.append(add)
            continue
        if cut and cut.lower() not in wl and cut.lower() not in {n.lower() for n in whitelist}:
            # cuts of cards already in deck are ok even if not in catalog whitelist
            pass
        ok.append(
            {
                "cut": cut or None,
                "add": wl.get(add.lower(), add) if add else None,
                "qty": max(1, min(qty, 4)),
            }
        )
    return ok, rejected


def _extract_json_block(text: str) -> dict[str, Any] | None:
    match = re.search(r"\{[\s\S]*\}", text)
    if not match:
        return None
    try:
        return json.loads(match.group(0))
    except json.JSONDecodeError:
        return None


async def narrate_adjust(
    settings: Settings,
    *,
    model: str | None,
    context: dict[str, Any],
    whitelist: list[str],
) -> tuple[str, list[dict[str, Any]], list[str]]:
    """
    Ask RouterAI for RU narration + optional swaps from whitelist.
    Returns (html_or_text, validated_swaps, rejected_names).
    """
    if not settings.enable_ai_advice:
        return "", [], []
    if not settings.effective_ai_api_key:
        log.warning("ai_enabled_but_no_key")
        return "", [], []

    model_name = model or settings.effective_ai_model
    client = build_client(settings)
    system = (
        "Ты опытный MTG Standard coach по mana base. "
        "НЕ опирайся на память о Standard — ротация меняется. "
        "В analysis и proposed_swaps называй ТОЛЬКО карты из candidate_whitelist. "
        "Если карта не в whitelist — не упоминай её. "
        "Поля mana_sources: enters_tapped=true только если земля ВСЕГДА входит повернутой; "
        "etb_mode=conditional и тег conditional_etb означают, что земля может входить "
        "развернутой (unless / pay life / if you don't) — не называй их безусловными taplands. "
        "Смотри oracle_snippet при сомнении. "
        "Ответь JSON: {\"analysis\": \"...\", "
        "\"proposed_swaps\": [{\"cut\": \"Name|null\", \"add\": \"Name\", \"qty\": 1}]}. "
        "proposed_swaps только из candidate_whitelist. Дисклеймер: paper meta ≠ Arena."
    )
    user_payload = {
        **context,
        "candidate_whitelist": whitelist[:80],
    }
    try:
        resp = await client.chat.completions.create(
            model=model_name,
            messages=[
                {"role": "system", "content": system},
                {
                    "role": "user",
                    "content": json.dumps(user_payload, ensure_ascii=False)[:12000],
                },
            ],
            max_tokens=settings.ai_max_tokens,
            temperature=0.35,
        )
        content = resp.choices[0].message.content or ""
    except Exception as exc:  # noqa: BLE001
        log.warning("routerai_failed", error=str(exc))
        return "", [], []

    data = _extract_json_block(content)
    if not data:
        return (
            "<b>AI tips</b> <i>(experimental)</i>\n" + content[:3500],
            [],
            [],
        )

    analysis = str(data.get("analysis") or "").strip()
    raw_swaps = data.get("proposed_swaps") or []
    if not isinstance(raw_swaps, list):
        raw_swaps = []
    ok, rejected = validate_swaps(raw_swaps, set(whitelist))
    text = "<b>AI-разбор</b> <i>(experimental — проверьте легальность)</i>\n" + analysis
    if rejected:
        text += "\n\n<i>Отклонены вне whitelist: " + ", ".join(rejected[:8]) + "</i>"
    return text, ok, rejected


async def narrate_sim(
    settings: Settings,
    *,
    sim: dict[str, Any],
    analysis: dict[str, Any],
    land_plugins: list[str],
    model: str | None = None,
) -> str:
    """Interpret simulation JSON in Karsten style. Never suggest land swaps or a new deck."""
    if not settings.enable_ai_advice or not settings.effective_ai_api_key:
        return ""
    model_name = model or settings.effective_ai_model
    client = build_client(settings)
    system = (
        "Ты Frank Karsten-style аналитик маны Magic: the Gathering. "
        "Разбирай ТОЛЬКО переданную статистику симуляции. "
        "Не предлагай конкретные замены земель, не собирай колоду, не добирай duals. "
        "Не опирайся на память о Standard-ротации. "
        "Объясни: (1) quantity/curve — мало земель к CMC; "
        "(2) color — земель хватает, но не хватает цвета; "
        "(3) tapped — цвет есть, но ETB tapped. "
        "Utility (Starting Town, Passage, Verge) оцени как источники с ограничениями, не как «просто радугу». "
        "Сравни число земель с регрессией Карстена, если она дана. "
        "Ответ JSON: {\"analysis\": \"HTML-совместимый текст на русском, 6–12 коротких абзацев/буллетов\"}."
    )
    payload = {
        "simulation": sim,
        "analysis": {
            k: analysis.get(k)
            for k in (
                "land_count",
                "avg_mv",
                "karsten_lands",
                "pips_total",
                "color_pip_share",
                "color_identity",
                "archetype",
            )
        },
        "land_plugins": land_plugins[:20],
    }
    try:
        resp = await client.chat.completions.create(
            model=model_name,
            messages=[
                {"role": "system", "content": system},
                {
                    "role": "user",
                    "content": json.dumps(payload, ensure_ascii=False)[:12000],
                },
            ],
            max_tokens=settings.ai_max_tokens,
            temperature=0.3,
        )
        content = resp.choices[0].message.content or ""
    except Exception as exc:  # noqa: BLE001
        _raise_if_billing(exc)
        log.warning("narrate_sim_failed", error=str(exc))
        return ""
    data = _extract_json_block(content)
    body = str((data or {}).get("analysis") or content).strip()
    return "<b>ИИ-разбор симуляции</b>\n" + body[:3800]


async def short_advice(
    settings: Settings,
    *,
    model: str | None,
    prompt_context: str,
) -> str | None:
    """Deprecated unrestricted path — prefer short_advice_whitelisted."""
    return await short_advice_whitelisted(
        settings, model=model, prompt_context=prompt_context, whitelist=[]
    )


async def short_advice_whitelisted(
    settings: Settings,
    *,
    model: str | None,
    prompt_context: str,
    whitelist: list[str],
) -> str | None:
    if not settings.enable_ai_advice or not settings.effective_ai_api_key:
        return None
    if not whitelist:
        log.warning("short_advice_skipped_empty_whitelist")
        return None
    try:
        client = build_client(settings)
        wl = ", ".join(whitelist[:120])
        resp = await client.chat.completions.create(
            model=model or settings.effective_ai_model,
            messages=[
                {
                    "role": "system",
                    "content": (
                        "MTG Standard mana-base coach. Concise RU bullets. "
                        "Do NOT use memorized Standard legality. "
                        "ONLY mention card names from the provided whitelist. "
                        "If you cannot advise without inventing cards, say so. "
                        "Max 8 bullets."
                    ),
                },
                {
                    "role": "user",
                    "content": (
                        f"Whitelist (only these card names):\n{wl}\n\n"
                        f"{prompt_context[:7000]}"
                    ),
                },
            ],
            max_tokens=min(500, settings.ai_max_tokens),
            temperature=0.3,
        )
        content = resp.choices[0].message.content or ""
        return "<b>AI tips</b> <i>(whitelist-only)</i>\n" + content
    except Exception as exc:  # noqa: BLE001
        log.warning("routerai_advice_failed", error=str(exc))
        return None


async def analyze_card_intelligence(
    settings: Settings,
    *,
    model: str | None,
    card_payload: dict[str, Any],
) -> dict[str, Any] | None:
    """High-reasoning structured card analysis from oracle text (not model memory).

    Raises RouterAIBillingError on 401/402 / insufficient balance (do not swallow).
    Retries up to 2 times when the model returns non-JSON / empty content.
    """
    if not settings.effective_ai_api_key:
        return None
    model_name = model or settings.routerai_reasoning_model
    # Hard cap so /analyze_set cannot hang forever on one card.
    client = build_client(settings, timeout=120.0)
    system = (
        "You are an expert Magic: The Gathering rules and deckbuilding analyst. "
        "Analyze ONLY from the provided oracle_text, type_line, mana_cost, and keywords. "
        "Do not invent other cards. Return STRICT JSON matching the schema. "
        "Prefer ontology tags for roles/archetypes/needs/anti; "
        "keyword and set mechanics from the card (e.g. airbending, earthbending, "
        "firebending, waterbending, landfall) MUST be listed in synergy "
        "(snake_case tags) even if not in the closed ontology. "
        "Every role/archetype/provides/needs/synergy/anti entry MUST be "
        "{\"tag\": \"...\", \"w\": 0.05-1.0}."
    )
    from app.intelligence.ontology import ontology_prompt_block

    ontology = ontology_prompt_block()
    schema_hint = {
        "oracle_id": card_payload.get("oracle_id"),
        "name": card_payload.get("name"),
        "roles": [{"tag": "threat", "w": 0.95}],
        "archetypes": [{"tag": "aggro", "w": 1.0}, {"tag": "midrange", "w": 0.25}],
        "printed_mv": 0,
        "effective_mv_typical": 0.0,
        "cost_modifiers": ["reduce_per_instant_sorcery_in_gy"],
        "provides": [{"tag": "cheap_creature", "w": 1.0}, {"tag": "spot_removal", "w": 0.7}],
        "needs": [{"tag": "need_combat", "w": 0.4}],
        "synergy": [
            {"tag": "airbending", "w": 0.9},
            {"tag": "combat_tricks", "w": 0.5},
        ],
        "anti": [{"tag": "anti_few_instants_sorceries", "w": 0.6}],
        "mana_colors": ["U"],
        "curve_impact": "counts_as_cheap_if_gy_setup",
        "notes_ru": "кратко по-русски; обязательно назови ключевые механики карты",
        "synergy_with_hints": ["tag_or_role that pairs well"],
        "ontology": ontology,
    }
    messages = [
        {"role": "system", "content": system},
        {
            "role": "user",
            "content": json.dumps(
                {
                    "card": card_payload,
                    "return_schema_example": schema_hint,
                    "instructions": (
                        "Step 1 (reasoning): from keywords[] and oracle_text, "
                        "list every keyword/named mechanic "
                        "(airbending, earthbending, firebending, waterbending, "
                        "landfall, prowess, …). "
                        "Step 2: put each mechanic into synergy with w≈0.7–1.0. "
                        "If the card needs partners with that mechanic to function, "
                        "transform, or scale, also reflect that in needs / notes_ru. "
                        "Never leave synergy empty when named mechanics exist on the card. "
                        "printed_mv = CMC from mana_cost. "
                        "effective_mv_typical = typical cast cost in a supporting deck "
                        "(e.g. Eddymurk Crab often ~2 with instants/sorceries in GY). "
                        "needs = what the deck should provide (weighted). "
                        "provides = what this card gives (weighted). "
                        "Calibration: 1-drop 2/1 aggro+threat w≈0.95–1.0; "
                        "combat pump aggro≈0.4–0.6 + provides combat_tricks; "
                        "flexible removal midrange≈0.5 and control≈0.5; "
                        "prefer interaction subtypes (spot_removal, sweeper, "
                        "counterspell, bounce, discard) over bare removal. "
                        "Use a reasoning-capable model; flash-lite often misses mechanics. "
                        "Max ~12–16 weighted tags total."
                    ),
                },
                ensure_ascii=False,
            )[:12000],
        },
    ]
    card_name = card_payload.get("name")
    use_json_format = True
    max_attempts = 3  # initial + up to 2 retries on empty/bad JSON
    for attempt in range(max_attempts):
        try:
            kwargs: dict[str, Any] = {
                "model": model_name,
                "messages": messages,
                "max_tokens": max(800, settings.ai_max_tokens),
                "temperature": 0.2,
            }
            if use_json_format:
                kwargs["response_format"] = {"type": "json_object"}
            resp = await client.chat.completions.create(**kwargs)
            content = resp.choices[0].message.content or ""
            data = _extract_json_block(content)
            if data:
                return data
            log.warning(
                "card_intelligence_json_parse_failed",
                name=card_name,
                attempt=attempt + 1,
                preview=(content or "")[:400],
            )
        except RouterAIBillingError:
            raise
        except Exception as exc:  # noqa: BLE001
            _raise_if_billing(exc)
            if use_json_format and _is_response_format_error(exc):
                log.info(
                    "card_intelligence_response_format_unsupported",
                    name=card_name,
                    error=str(exc)[:200],
                )
                use_json_format = False
                continue
            log.warning(
                "card_intelligence_ai_failed",
                error=str(exc),
                name=card_name,
                attempt=attempt + 1,
            )
            return None
    return None
