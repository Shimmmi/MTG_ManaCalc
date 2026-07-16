"""Standard premiere set filtering for /analyze_set picker."""

from __future__ import annotations

from typing import Any

PREMIERE_SET_TYPES = frozenset({"expansion", "core"})
MIN_CARDS_PER_SET = 25


def is_premiere_set_type(set_type: str | None) -> bool:
    return (set_type or "").lower() in PREMIERE_SET_TYPES


def filter_premiere_set_codes(
    counts: dict[str, int],
    sets_by_code: dict[str, dict[str, Any]],
    *,
    min_cards: int = MIN_CARDS_PER_SET,
) -> list[str]:
    """Return premiere expansion/core codes with enough catalog cards, newest first."""
    scored: list[tuple[str, str]] = []  # (released_at, code)
    for code, n in counts.items():
        if not code or n < min_cards:
            continue
        meta = sets_by_code.get(code.upper()) or sets_by_code.get(code.lower())
        if not meta:
            continue
        if not is_premiere_set_type(meta.get("set_type")):
            continue
        released = meta.get("released_at") or "1970-01-01"
        scored.append((released, code.upper()))
    scored.sort(key=lambda t: t[0], reverse=True)
    return [code for _, code in scored]


def pick_premiere_printing(
    printings: list[dict[str, Any]],
) -> dict[str, Any] | None:
    """Newest paper expansion/core printing from a list of card objects."""
    candidates: list[tuple[str, dict[str, Any]]] = []
    for p in printings:
        if p.get("digital"):
            continue
        if not is_premiere_set_type(p.get("set_type")):
            continue
        released = p.get("released_at") or "1970-01-01"
        candidates.append((released, p))
    if not candidates:
        return None
    candidates.sort(key=lambda t: t[0], reverse=True)
    return candidates[0][1]


def index_sets_by_code(sets: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    for s in sets:
        code = (s.get("code") or "").upper()
        if code:
            out[code] = s
            out[code.lower()] = s
    return out
