from __future__ import annotations

import re
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.analysis.etb import classify_etb, enters_tapped_for_scoring
from app.db.models import LandCatalogEntry
from app.logging_setup import get_logger
from app.scryfall import ScryfallClient, card_from_scryfall

log = get_logger(__name__)


def classify_land(data: dict[str, Any]) -> dict[str, Any]:
    """Rule-based tags for a Standard land."""
    type_line = data.get("type_line") or ""
    oracle = data.get("oracle_text") or ""
    # MDFC: combine face texts
    if not oracle and data.get("card_faces"):
        oracle = "\n".join(f.get("oracle_text") or "" for f in data["card_faces"])
    if not type_line and data.get("card_faces"):
        type_line = " // ".join(f.get("type_line") or "" for f in data["card_faces"])

    text_l = oracle.lower()
    tags: list[str] = []
    is_basic = "Basic" in type_line and "Land" in type_line
    if is_basic:
        tags.append("basic")

    produces = list(data.get("produced_mana") or [])
    if not produces and data.get("card_faces"):
        for f in data["card_faces"]:
            for c in f.get("produced_mana") or []:
                if c not in produces:
                    produces.append(c)

    etb = classify_etb(oracle)
    # Only unconditionally tapped lands; shocks/checks/unless count as untappable.
    enters_tapped = enters_tapped_for_scoring(oracle)
    if etb == "conditional":
        tags.append("conditional_etb")
    # Pathways / bond lands often choose color and may ETB tapped optionally
    if "as long as you control two or more other lands" in text_l:
        tags.append("check")
    if "you may pay 2 life" in text_l or "pay 2 life" in text_l:
        tags.append("pain_or_shock")
    if "surveil" in text_l:
        tags.append("surveil")
    if "scry" in text_l:
        tags.append("scry")
    if "gain 1 life" in text_l or "gain 2 life" in text_l:
        tags.append("gainland")
    if "return a land you control to its owner's hand" in text_l:
        tags.append("bounce")
    if "becomes a" in text_l and "creature" in text_l:
        tags.append("manland")
    if "{t}, sacrifice" in text_l or "sacrifice ~" in text_l or "sacrifice this land" in text_l:
        tags.append("sac")
    if "destroy target" in text_l or "exile target" in text_l:
        tags.append("removal")
    if "search your library" in text_l:
        tags.append("tutor")
    if "modal_dfc" == data.get("layout") or "card_faces" in data:
        if "Land" in type_line and ("//" in type_line or data.get("layout") == "modal_dfc"):
            tags.append("mdfc")
    if len(produces) >= 2:
        tags.append("dual")
    if len(produces) == 1 and not is_basic:
        tags.append("mono")
    if "snow" in type_line.lower():
        tags.append("snow")

    # Hard utility: effects beyond mana-fixing cycle text (shock/check/temple/etc.)
    hard_utility_tags = {"manland", "removal", "tutor", "bounce", "sac"}
    color_produces = [c for c in produces if c in "WUBRG"]
    is_fixing_dual = 2 <= len(color_produces) <= 3
    is_utility = bool(hard_utility_tags & set(tags))
    # Extra oracle → utility only for non-duals (mono utility, rainbow, etc.)
    # 2–3c duals keep shock/pain/scry/surveil/gainland as fixing, not utility.
    if not is_utility and not is_basic and not is_fixing_dual and oracle and "Add {" in oracle:
        mana_only = re.fullmatch(
            r"(\s*(\([^\)]*\)\s*)?add \{[wubrgc]+\}(\.|$)\s*)+",
            oracle.strip(),
            flags=re.IGNORECASE,
        )
        if not mana_only:
            extra = re.sub(r"Add \{[WUBRGC]+\}\.?", "", oracle, flags=re.IGNORECASE).strip()
            if len(extra) > 10:
                is_utility = True
    if is_utility and "utility" not in tags:
        tags.append("utility")

    return {
        "produces": produces,
        "tags": sorted(set(tags)),
        "enters_tapped": enters_tapped,
        "is_utility": is_utility,
        "is_basic": is_basic,
    }


