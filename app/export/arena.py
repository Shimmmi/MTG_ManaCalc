from __future__ import annotations

from typing import Any

from app.domain import Card, Deck
from app.scryfall import ScryfallClient


def _arena_printing(card: Card) -> tuple[str | None, str | None]:
    """Prefer Arena-legal printing from Scryfall raw payload."""
    raw = card.raw or {}
    games = raw.get("games") or []
    set_code = raw.get("set")
    collector = raw.get("collector_number")
    if "arena" in games and set_code and collector is not None:
        return str(set_code).upper(), str(collector)

    # Try card faces / nested — usually same set
    if set_code and collector is not None:
        return str(set_code).upper(), str(collector)
    return None, None


async def resolve_arena_printing(
    scryfall: ScryfallClient,
    card: Card,
) -> tuple[str | None, str | None]:
    """If raw lacks arena game, try named search for an Arena printing."""
    set_code, collector = _arena_printing(card)
    if set_code and "arena" in (card.raw or {}).get("games", []):
        return set_code, collector
    try:
        data = await scryfall.named(card.name.split("//")[0].strip(), fuzzy=False)
        if not data:
            return set_code, collector
        games = data.get("games") or []
        if "arena" in games:
            return (
                str(data.get("set") or "").upper() or None,
                str(data.get("collector_number"))
                if data.get("collector_number") is not None
                else None,
            )
        if data.get("set") and data.get("collector_number") is not None:
            return str(data["set"]).upper(), str(data["collector_number"])
    except Exception:  # noqa: BLE001
        pass
    return set_code, collector


def format_arena_line(quantity: int, name: str, set_code: str | None, collector: str | None) -> str:
    name = name.split("//")[0].strip()
    if set_code and collector is not None:
        return f"{quantity} {name} ({set_code}) {collector}"
    return f"{quantity} {name}"


def format_arena_decklist(
    deck: Deck,
    *,
    printings: dict[str, tuple[str | None, str | None]] | None = None,
) -> str:
    """
    MTG Arena import format:
      Deck
      4 Card Name (SET) 123
      ...
      Sideboard
      ...
    """
    printings = printings or {}
    lines = ["Deck"]
    for entry in deck.mainboard:
        name = entry.card.name
        key = name.split("//")[0].strip()
        set_code, collector = printings.get(key, _arena_printing(entry.card))
        lines.append(format_arena_line(entry.quantity, name, set_code, collector))
    if deck.sideboard:
        lines.append("")
        lines.append("Sideboard")
        for entry in deck.sideboard:
            name = entry.card.name
            key = name.split("//")[0].strip()
            set_code, collector = printings.get(key, _arena_printing(entry.card))
            lines.append(format_arena_line(entry.quantity, name, set_code, collector))
    return "\n".join(lines)


async def build_arena_export(
    deck: Deck,
    scryfall: ScryfallClient | None = None,
) -> str:
    printings: dict[str, tuple[str | None, str | None]] = {}
    if scryfall is not None:
        seen: set[str] = set()
        for entry in list(deck.mainboard) + list(deck.sideboard):
            key = entry.card.name.split("//")[0].strip()
            if key in seen:
                continue
            seen.add(key)
            printings[key] = await resolve_arena_printing(scryfall, entry.card)
    return format_arena_decklist(deck, printings=printings)
