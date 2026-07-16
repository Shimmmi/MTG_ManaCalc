from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field
from typing import Any

from app.analysis.etb import EtbMode, classify_etb
from app.domain import Card, Deck

PAIN_RE = re.compile(r"pay 2 life|you may pay 2 life|deals? \d+ damage to you", re.I)


@dataclass
class ManaSourceEntry:
    name: str
    quantity: int
    produces: list[str]
    enters_tapped: bool
    etb_mode: EtbMode
    is_land: bool
    is_basic: bool
    is_utility: bool
    is_mdfc: bool
    is_rock: bool
    tags: list[str] = field(default_factory=list)
    pain: bool = False
    oracle_snippet: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "quantity": self.quantity,
            "produces": self.produces,
            "enters_tapped": self.enters_tapped,
            "etb_mode": self.etb_mode,
            "is_land": self.is_land,
            "is_basic": self.is_basic,
            "is_utility": self.is_utility,
            "is_mdfc": self.is_mdfc,
            "is_rock": self.is_rock,
            "tags": self.tags,
            "pain": self.pain,
            "oracle_snippet": self.oracle_snippet,
        }


@dataclass
class CurvePressure:
    spell_name: str
    cmc: int
    color: str
    pips_of_color: int
    sources_available: int
    note: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "spell_name": self.spell_name,
            "cmc": self.cmc,
            "color": self.color,
            "pips_of_color": self.pips_of_color,
            "sources_available": self.sources_available,
            "note": self.note,
        }


@dataclass
class ManaSourceReport:
    sources: list[ManaSourceEntry]
    sources_per_color: dict[str, int]
    untapped_per_color: dict[str, int]
    tapland_count: int
    land_count: int
    nonland_rock_count: int
    mdfc_count: int
    utility_count: int
    pain_count: int
    curve_pressure: list[CurvePressure] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "sources": [s.to_dict() for s in self.sources],
            "sources_per_color": self.sources_per_color,
            "untapped_per_color": self.untapped_per_color,
            "tapland_count": self.tapland_count,
            "land_count": self.land_count,
            "nonland_rock_count": self.nonland_rock_count,
            "mdfc_count": self.mdfc_count,
            "utility_count": self.utility_count,
            "pain_count": self.pain_count,
            "curve_pressure": [c.to_dict() for c in self.curve_pressure],
            "notes": self.notes,
        }


def _oracle(card: Card) -> str:
    if card.oracle_text:
        return card.oracle_text
    faces = (card.raw or {}).get("card_faces") or []
    return "\n".join(f.get("oracle_text") or "" for f in faces)


def _produces(card: Card) -> list[str]:
    produced = list(card.produced_mana or [])
    if produced:
        return [c for c in produced if c in "WUBRG"]
    if card.is_basic_land:
        return [c for c in card.color_identity if c in "WUBRG"]
    # Any-color / choose-color heuristics from oracle
    text = _oracle(card).lower()
    if "mana of any color" in text or "mana of any type" in text:
        return list("WUBRG")
    return [c for c in card.color_identity if c in "WUBRG"]


def _etb_mode(card: Card) -> EtbMode:
    if not card.is_land:
        return "never"
    return classify_etb(_oracle(card))


def _oracle_snippet(card: Card, *, max_len: int = 160) -> str:
    text = " ".join(_oracle(card).split())
    if len(text) <= max_len:
        return text
    return text[: max_len - 1] + "…"


def _is_mdfc_land(card: Card) -> bool:
    if card.layout not in ("modal_dfc", "transform", "meld"):
        return False
    faces = (card.raw or {}).get("card_faces") or []
    if len(faces) < 2:
        return "//" in card.type_line and "Land" in card.type_line
    types = [f.get("type_line") or "" for f in faces]
    return any("Land" in t for t in types) and any("Land" not in t for t in types)


def _is_rock(card: Card) -> bool:
    if card.is_land:
        return False
    text = _oracle(card).lower()
    return "{t}: add" in text or "add {" in text or "add one mana" in text


def _is_utility_land(card: Card, produces: list[str]) -> bool:
    if not card.is_land or card.is_basic_land:
        return False
    text = _oracle(card).lower()
    hard = (
        "becomes a" in text and "creature" in text,
        "destroy target" in text,
        "exile target" in text,
        "search your library" in text,
        "return a land you control" in text,
        "sacrifice this land" in text or "{t}, sacrifice" in text,
    )
    if any(hard):
        return True
    # Non-fixing mono/rainbow with significant extra text
    color_n = len([c for c in produces if c in "WUBRG"])
    if color_n <= 1 or color_n >= 4:
        extra = re.sub(r"Add \{[WUBRGC]+\}\.?", "", _oracle(card), flags=re.I).strip()
        if len(extra) > 40:
            return True
    return False


def _classify_tags(
    card: Card, produces: list[str], utility: bool, etb: EtbMode
) -> list[str]:
    tags: list[str] = []
    text = _oracle(card).lower()
    if card.is_basic_land:
        tags.append("basic")
    if len(produces) >= 2:
        tags.append("dual")
    if len(produces) == 1 and not card.is_basic_land:
        tags.append("mono")
    if "you may pay 2 life" in text or "pay 2 life" in text:
        tags.append("pain_or_shock")
    if "as long as you control two or more other lands" in text:
        tags.append("check")
    if etb == "conditional":
        tags.append("conditional_etb")
    if utility:
        tags.append("utility")
    if _is_mdfc_land(card):
        tags.append("mdfc")
    if _is_rock(card):
        tags.append("rock")
    return tags


