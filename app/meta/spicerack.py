from __future__ import annotations

from typing import Any

import httpx

from app.logging_setup import get_logger

log = get_logger(__name__)


async def fetch_standard_decklists(
    *,
    base_url: str = "https://api.spicerack.gg",
    api_key: str = "",
    lookback_days: int = 30,
    timeout: float = 60.0,
) -> list[dict[str, Any]]:
    """Fetch Standard tournament decklists from Spicerack Public Decklist API."""
    url = f"{base_url.rstrip('/')}/api/export-decklists/"
    params = {
        "event_format": "STANDARD",
        "num_days": lookback_days,
        "decklist_as_text": "true",
    }
    headers = {"User-Agent": "ManaCalcBot/0.1", "Accept": "application/json"}
    if api_key:
        headers["X-API-Key"] = api_key

    async with httpx.AsyncClient(timeout=timeout, follow_redirects=True) as client:
        resp = await client.get(url, params=params, headers=headers)
        resp.raise_for_status()
        data = resp.json()

    if isinstance(data, list):
        return data
    if isinstance(data, dict):
        for key in ("results", "tournaments", "data"):
            if isinstance(data.get(key), list):
                return data[key]
    log.warning("spicerack_unexpected_shape", type=type(data).__name__)
    return []


def extract_decklist_texts(tournaments: list[dict[str, Any]]) -> list[str]:
    """Pull plaintext decklists from Spicerack tournament payloads."""
    texts: list[str] = []
    for tourney in tournaments:
        standings = tourney.get("standings") or tourney.get("results") or []
        if isinstance(standings, dict):
            standings = standings.get("results") or []
        for row in standings:
            if not isinstance(row, dict):
                continue
            text = (
                row.get("decklist_as_text")
                or row.get("plaintext_list")
                or row.get("decklist_text")
                or row.get("decklist")
            )
            if isinstance(text, str) and text.strip():
                texts.append(text.strip())
                continue
            # Nested deck object
            deck = row.get("deck") or {}
            if isinstance(deck, dict):
                nested = (
                    deck.get("decklist_as_text")
                    or deck.get("plaintext_list")
                    or deck.get("text")
                )
                if isinstance(nested, str) and nested.strip():
                    texts.append(nested.strip())
    return texts
