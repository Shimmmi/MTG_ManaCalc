from __future__ import annotations

import re
from dataclasses import dataclass, field
from enum import Enum
from typing import Any


COLOR_PIP_RE = re.compile(r"\{([WUBRG])\}")
GENERIC_RE = re.compile(r"\{(\d+)\}")
HYBRID_RE = re.compile(r"\{([WUBRG])/([WUBRG])\}")
PHYREXIAN_RE = re.compile(r"\{([WUBRG])/P\}")
X_RE = re.compile(r"\{X\}")


class FormatName(str, Enum):
    STANDARD = "standard"
    MODERN = "modern"
    PIONEER = "pioneer"
    LEGACY = "legacy"
    COMMANDER = "commander"


class Archetype(str, Enum):
    AGGRO = "aggro"
    MIDRANGE = "midrange"
    CONTROL = "control"
    RAMP = "ramp"
    UNKNOWN = "unknown"


@dataclass(frozen=True)
class ManaCost:
    raw: str
    cmc: float
    pips: dict[str, int]  # WUBRG counts (colored symbols)
    generic: int
    has_x: bool = False
    hybrid_pairs: tuple[tuple[str, str], ...] = ()

    @classmethod
    def parse(cls, mana_cost: str | None, cmc: float | None = None) -> ManaCost:
        raw = mana_cost or ""
        pips: dict[str, int] = {"W": 0, "U": 0, "B": 0, "R": 0, "G": 0}
        for match in COLOR_PIP_RE.finditer(raw):
            pips[match.group(1)] += 1
        hybrid_pairs: list[tuple[str, str]] = []
        for match in HYBRID_RE.finditer(raw):
            a, b = match.group(1), match.group(2)
            hybrid_pairs.append((a, b))
            # Count as half-pip each for aggregate stats (Karsten-style soft count)
            pips[a] += 1
            # Don't double-count both fully; prefer first for strict — we keep both +1
            # and reduce later in strict castability. For pip stats, count each as 0.5
            # but we use ints — so count both and note hybrid in hybrid_pairs.
        for match in PHYREXIAN_RE.finditer(raw):
            pips[match.group(1)] += 1
        generic = 0
        for match in GENERIC_RE.finditer(raw):
            generic += int(match.group(1))
        has_x = bool(X_RE.search(raw))
        computed_cmc = cmc if cmc is not None else float(
            generic + sum(pips.values())  # hybrid overcount acceptable for fallback
        )
        return cls(
            raw=raw,
            cmc=float(computed_cmc),
            pips=pips,
            generic=generic,
            has_x=has_x,
            hybrid_pairs=tuple(hybrid_pairs),
        )

    @property
    def colored_pip_count(self) -> int:
        return sum(self.pips.values())

    def requires_color(self, color: str) -> int:
        return self.pips.get(color, 0)


@dataclass
class CardFace:
    name: str
    mana_cost: ManaCost
    type_line: str
    oracle_text: str | None
    colors: list[str]
    produced_mana: list[str] | None = None


@dataclass
class Card:
    oracle_id: str
    scryfall_id: str
    name: str
    mana_cost: ManaCost
    type_line: str
    oracle_text: str | None
    colors: list[str]
    color_identity: list[str]
    produced_mana: list[str] | None
    legalities: dict[str, str]
    layout: str
    faces: list[CardFace] = field(default_factory=list)
    raw: dict[str, Any] = field(default_factory=dict)

    @property
    def is_land(self) -> bool:
        return "Land" in self.type_line

    @property
    def is_basic_land(self) -> bool:
        return self.is_land and "Basic" in self.type_line

    @property
    def cmc(self) -> float:
        return self.mana_cost.cmc

    def is_legal(self, fmt: FormatName | str) -> bool:
        key = fmt.value if isinstance(fmt, FormatName) else str(fmt)
        return self.legalities.get(key, "not_legal") == "legal"


@dataclass
class DeckEntry:
    card: Card
    quantity: int
    board: str = "main"  # main | side


@dataclass
class Deck:
    mainboard: list[DeckEntry] = field(default_factory=list)
    sideboard: list[DeckEntry] = field(default_factory=list)
    format_name: FormatName = FormatName.STANDARD
    archetype: Archetype = Archetype.UNKNOWN
    unresolved: list[str] = field(default_factory=list)

    @property
    def main_size(self) -> int:
        return sum(e.quantity for e in self.mainboard)

    @property
    def side_size(self) -> int:
        return sum(e.quantity for e in self.sideboard)

    def iter_main_copies(self) -> list[Card]:
        cards: list[Card] = []
        for entry in self.mainboard:
            cards.extend([entry.card] * entry.quantity)
        return cards

    def nonland_entries(self) -> list[DeckEntry]:
        return [e for e in self.mainboard if not e.card.is_land]

    def land_entries(self) -> list[DeckEntry]:
        return [e for e in self.mainboard if e.card.is_land]

    def land_count(self) -> int:
        return sum(e.quantity for e in self.land_entries())

    def to_serializable(self) -> dict[str, Any]:
        def ser_entry(e: DeckEntry) -> dict[str, Any]:
            return {
                "name": e.card.name,
                "quantity": e.quantity,
                "board": e.board,
                "oracle_id": e.card.oracle_id,
                "mana_cost": e.card.mana_cost.raw,
                "cmc": e.card.cmc,
                "type_line": e.card.type_line,
                "colors": e.card.colors,
                "color_identity": e.card.color_identity,
                "produced_mana": e.card.produced_mana,
                "oracle_text": e.card.oracle_text,
                "layout": e.card.layout,
                "legalities": e.card.legalities,
            }

        return {
            "format": self.format_name.value,
            "archetype": self.archetype.value,
            "mainboard": [ser_entry(e) for e in self.mainboard],
            "sideboard": [ser_entry(e) for e in self.sideboard],
            "unresolved": list(self.unresolved),
        }

    @classmethod
    def from_serializable(cls, data: dict[str, Any]) -> Deck:
        def load_entry(item: dict[str, Any]) -> DeckEntry:
            cost = ManaCost.parse(item.get("mana_cost"), item.get("cmc"))
            card = Card(
                oracle_id=item.get("oracle_id", ""),
                scryfall_id=item.get("scryfall_id", ""),
                name=item["name"],
                mana_cost=cost,
                type_line=item.get("type_line", ""),
                oracle_text=item.get("oracle_text"),
                colors=list(item.get("colors") or []),
                color_identity=list(item.get("color_identity") or []),
                produced_mana=item.get("produced_mana"),
                legalities=dict(item.get("legalities") or {}),
                layout=item.get("layout", "normal"),
            )
            return DeckEntry(card=card, quantity=int(item["quantity"]), board=item.get("board", "main"))

        fmt = FormatName(data.get("format", "standard"))
        arch = Archetype(data.get("archetype", "unknown"))
        return cls(
            mainboard=[load_entry(i) for i in data.get("mainboard", [])],
            sideboard=[load_entry(i) for i in data.get("sideboard", [])],
            format_name=fmt,
            archetype=arch,
            unresolved=list(data.get("unresolved") or []),
        )


@dataclass
class ParsedLine:
    quantity: int
    name: str
    set_code: str | None = None
    collector_number: str | None = None
    board: str = "main"


@dataclass
class ParsedDeck:
    lines: list[ParsedLine] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    source_format: str = "text"