def analyze_mana_sources(deck: Deck) -> ManaSourceReport:
    sources: list[ManaSourceEntry] = []
    per_color: Counter[str] = Counter()
    untapped: Counter[str] = Counter()
    tapland = 0
    land_count = 0
    rocks = 0
    mdfc = 0
    utility = 0
    pain = 0

    for entry in deck.mainboard:
        card = entry.card
        qty = entry.quantity
        is_rock = _is_rock(card)
        is_mdfc = _is_mdfc_land(card)
        if not card.is_land and not is_rock and not is_mdfc:
            continue

        produces = _produces(card)
        etb = _etb_mode(card)
        # Only unconditionally tapped lands count as taplands / block untapped.
        tapped = etb == "always"
        util = _is_utility_land(card, produces)
        tags = _classify_tags(card, produces, util, etb)
        is_pain = bool(PAIN_RE.search(_oracle(card)))

        sources.append(
            ManaSourceEntry(
                name=card.name.split("//")[0].strip(),
                quantity=qty,
                produces=produces,
                enters_tapped=tapped,
                etb_mode=etb,
                is_land=card.is_land,
                is_basic=card.is_basic_land,
                is_utility=util,
                is_mdfc=is_mdfc,
                is_rock=is_rock and not card.is_land,
                tags=tags,
                pain=is_pain,
                oracle_snippet=_oracle_snippet(card) if card.is_land else "",
            )
        )

        if card.is_land:
            land_count += qty
            if tapped:
                tapland += qty
        if is_rock and not card.is_land:
            rocks += qty
        if is_mdfc:
            mdfc += qty
        if util:
            utility += qty
        if is_pain:
            pain += qty

        for c in produces:
            if c in "WUBRG":
                per_color[c] += qty
                if not tapped:
                    untapped[c] += qty

    # Curve pressure: early double-pip spells
    pressure: list[CurvePressure] = []
    notes: list[str] = []
    for entry in deck.nonland_entries():
        card = entry.card
        if card.cmc > 3 or card.cmc < 1:
            continue
        for color, n in card.mana_cost.pips.items():
            if n < 2 or color not in "WUBRG":
                continue
            avail = untapped.get(color, 0)
            # Rough Karsten-ish: double pip on CMC 1–2 wants ~16–18; CMC 3 ~14
            need = 18 if card.cmc <= 2 else 14
            note = "ok" if avail >= need - 4 else "thin"
            if avail < need - 6:
                note = "critical"
            pressure.append(
                CurvePressure(
                    spell_name=card.name,
                    cmc=int(card.cmc),
                    color=color,
                    pips_of_color=n,
                    sources_available=avail,
                    note=note,
                )
            )

    # Deduplicate pressure by (spell, color), keep worst
    seen: dict[tuple[str, str], CurvePressure] = {}
    for p in pressure:
        key = (p.spell_name, p.color)
        prev = seen.get(key)
        if prev is None or p.sources_available < prev.sources_available:
            seen[key] = p
    pressure = sorted(seen.values(), key=lambda x: (x.sources_available, x.spell_name))

    critical = [p for p in pressure if p.note == "critical"]
    if critical:
        notes.append(
            f"{len(critical)} early double-pip spell(s) look source-thin "
            f"(untapped {critical[0].color} ≈ {critical[0].sources_available})."
        )
    if land_count and tapland / land_count >= 0.45:
        notes.append(
            f"High tapland share: {tapland}/{land_count} lands always enter tapped "
            f"(conditional ETB lands are excluded)."
        )

    return ManaSourceReport(
        sources=sorted(sources, key=lambda s: (-s.quantity, s.name)),
        sources_per_color={c: per_color[c] for c in "WUBRG" if per_color[c]},
        untapped_per_color={c: untapped[c] for c in "WUBRG" if untapped[c]},
        tapland_count=tapland,
        land_count=land_count,
        nonland_rock_count=rocks,
        mdfc_count=mdfc,
        utility_count=utility,
        pain_count=pain,
        curve_pressure=pressure[:12],
        notes=notes,
    )


def format_mana_sources_brief(report: ManaSourceReport) -> str:
    """Short block for /analyze."""
    src = ", ".join(f"{c}={n}" for c, n in report.sources_per_color.items()) or "—"
    unt = ", ".join(f"{c}={n}" for c, n in report.untapped_per_color.items()) or "—"
    lines = [
        "<b>Mana sources</b>",
        f"Sources/color: {src}",
        f"Untapped/color: {unt}",
        f"Taplands: {report.tapland_count} · Utility lands: {report.utility_count}",
    ]
    if report.nonland_rock_count:
        lines.append(f"Non-land rocks: {report.nonland_rock_count}")
    for note in report.notes[:3]:
        lines.append(f"• {note}")
    thin = [p for p in report.curve_pressure if p.note in ("thin", "critical")][:3]
    for p in thin:
        lines.append(
            f"• {p.spell_name}: {p.pips_of_color}{p.color} @CMC{p.cmc} — "
            f"untapped {p.color} sources ≈ {p.sources_available} ({p.note})"
        )
    return "\n".join(lines)


def format_mana_sources_full(report: ManaSourceReport) -> str:
    """Detailed inventory for /adjust."""
    lines = [format_mana_sources_brief(report), "", "<b>Inventory</b>"]
    for s in report.sources[:30]:
        prod = "".join(s.produces) or "?"
        flags: list[str] = []
        if s.etb_mode == "always":
            flags.append("tapped")
        elif s.etb_mode == "conditional":
            flags.append("cond-etb")
        if s.pain:
            flags.append("pain")
        if s.is_utility:
            flags.append("util")
        if s.is_rock:
            flags.append("rock")
        if s.is_mdfc:
            flags.append("mdfc")
        flag_s = f" [{', '.join(flags)}]" if flags else ""
        lines.append(f"• {s.quantity} {s.name} ({prod}){flag_s}")
    return "\n".join(lines)