class LandCatalogService:
    def __init__(self, session: AsyncSession, scryfall: ScryfallClient) -> None:
        self.session = session
        self.scryfall = scryfall

    async def sync_standard_lands(self) -> int:
        log.info("lands_catalog_sync_start")
        cards = await self.scryfall.search("type:land legal:standard", unique="cards")
        # Clear and rebuild for simplicity
        await self.session.execute(delete(LandCatalogEntry))
        count = 0
        for data in cards:
            meta = classify_land(data)
            card = card_from_scryfall(data)
            entry = LandCatalogEntry(
                scryfall_id=card.scryfall_id,
                oracle_id=card.oracle_id,
                name=card.name,
                type_line=card.type_line,
                oracle_text=card.oracle_text,
                produces=meta["produces"],
                tags=meta["tags"],
                enters_tapped=meta["enters_tapped"],
                is_utility=meta["is_utility"],
                is_basic=meta["is_basic"],
                legal_standard=True,
            )
            self.session.add(entry)
            count += 1
        await self.session.commit()
        log.info("lands_catalog_sync_done", count=count)
        return count

    async def count(self) -> int:
        result = await self.session.execute(select(LandCatalogEntry))
        return len(result.scalars().all())

    async def all_legal(self) -> list[LandCatalogEntry]:
        result = await self.session.execute(
            select(LandCatalogEntry).where(LandCatalogEntry.legal_standard.is_(True))
        )
        return list(result.scalars().all())

    async def suggest_for_colors(
        self,
        colors: list[str],
        *,
        utility: bool | None = None,
        limit: int = 25,
    ) -> list[LandCatalogEntry]:
        rows = await self.all_legal()
        color_set = set(colors)

        def score(entry: LandCatalogEntry) -> tuple[int, str]:
            produces = set(entry.produces or [])
            colored = produces & set("WUBRG")
            overlap = len(colored & color_set)
            if color_set and overlap == 0 and not entry.is_basic:
                return (-100, entry.name)
            # Prefer true duals matching identity; penalize rainbow / utility for fixing
            dual_bonus = 0
            if "dual" in (entry.tags or []) or len(colored) == 2:
                if colored <= color_set and len(colored) == 2:
                    dual_bonus = 8
                elif overlap >= 2:
                    dual_bonus = 4
            rainbow_penalty = -12 if len(colored) >= 4 else 0
            util_penalty = -6 if entry.is_utility else 0
            basic_bonus = 3 if entry.is_basic and overlap == 1 else 0
            untapped = 2 if not entry.enters_tapped else 0
            return (
                overlap + dual_bonus + rainbow_penalty + util_penalty + basic_bonus + untapped,
                entry.name,
            )

        filtered: list[LandCatalogEntry] = []
        for row in rows:
            if utility is True and not row.is_utility:
                continue
            if utility is False and row.is_utility:
                continue
            produces = set(row.produces or [])
            colored = produces & set("WUBRG")
            if color_set:
                if row.is_basic:
                    if colored and not (colored & color_set):
                        continue
                elif not (colored & color_set) and "C" not in produces:
                    continue
            filtered.append(row)

        filtered.sort(key=score, reverse=True)
        return filtered[:limit]


def format_lands_message(entries: list[LandCatalogEntry], colors: list[str]) -> str:
    color_str = "".join(colors) or "any"
    lines = [f"<b>Standard lands</b> for {color_str}", ""]
    fixing = [e for e in entries if not e.is_utility]
    utility = [e for e in entries if e.is_utility]

    if fixing:
        lines.append("<b>Fixing / mana</b>")
        for e in fixing[:15]:
            taps = " (tapped)" if e.enters_tapped else ""
            prod = "".join(e.produces or []) or "?"
            tags = ",".join(e.tags or [])
            lines.append(f"• {e.name} [{prod}]{taps} <i>{tags}</i>")
    if utility:
        lines.append("")
        lines.append("<b>Utility</b>")
        for e in utility[:10]:
            prod = "".join(e.produces or []) or "?"
            lines.append(f"• {e.name} [{prod}]")
    if not entries:
        lines.append("Catalog empty. An admin should run land sync.")
    return "\n".join(lines)
