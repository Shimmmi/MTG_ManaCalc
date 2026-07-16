from __future__ import annotations

from typing import Any

import httpx

from app.analysis import AnalysisReport
from app.config import Settings
from app.domain import Deck
from app.logging_setup import get_logger
from app.simulation import SimResult

log = get_logger(__name__)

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
    tips: list[str] = []
    colors = report.color_identity
    if len(colors) >= 3:
        tips.append(
            "3+ colors: prioritize duals for heaviest pip colors; "
            "limit ETB-tapped sources in the first 4 turns."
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
        tips.append("Aggro: prefer untapped duals; utility taplands are costly.")
    elif report.archetype.value == "control":
        tips.append("Control: utility lands OK; slightly higher land count OK.")

    lines = ["<b>Practical tips</b>"]
    if tips:
        lines.extend(f"• {t}" for t in tips[:8])
    else:
        lines.append("• Mana base looks balanced relative to curve.")
    lines.append("")
    lines.append(
        "<i>Только локальные tips (без свободного AI) — модели устаревают по ротации Standard.</i>"
    )
    return "\n".join(lines)


async def build_advice(
    settings: Settings,
    deck: Deck,
    report: AnalysisReport,
    sim: SimResult | None = None,
    meta_url: str | None = None,
    *,
    model: str | None = None,
    peer_staples: list[tuple[str, float]] | None = None,
    allow_ai: bool = False,
    card_whitelist: list[str] | None = None,
) -> str:
    """Local tips by default. AI only if allow_ai + whitelist provided."""
    parts = [build_local_advice(deck, report, sim)]
    if not allow_ai:
        return "\n".join(parts)

    if not (settings.enable_ai_advice and settings.effective_ai_api_key):
        return "\n".join(parts)

    if not card_whitelist:
        parts.append("")
        parts.append("<i>AI пропущен: нет whitelist легальных карт.</i>")
        return "\n".join(parts)

    from app.ai.routerai import short_advice_whitelisted

    deck_summary = ", ".join(
        f"{e.quantity} {e.card.name}" for e in deck.mainboard[:40]
    )
    staples = ""
    if peer_staples:
        staples = "Peer land rates: " + ", ".join(
            f"{n}={r:.0%}" for n, r in peer_staples[:12]
        )
    meta_text = await fetch_meta_snippet(meta_url) if meta_url else None
    ctx = (
        f"Deck: {deck_summary}\n"
        f"Analysis: {report.to_dict()}\n"
        f"Simulation: {sim.to_dict() if sim else 'n/a'}\n"
        f"Meta snippet: {meta_text or 'n/a'}\n"
        f"{staples}\n"
        "Do NOT rely on memorized Standard. Only name cards from whitelist."
    )
    ai = await short_advice_whitelisted(
        settings,
        model=model,
        prompt_context=ctx,
        whitelist=card_whitelist,
    )
    if ai:
        parts.append("")
        parts.append(ai)
    return "\n".join(parts)
