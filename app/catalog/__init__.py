from __future__ import annotations

import re
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import LandCatalogEntry
from app.logging_setup import get_logger
from app.scryfall import ScryfallClient, card_from_scryfall

log = get_logger(__name__)

ETB_TAPPED_RE = re.compile(
    r"enters? the battlefield tapped|enters? tapped",
    re.IGNORECASE,
)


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

    enters_tapped = bool(ETB_TAPPED_RE.search(oracle))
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

    utility_tags = {"manland", "removal", "tutor", "sac", "surveil", "scry", "bounce"}
    # Utility = has relevant effect beyond tapping for mana
    is_utility = bool(utility_tags & set(tags))
    # Also: oracle has more than just "Add {X}" lines
    mana_only = re.fullmatch(
        r"(\s*(\([^\)]*\)\s*)?add \{[wubrgc]+\}(\.|$)\s*)+",
        oracle.strip(),
        flags=re.IGNORECASE,
    )
    if oracle and not mana_only and not is_basic and "Add {" in oracle:
        # Has extra rules text
        extra = re.sub(r"Add \{[WUBRGC]+\}\.?", "", oracle, flags=re.IGNORECASE).strip()
        if len(extra) > 10:
            is_utility = True
            if "utility" not in tags:
                tags.append("utility")
    elif is_utility and "utility" not in tags:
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

    async def suggest_for_colors(
        self,
        colors: list[str],
        *,
        utility: bool | None = None,
        limit: int = 25,
    ) -> list[LandCatalogEntry]:
        result = await self.session.execute(
            select(LandCatalogEntry).where(LandCatalogEntry.legal_standard.is_(True))
        )
        rows = list(result.scalars().all())
        color_set = set(colors)

        def score(entry: LandCatalogEntry) -> tuple[int, str]:
            produces = set(entry.produces or [])
            overlap = len(produces & color_set)
            # Prefer duals that fix needed colors
            dual_bonus = 2 if "dual" in (entry.tags or []) and overlap >= 2 else 0
            util_bonus = 1 if entry.is_utility else 0
            untapped = 0 if entry.enters_tapped else 1
            if color_set and overlap == 0 and not entry.is_basic:
                return (-1, entry.name)
            return (overlap + dual_bonus + util_bonus + untapped, entry.name)

        filtered: list[LandCatalogEntry] = []
        for row in rows:
            if utility is True and not row.is_utility:
                continue
            if utility is False and row.is_utility:
                continue
            produces = set(row.produces or [])
            if color_set:
                if row.is_basic:
                    # Keep basics matching identity
                    if produces and not (produces & color_set):
                        # basics produce one color
                        continue
                elif not (produces & color_set) and "C" not in produces:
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
