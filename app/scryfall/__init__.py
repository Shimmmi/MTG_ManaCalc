from __future__ import annotations

import asyncio
import time
from typing import Any

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import CardCache
from app.domain import Card, ManaCost
from app.logging_setup import get_logger

log = get_logger(__name__)


def normalize_name(name: str) -> str:
    return " ".join(name.strip().lower().split())


def card_from_scryfall(data: dict[str, Any]) -> Card:
    """Build domain Card from a Scryfall card object."""
    mana_cost_raw = data.get("mana_cost")
    cmc = data.get("cmc")
    oracle_text = data.get("oracle_text")
    type_line = data.get("type_line") or ""
    colors = list(data.get("colors") or [])
    produced = data.get("produced_mana")

    # MDFC / split: prefer front face for casting cost; merge produced mana
    faces_data = data.get("card_faces") or []
    if not mana_cost_raw and faces_data:
        mana_cost_raw = faces_data[0].get("mana_cost")
        if cmc is None:
            cmc = data.get("cmc", 0)
        if not oracle_text:
            oracle_text = "\n".join(
                f.get("oracle_text") or "" for f in faces_data if f.get("oracle_text")
            )
        if not type_line:
            type_line = " // ".join(f.get("type_line") or "" for f in faces_data)
        if not colors:
            colors = list(faces_data[0].get("colors") or [])
        if not produced:
            merged: list[str] = []
            for f in faces_data:
                for c in f.get("produced_mana") or []:
                    if c not in merged:
                        merged.append(c)
            produced = merged or None

    cost = ManaCost.parse(mana_cost_raw, float(cmc) if cmc is not None else None)
    return Card(
        oracle_id=data.get("oracle_id") or data.get("id") or "",
        scryfall_id=data.get("id") or "",
        name=data.get("name") or "",
        mana_cost=cost,
        type_line=type_line,
        oracle_text=oracle_text,
        colors=colors,
        color_identity=list(data.get("color_identity") or []),
        produced_mana=list(produced) if produced else None,
        legalities=dict(data.get("legalities") or {}),
        layout=data.get("layout") or "normal",
        raw=data,
    )


def card_from_cache(row: CardCache) -> Card:
    cost = ManaCost.parse(row.mana_cost, row.cmc)
    return Card(
        oracle_id=row.oracle_id,
        scryfall_id=row.scryfall_id,
        name=row.name,
        mana_cost=cost,
        type_line=row.type_line,
        oracle_text=row.oracle_text,
        colors=list(row.colors or []),
        color_identity=list(row.color_identity or []),
        produced_mana=list(row.produced_mana) if row.produced_mana else None,
        legalities=dict(row.legalities or {}),
        layout=row.layout,
        raw=dict(row.raw or {}),
    )


class RateLimiter:
    def __init__(self, min_interval_ms: int) -> None:
        self._interval = max(min_interval_ms, 0) / 1000.0
        self._lock = asyncio.Lock()
        self._last = 0.0

    async def wait(self) -> None:
        async with self._lock:
            now = time.monotonic()
            delay = self._interval - (now - self._last)
            if delay > 0:
                await asyncio.sleep(delay)
            self._last = time.monotonic()


