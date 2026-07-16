from __future__ import annotations

from collections import Counter
from typing import Any

from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.catalog.standard_sets import (
    filter_premiere_set_codes,
    index_sets_by_code,
    is_premiere_set_type,
    pick_premiere_printing,
)
from app.db.models import FormatSnapshot, StandardCardCatalog
from app.logging_setup import get_logger
from app.scryfall import ScryfallClient, normalize_name

log = get_logger(__name__)


class StandardCatalogService:
    def __init__(self, session: AsyncSession, scryfall: ScryfallClient) -> None:
        self.session = session
        self.scryfall = scryfall

    async def sync_standard_cards(self) -> FormatSnapshot:
        log.info("standard_catalog_sync_start")
        # All Scryfall HTTP first — do not hold a SQLite write lock across network I/O.
        cards = await self.scryfall.search("legal:standard", unique="cards")
        sets_by_code = index_sets_by_code(await self.scryfall.get_sets())

        prepared: list[dict[str, Any]] = []
        resolved = 0
        for data in cards:
            name = data.get("name") or ""
            type_line = data.get("type_line") or ""
            if not type_line and data.get("card_faces"):
                type_line = " // ".join(
                    f.get("type_line") or "" for f in data["card_faces"]
                )
            oracle = data.get("oracle_text")
            if not oracle and data.get("card_faces"):
                oracle = "\n".join(
                    f.get("oracle_text") or "" for f in data["card_faces"] if f.get("oracle_text")
                )
            mana_cost = data.get("mana_cost")
            if not mana_cost and data.get("card_faces"):
                mana_cost = data["card_faces"][0].get("mana_cost")

            set_code, scryfall_id, _set_type = await self._premiere_set_fields(
                data, sets_by_code
            )
            if (data.get("set") or "").upper() != (set_code or ""):
                resolved += 1

            prepared.append(
                {
                    "oracle_id": data.get("oracle_id") or data.get("id") or "",
                    "scryfall_id": scryfall_id or data.get("id") or "",
                    "name": name,
                    "name_normalized": normalize_name(name.split("//")[0]),
                    "mana_cost": mana_cost,
                    "cmc": float(data.get("cmc") or 0),
                    "type_line": type_line,
                    "oracle_text": oracle,
                    "colors": list(data.get("colors") or []),
                    "color_identity": list(data.get("color_identity") or []),
                    "keywords": list(data.get("keywords") or []),
                    "set_code": set_code,
                    "collector_number": str(data["collector_number"])
                    if data.get("collector_number") is not None
                    else None,
                    "is_land": "Land" in type_line,
                }
            )

        snap = FormatSnapshot(
            format_name="standard",
            card_count=0,
            notes="scryfall legal:standard",
        )
        self.session.add(snap)
        await self.session.flush()
        await self.session.execute(delete(StandardCardCatalog))

        for row in prepared:
            self.session.add(
                StandardCardCatalog(
                    snapshot_id=snap.id,
                    oracle_id=row["oracle_id"],
                    scryfall_id=row["scryfall_id"],
                    name=row["name"],
                    name_normalized=row["name_normalized"],
                    mana_cost=row["mana_cost"],
                    cmc=row["cmc"],
                    type_line=row["type_line"],
                    oracle_text=row["oracle_text"],
                    colors=row["colors"],
                    color_identity=row["color_identity"],
                    keywords=row["keywords"],
                    set_code=row["set_code"],
                    collector_number=row["collector_number"],
                    is_land=row["is_land"],
                    legal_standard=True,
                )
            )

        snap.card_count = len(prepared)
        await self.session.commit()
        await self.session.refresh(snap)
        log.info(
            "standard_catalog_sync_done",
            count=len(prepared),
            snapshot_id=snap.id,
            premiere_resolved=resolved,
        )
        return snap

    async def _premiere_set_fields(
        self,
        data: dict[str, Any],
        sets_by_code: dict[str, dict[str, Any]],
    ) -> tuple[str | None, str | None, str | None]:
        """Return (set_code, scryfall_id, set_type) preferring expansion/core printings."""
        code = (data.get("set") or "").upper() or None
        set_type = data.get("set_type")
        if not set_type and code:
            meta = sets_by_code.get(code) or sets_by_code.get(code.lower())
            set_type = meta.get("set_type") if meta else None
        if is_premiere_set_type(set_type):
            return code, data.get("id"), set_type

        oracle_id = data.get("oracle_id")
        if not oracle_id:
            return code, data.get("id"), set_type

        try:
            prints = await self.scryfall.search(
                f"oracleid:{oracle_id}", unique="prints"
            )
        except Exception as exc:  # noqa: BLE001
            log.warning("premiere_resolve_failed", oracle_id=oracle_id, error=str(exc))
            return code, data.get("id"), set_type

        best = pick_premiere_printing(prints)
        if not best:
            return code, data.get("id"), set_type
        return (
            (best.get("set") or "").upper() or None,
            best.get("id"),
            best.get("set_type"),
        )

    async def latest_snapshot(self) -> FormatSnapshot | None:
        result = await self.session.execute(
            select(FormatSnapshot).order_by(FormatSnapshot.fetched_at.desc())
        )
        return result.scalars().first()

    async def count(self) -> int:
        result = await self.session.execute(
            select(func.count()).select_from(StandardCardCatalog)
        )
        return int(result.scalar_one() or 0)

    async def all_legal(self) -> list[StandardCardCatalog]:
        result = await self.session.execute(
            select(StandardCardCatalog).where(StandardCardCatalog.legal_standard.is_(True))
        )
        return list(result.scalars().all())

    async def legal_names(self) -> set[str]:
        rows = await self.all_legal()
        return {r.name.split("//")[0].strip() for r in rows}

    async def set_codes(self) -> list[str]:
        """Distinct premiere Standard set codes for the /analyze_set picker."""
        result = await self.session.execute(
            select(StandardCardCatalog.set_code).where(
                StandardCardCatalog.set_code.is_not(None)
            )
        )
        counts = Counter(row[0] for row in result.all() if row[0])
        # Release read txn before Scryfall HTTP.
        await self.session.rollback()
        if not counts:
            return []
        sets_by_code = index_sets_by_code(await self.scryfall.get_sets())
        return filter_premiere_set_codes(dict(counts), sets_by_code)

    async def cards_in_set(self, set_code: str) -> list[StandardCardCatalog]:
        code = set_code.upper()
        result = await self.session.execute(
            select(StandardCardCatalog).where(
                StandardCardCatalog.set_code == code,
                StandardCardCatalog.legal_standard.is_(True),
            )
        )
        return list(result.scalars().all())

    async def get_by_name(self, name: str) -> StandardCardCatalog | None:
        norm = normalize_name(name.split("//")[0])
        result = await self.session.execute(
            select(StandardCardCatalog).where(StandardCardCatalog.name_normalized == norm)
        )
        return result.scalar_one_or_none()

    async def get_by_oracle(self, oracle_id: str) -> StandardCardCatalog | None:
        result = await self.session.execute(
            select(StandardCardCatalog).where(StandardCardCatalog.oracle_id == oracle_id)
        )
        return result.scalars().first()
