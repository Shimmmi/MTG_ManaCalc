from __future__ import annotations

from typing import Any

import httpx

from app.analysis import AnalysisReport
from app.config import Settings
from app.domain import Deck
from app.logging_setup import get_logger
from app.simulation import SimResult

log = get_logger(__name__)

# Whitelist of hostnames we may fetch for meta context
META_WHITELIST = {
    "www.mtggoldfish.com",
    "mtggoldfish.com",
    "melee.gg",
    "www.melee.gg",
}


async def fetch_meta_snippet(url: str, timeout: float = 10.0) -> str | None:
    from urllib.parse import urlparse

    host = urlparse(url).hostname or ""
    if host not in META_WHITELIST:
        log.warning("meta_url_rejected", url=url, host=host)
        return None
    try:
        async with httpx.AsyncClient(
            headers={"User-Agent": "ManaCalcBot/0.1"},
            timeout=timeout,
            follow_redirects=True,
        ) as client:
            resp = await client.get(url)
            resp.raise_for_status()
            text = resp.text
            # Crude strip tags
            import re

            text = re.sub(r"<script[\s\S]*?</script>", " ", text, flags=re.I)
            text = re.sub(r"<style[\s\S]*?</style>", " ", text, flags=re.I)
            text = re.sub(r"<[^>]+>", " ", text)
            text = re.sub(r"\s+", " ", text).strip()
            return text[:4000]
    except Exception as exc:  # noqa: BLE001
        log.warning("meta_fetch_failed", url=url, error=str(exc))
        return None


def build_local_advice(deck: Deck, report: AnalysisReport, sim: SimResult | None = None) -> str:
    """Deterministic practical tips without LLM."""
    tips: list[str] = []
    colors = report.color_identity
    if len(colors) >= 3:
        tips.append(
            "3+ colors: prioritize duals that produce your two heaviest pip colors; "
            "avoid too many ETB-tapped sources in the first 4 turns."
        )
    if report.land_count + 0.5 < report.karsten_lands:
        tips.append(
            f"Add lands toward ~{report.karsten_lands:.0f} "
            f"(currently {report.land_count})."
        )
    elif report.land_count > report.karsten_lands + 2:
        tips.append(
            f"You may be over-landing vs Karsten (~{report.karsten_lands:.0f}); "
            "cut a tapland if curve is aggressive."
        )
    for gap in report.gaps[:3]:
        tips.append(gap)
    if sim:
        tips.append(sim.recommended_note)
    if report.archetype.value == "aggro":
        tips.append("Aggro: prefer untapped duals; utility lands that come in tapped are costly.")
    elif report.archetype.value == "control":
        tips.append("Control: utility lands (removal/manlands) are strong; slightly higher land count OK.")

    lines = ["<b>Practical tips</b>"]
    if tips:
        lines.extend(f"• {t}" for t in tips[:8])
    else:
        lines.append("• Mana base looks balanced relative to curve.")
    return "\n".join(lines)


async def generate_ai_advice(
    settings: Settings,
    deck: Deck,
    report: AnalysisReport,
    sim: SimResult | None = None,
    meta_text: str | None = None,
) -> str | None:
    if not settings.enable_ai_advice:
        return None
    if not settings.openai_api_key:
        log.warning("ai_advice_enabled_but_no_key")
        return None
    try:
        from openai import AsyncOpenAI
    except ImportError:
        log.warning("openai_package_missing")
        return None

    client = AsyncOpenAI(api_key=settings.openai_api_key)
    deck_summary = ", ".join(
        f"{e.quantity} {e.card.name}" for e in deck.mainboard[:40]
    )
    prompt = (
        "You are an experienced MTG Standard coach. Given this mana-base analysis, "
        "give concise practical tips (sideboard mana considerations, land swaps). "
        "Do not invent cards not legal in Standard. Max 8 bullet points.\n\n"
        f"Deck: {deck_summary}\n"
        f"Analysis: {report.to_dict()}\n"
        f"Simulation: {sim.to_dict() if sim else 'n/a'}\n"
        f"Meta context: {meta_text or 'n/a'}\n"
    )
    try:
        resp = await client.chat.completions.create(
            model=settings.openai_model,
            messages=[
                {"role": "system", "content": "MTG coach. Be concise. Disclaimer: not a substitute for local metagame knowledge."},
                {"role": "user", "content": prompt},
            ],
            max_tokens=500,
            temperature=0.4,
        )
        content = resp.choices[0].message.content or ""
        return (
            "<b>AI tips</b> <i>(experimental — verify legality)</i>\n"
            + content
        )
    except Exception as exc:  # noqa: BLE001
        log.warning("ai_advice_failed", error=str(exc))
        return None


async def build_advice(
    settings: Settings,
    deck: Deck,
    report: AnalysisReport,
    sim: SimResult | None = None,
    meta_url: str | None = None,
) -> str:
    parts = [build_local_advice(deck, report, sim)]
    meta_text = None
    if meta_url:
        meta_text = await fetch_meta_snippet(meta_url)
    ai = await generate_ai_advice(settings, deck, report, sim, meta_text)
    if ai:
        parts.append("")
        parts.append(ai)
    return "\n".join(parts)
