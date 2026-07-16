from __future__ import annotations

from typing import Any
from urllib.parse import urlparse

import httpx

from app.logging_setup import get_logger

log = get_logger(__name__)


def format_http_error(exc: BaseException, *, host_hint: str = "") -> str:
    """Human-readable HTTP client errors (ConnectTimeout often has empty str)."""
    name = type(exc).__name__
    host = host_hint
    if not host:
        req = getattr(exc, "request", None)
        url = getattr(req, "url", None) if req is not None else None
        if url is not None:
            host = getattr(url, "host", None) or str(url)
    msg = str(exc).strip()
    if isinstance(exc, (httpx.ConnectTimeout, httpx.ConnectError)):
        where = host or "remote host"
        return (
            f"{name} to {where} "
            "(VPS egress blocked? set MAGICGG_BASE_URL to CF Worker proxy)"
        )
    if isinstance(exc, httpx.HTTPStatusError):
        code = exc.response.status_code if exc.response is not None else "?"
        where = host or "remote host"
        detail = ""
        try:
            detail = (exc.response.text or "")[:400]
        except Exception:  # noqa: BLE001
            pass
        detail_l = detail.lower()
        origin_down = code in (502, 522, 523, 524) and (
            "upstream-timeout" in detail_l
            or "failed to reach api.spicerack.gg" in detail_l
            or "failed to reach magic.gg" in detail_l
            or "could not reach api.spicerack.gg" in detail_l
        )
        if origin_down:
            host_l = (where or "").lower()
            if "magic" in host_l:
                return (
                    "magic.gg недоступен через CF Worker. "
                    "Проверьте MAGICGG_BASE_URL / status-check.sh. "
                    "/adjust работает на staple priors."
                )
            return (
                "Upstream API недоступен (даже через CF Worker). "
                "Worker в порядке; повторите /sync_meta позже. "
                "/adjust работает на staple priors."
            )
        if code in (522, 523, 524):
            return (
                f"HTTP {code} from {where} "
                "(Cloudflare could not reach api.spicerack.gg — origin down or blocked)"
            )
        return f"HTTP {code} from {where}" + (f": {detail[:200]}" if detail else "")
    if isinstance(exc, (httpx.ReadTimeout, httpx.WriteTimeout, httpx.TimeoutException)):
        where = f" to {host}" if host else ""
        return f"{name}{where}" + (f": {msg}" if msg else "")
    if msg:
        return f"{name}: {msg}"
    return f"{name}: {exc!r}"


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

    http_timeout = httpx.Timeout(timeout, connect=15.0)
    host = urlparse(base_url).hostname or "api.spicerack.gg"
    try:
        async with httpx.AsyncClient(timeout=http_timeout, follow_redirects=True) as client:
            resp = await client.get(url, params=params, headers=headers)
            resp.raise_for_status()
            data = resp.json()
    except Exception as exc:  # noqa: BLE001
        raise RuntimeError(format_http_error(exc, host_hint=host)) from exc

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