class ScryfallClient:
    def __init__(
        self,
        user_agent: str,
        min_interval_ms: int = 100,
        base_url: str = "https://api.scryfall.com",
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.user_agent = user_agent
        self._limiter = RateLimiter(min_interval_ms)
        self._client: httpx.AsyncClient | None = None
        self._sets_cache: list[dict[str, Any]] | None = None

    async def __aenter__(self) -> ScryfallClient:
        self._client = httpx.AsyncClient(
            base_url=self.base_url,
            headers={
                "User-Agent": self.user_agent,
                "Accept": "application/json",
            },
            timeout=30.0,
        )
        return self

    async def __aexit__(self, *args: object) -> None:
        if self._client:
            await self._client.aclose()
            self._client = None

    @property
    def client(self) -> httpx.AsyncClient:
        if not self._client:
            raise RuntimeError("ScryfallClient not started; use async with")
        return self._client

    async def _request(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        json: Any = None,
        retries: int = 3,
    ) -> dict[str, Any]:
        last_exc: Exception | None = None
        for attempt in range(retries):
            await self._limiter.wait()
            try:
                resp = await self.client.request(method, path, params=params, json=json)
                if resp.status_code == 429:
                    retry_after = float(resp.headers.get("Retry-After", "1"))
                    log.warning("scryfall_rate_limited", retry_after=retry_after, attempt=attempt)
                    await asyncio.sleep(retry_after)
                    continue
                if resp.status_code >= 500:
                    await asyncio.sleep(0.5 * (attempt + 1))
                    continue
                if resp.status_code == 404:
                    return {"object": "error", "status": 404, "details": resp.json()}
                resp.raise_for_status()
                return resp.json()
            except Exception as exc:  # noqa: BLE001
                last_exc = exc
                await asyncio.sleep(0.5 * (attempt + 1))
        raise RuntimeError(f"Scryfall request failed: {method} {path}") from last_exc

    async def fetch_collection(self, identifiers: list[dict[str, str]]) -> tuple[list[dict], list[dict]]:
        """POST /cards/collection — max 75 identifiers."""
        data = await self._request("POST", "/cards/collection", json={"identifiers": identifiers})
        return list(data.get("data") or []), list(data.get("not_found") or [])

    async def search(self, query: str, *, unique: str = "cards") -> list[dict[str, Any]]:
        cards: list[dict[str, Any]] = []
        params: dict[str, Any] = {"q": query, "unique": unique}
        page = 1
        while True:
            params["page"] = page
            data = await self._request("GET", "/cards/search", params=params)
            if data.get("object") == "error":
                break
            cards.extend(data.get("data") or [])
            if not data.get("has_more"):
                break
            page += 1
        return cards

    async def named(self, name: str, fuzzy: bool = True) -> dict[str, Any] | None:
        params = {"fuzzy" if fuzzy else "exact": name}
        data = await self._request("GET", "/cards/named", params=params)
        if data.get("object") == "error":
            return None
        return data

    async def get_sets(self) -> list[dict[str, Any]]:
        if self._sets_cache is not None:
            return self._sets_cache
        data = await self._request("GET", "/sets")
        self._sets_cache = list(data.get("data") or [])
        return self._sets_cache


class CardResolver:
    """Resolve card names via DB cache + Scryfall collection API."""

    def __init__(self, session: AsyncSession, scryfall: ScryfallClient) -> None:
        self.session = session
        self.scryfall = scryfall

    async def _get_cached(self, name: str) -> Card | None:
        norm = normalize_name(name)
        result = await self.session.execute(
            select(CardCache).where(CardCache.name_normalized == norm)
        )
        row = result.scalar_one_or_none()
        return card_from_cache(row) if row else None

    async def _upsert_cache(self, data: dict[str, Any]) -> Card:
        card = card_from_scryfall(data)
        norm = normalize_name(card.name)
        # Also cache front-face-only name for MDFCs
        front_name = card.name.split("//")[0].strip()
        front_norm = normalize_name(front_name)

        result = await self.session.execute(
            select(CardCache).where(CardCache.oracle_id == card.oracle_id)
        )
        row = result.scalar_one_or_none()
        payload = {
            "oracle_id": card.oracle_id,
            "name": card.name,
            "name_normalized": front_norm if "//" in card.name else norm,
            "scryfall_id": card.scryfall_id,
            "mana_cost": card.mana_cost.raw or None,
            "cmc": card.cmc,
            "type_line": card.type_line,
            "oracle_text": card.oracle_text,
            "colors": card.colors,
            "color_identity": card.color_identity,
            "produced_mana": card.produced_mana,
            "legalities": card.legalities,
            "layout": card.layout,
            "raw": {
                k: data.get(k)
                for k in (
                    "id",
                    "oracle_id",
                    "name",
                    "mana_cost",
                    "cmc",
                    "type_line",
                    "oracle_text",
                    "colors",
                    "color_identity",
                    "produced_mana",
                    "legalities",
                    "layout",
                    "card_faces",
                )
                if k in data
            },
        }
        if row:
            for key, value in payload.items():
                setattr(row, key, value)
        else:
            row = CardCache(**payload)
            self.session.add(row)

        # Secondary cache row for full MDFC name if different
        if front_norm != norm and "//" in card.name:
            result2 = await self.session.execute(
                select(CardCache).where(CardCache.name_normalized == norm)
            )
            if result2.scalar_one_or_none() is None:
                # Skip duplicate unique constraint on name_normalized — already have front
                pass

        await self.session.commit()
        return card

    async def resolve_names(self, names: list[str]) -> tuple[dict[str, Card], list[str]]:
        """Return mapping name->Card and list of unresolved original names."""
        resolved: dict[str, Card] = {}
        missing: list[str] = []

        unique_names: list[str] = []
        seen: set[str] = set()
        for name in names:
            key = normalize_name(name)
            if key in seen:
                continue
            seen.add(key)
            unique_names.append(name)

        need_fetch: list[str] = []
        for name in unique_names:
            cached = await self._get_cached(name)
            if cached:
                resolved[normalize_name(name)] = cached
                # also map exact original variants later
            else:
                need_fetch.append(name)

        # Batch fetch in chunks of 75
        for i in range(0, len(need_fetch), 75):
            chunk = need_fetch[i : i + 75]
            identifiers = [{"name": n.split("//")[0].strip()} for n in chunk]
            found, not_found = await self.scryfall.fetch_collection(identifiers)

            found_by_norm: dict[str, dict] = {}
            for data in found:
                card_name = data.get("name") or ""
                found_by_norm[normalize_name(card_name)] = data
                found_by_norm[normalize_name(card_name.split("//")[0])] = data

            for name in chunk:
                norm = normalize_name(name)
                front = normalize_name(name.split("//")[0])
                data = found_by_norm.get(norm) or found_by_norm.get(front)
                if data:
                    card = await self._upsert_cache(data)
                    resolved[norm] = card
                else:
                    # Fuzzy fallback for single misses
                    fuzzy = await self.scryfall.named(name.split("//")[0].strip(), fuzzy=True)
                    if fuzzy:
                        card = await self._upsert_cache(fuzzy)
                        resolved[norm] = card
                    else:
                        missing.append(name)

            # Mark explicit not_found that weren't recovered
            for nf in not_found:
                nf_name = nf.get("name") or ""
                if nf_name and normalize_name(nf_name) not in resolved:
                    if nf_name not in missing:
                        # may already be in missing from loop
                        pass

        # Build response keyed by original unique names
        out: dict[str, Card] = {}
        unresolved: list[str] = []
        for name in unique_names:
            card = resolved.get(normalize_name(name))
            if card:
                out[name] = card
            else:
                unresolved.append(name)
        # Include any fuzzy-miss leftovers
        for m in missing:
            if m not in unresolved and normalize_name(m) not in {normalize_name(n) for n in out}:
                unresolved.append(m)
        return out, unresolved
