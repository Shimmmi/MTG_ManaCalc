from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass, field
from typing import Any

from app.domain import Archetype, Card, Deck, DeckEntry, FormatName
from app.ingest import ParsedDeck
from app.scryfall import CardResolver, normalize_name


CHEAP_DRAW_HINTS = (
    "draw a card",
    "surveil 1",
    "scry 1",
    "look at the top",
)
CHEAP_RAMP_HINTS = (
    "add {g}",
    "add {c}",
    "add one mana",
    "search your library for a basic land",
    "put a land",
)


@dataclass
class AnalysisReport:
    deck_size: int
    sideboard_size: int
    land_count: int
    nonland_count: int
    avg_mv: float
    mana_curve: dict[int, int]  # cmc bucket -> count
    pips_total: dict[str, int]
    pips_by_cmc: dict[int, dict[str, int]]
    color_pip_share: dict[str, float]
    color_identity: list[str]
    archetype: Archetype
    karsten_lands: float
    cheap_draw_count: int
    cheap_ramp_count: int
    mdfc_land_spell: int
    nonland_mana_sources: int
    legality_warnings: list[str] = field(default_factory=list)
    unresolved: list[str] = field(default_factory=list)
    gaps: list[str] = field(default_factory=list)
    board_notes: list[str] = field(default_factory=list)
    resolved_aliases: list[tuple[str, str]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "deck_size": self.deck_size,
            "sideboard_size": self.sideboard_size,
            "land_count": self.land_count,
            "nonland_count": self.nonland_count,
            "avg_mv": self.avg_mv,
            "mana_curve": {str(k): v for k, v in self.mana_curve.items()},
            "pips_total": self.pips_total,
            "pips_by_cmc": {
                str(k): v for k, v in self.pips_by_cmc.items()
            },
            "color_pip_share": self.color_pip_share,
            "color_identity": self.color_identity,
            "archetype": self.archetype.value,
            "karsten_lands": self.karsten_lands,
            "cheap_draw_count": self.cheap_draw_count,
            "cheap_ramp_count": self.cheap_ramp_count,
            "mdfc_land_spell": self.mdfc_land_spell,
            "nonland_mana_sources": self.nonland_mana_sources,
            "legality_warnings": self.legality_warnings,
            "unresolved": self.unresolved,
            "gaps": self.gaps,
            "board_notes": self.board_notes,
            "resolved_aliases": [list(p) for p in self.resolved_aliases],
        }


def is_cheap_draw(card: Card) -> bool:
    if card.is_land or card.cmc > 2:
        return False
    text = (card.oracle_text or "").lower()
    return any(h in text for h in CHEAP_DRAW_HINTS)


def is_cheap_ramp(card: Card) -> bool:
    if card.is_land:
        return False
    if card.cmc > 2:
        return False
    text = (card.oracle_text or "").lower()
    type_line = card.type_line.lower()
    if "creature" in type_line and any(
        x in text for x in ("{t}: add", "add {", "mana of any color")
    ):
        return True
    return any(h in text for h in CHEAP_RAMP_HINTS)


def is_nonland_mana_source(card: Card) -> bool:
    if card.is_land:
        return False
    text = (card.oracle_text or "").lower()
    return "{t}: add" in text or "add {" in text or "add one mana" in text


def is_mdfc_land_spell(card: Card) -> bool:
    if card.layout not in ("modal_dfc", "transform", "meld"):
        return False
    # Land on one face, spell on other
    faces = (card.raw or {}).get("card_faces") or []
    if len(faces) < 2:
        return "//" in card.type_line and "Land" in card.type_line
    types = [f.get("type_line") or "" for f in faces]
    has_land = any("Land" in t for t in types)
    has_nonland = any("Land" not in t for t in types)
    return has_land and has_nonland


def karsten_land_count(
    avg_mv: float,
    cheap_draw: int,
    cheap_ramp: int,
    mdfc_count: int = 0,
    mythic_mdfc: int = 0,
) -> float:
    """Frank Karsten updated regression for 60-card decks."""
    base = 19.59 + 1.90 * avg_mv - 0.28 * (cheap_draw + cheap_ramp)
    # MDFCs counted partially as lands in his model; we report suggested pure lands
    # subtracting the partial credit so user sees comparable land slots.
    adjustment = 0.38 * max(mdfc_count - mythic_mdfc, 0) + 0.74 * mythic_mdfc
    return base - adjustment


def detect_archetype(avg_mv: float, curve: dict[int, int], land_count: int) -> Archetype:
    low = curve.get(1, 0) + curve.get(2, 0)
    high = sum(curve.get(c, 0) for c in range(5, 16))
    total = sum(curve.values()) or 1
    if avg_mv <= 2.4 and low / total >= 0.55 and land_count <= 24:
        return Archetype.AGGRO
    if avg_mv >= 3.4 or high / total >= 0.25:
        if land_count >= 26:
            return Archetype.CONTROL
        return Archetype.RAMP if land_count >= 25 else Archetype.CONTROL
    if avg_mv >= 2.9:
        return Archetype.MIDRANGE
    return Archetype.MIDRANGE if land_count >= 24 else Archetype.AGGRO


def build_deck_from_parsed(
    parsed: ParsedDeck,
    resolved: dict[str, Card],
    unresolved: list[str],
    format_name: FormatName = FormatName.STANDARD,
) -> Deck:
    main: list[DeckEntry] = []
    side: list[DeckEntry] = []
    for line in parsed.lines:
        card = resolved.get(line.name) or resolved.get(normalize_name(line.name))
        # try front face key
        if not card:
            for key, value in resolved.items():
                if normalize_name(key) == normalize_name(line.name):
                    card = value
                    break
        if not card:
            continue
        entry = DeckEntry(card=card, quantity=line.quantity, board=line.board)
        if line.board == "side":
            side.append(entry)
        else:
            main.append(entry)
    deck = Deck(
        mainboard=main,
        sideboard=side,
        format_name=format_name,
        unresolved=list(unresolved),
    )
    return deck


def analyze_deck(deck: Deck) -> AnalysisReport:
    nonlands = deck.nonland_entries()
    lands = deck.land_entries()
    land_count = sum(e.quantity for e in lands)
    nonland_count = sum(e.quantity for e in nonlands)

    curve: dict[int, int] = defaultdict(int)
    pips_total: Counter[str] = Counter()
    pips_by_cmc: dict[int, Counter[str]] = defaultdict(Counter)
    identity: set[str] = set()
    total_mv = 0.0
    cheap_draw = 0
    cheap_ramp = 0
    mdfc = 0
    nonland_mana = 0
    warnings: list[str] = []

    for entry in nonlands:
        card = entry.card
        qty = entry.quantity
        cmc_bucket = int(card.cmc) if card.cmc < 7 else 7
        curve[cmc_bucket] += qty
        total_mv += card.cmc * qty
        for color, n in card.mana_cost.pips.items():
            if n:
                pips_total[color] += n * qty
                pips_by_cmc[cmc_bucket][color] += n * qty
        identity.update(card.color_identity)
        if is_cheap_draw(card):
            cheap_draw += qty
        if is_cheap_ramp(card):
            cheap_ramp += qty
        if is_nonland_mana_source(card):
            nonland_mana += qty
        if is_mdfc_land_spell(card):
            mdfc += qty
        if not card.is_legal(deck.format_name):
            warnings.append(f"Not legal in {deck.format_name.value}: {card.name}")

    for entry in lands:
        identity.update(entry.card.color_identity)
        if not entry.card.is_legal(deck.format_name):
            warnings.append(f"Not legal in {deck.format_name.value}: {entry.card.name}")

    avg_mv = (total_mv / nonland_count) if nonland_count else 0.0
    pip_sum = sum(pips_total.values()) or 1
    share = {c: round(pips_total.get(c, 0) / pip_sum * 100, 1) for c in "WUBRG" if pips_total.get(c)}

    archetype = detect_archetype(avg_mv, dict(curve), land_count)
    deck.archetype = archetype

    suggested = karsten_land_count(avg_mv, cheap_draw, cheap_ramp, mdfc_count=mdfc)

    gaps: list[str] = []
    board_notes: list[str] = []
    if deck.main_size == 60 and deck.side_size == 15:
        board_notes.append("Main 60 + Sideboard 15 — разделение OK")
    elif deck.main_size == 75 and deck.side_size == 0:
        warnings.append(
            "75 карт в main без sideboard — укажите Sideboard или пустую строку "
            "между main и SB (анализ считает весь main)."
        )
    elif deck.main_size == 60 and 0 < deck.side_size != 15:
        board_notes.append(
            f"Main 60 + Sideboard {deck.side_size} (для Standard обычно 15)"
        )
    if deck.main_size < 60:
        warnings.append(f"Mainboard has {deck.main_size} cards (Standard expects 60+).")
    if deck.side_size > 15:
        warnings.append(f"Sideboard has {deck.side_size} cards (max 15).")
    diff = land_count - suggested
    if diff <= -2:
        gaps.append(
            f"Land count {land_count} is ~{abs(diff):.1f} below Karsten baseline ({suggested:.1f})."
        )
    elif diff >= 3:
        gaps.append(
            f"Land count {land_count} is ~{diff:.1f} above Karsten baseline ({suggested:.1f})."
        )

    # Colored source gaps vs Karsten tables (approx for early double pips)
    for color, pips in pips_total.items():
        if pips >= 8:
            # rough: need ~14 sources for single pip T1 density; flag if few producing lands
            producing = 0
            for e in lands:
                produced = e.card.produced_mana or []
                if color in produced or (e.card.is_basic_land and color in e.card.color_identity):
                    producing += e.quantity
                elif color in e.card.color_identity and e.card.is_land:
                    producing += e.quantity
            if producing < 10 and share.get(color, 0) >= 20:
                gaps.append(
                    f"Only ~{producing} {color} sources for {pips} {color} pips "
                    f"({share.get(color, 0)}% of pips)."
                )

    return AnalysisReport(
        deck_size=deck.main_size,
        sideboard_size=deck.side_size,
        land_count=land_count,
        nonland_count=nonland_count,
        avg_mv=round(avg_mv, 2),
        mana_curve=dict(sorted(curve.items())),
        pips_total={c: pips_total[c] for c in "WUBRG" if pips_total[c]},
        pips_by_cmc={
            k: {c: v[c] for c in "WUBRG" if v[c]} for k, v in sorted(pips_by_cmc.items())
        },
        color_pip_share=share,
        color_identity=sorted(identity, key=lambda c: "WUBRG".index(c) if c in "WUBRG" else 99),
        archetype=archetype,
        karsten_lands=round(suggested, 1),
        cheap_draw_count=cheap_draw,
        cheap_ramp_count=cheap_ramp,
        mdfc_land_spell=mdfc,
        nonland_mana_sources=nonland_mana,
        legality_warnings=warnings,
        unresolved=list(deck.unresolved),
        gaps=gaps,
        board_notes=board_notes,
    )


def format_analysis_message(
    deck: Deck,
    report: AnalysisReport,
    *,
    include_builder_commands: bool = False,
) -> str:
    curve_parts = [f"{k}:{v}" for k, v in report.mana_curve.items()]
    pips = ", ".join(f"{c}={n}" for c, n in report.pips_total.items()) or "none"
    share = ", ".join(f"{c} {p}%" for c, p in report.color_pip_share.items()) or "—"
    colors = "".join(report.color_identity) or "C"

    size_line = f"Size: <b>{report.deck_size}</b> main (+{report.sideboard_size} SB) · Colors: {colors}"
    if report.deck_size == 60 and report.sideboard_size == 15:
        size_line += " · <b>60+15 OK</b>"

    lines = [
        f"<b>Deck analysis</b> ({deck.format_name.value.title()})",
        size_line,
        f"Archetype (auto): <b>{report.archetype.value}</b>",
        f"Lands: <b>{report.land_count}</b> · Nonlands: {report.nonland_count}",
        f"Avg MV: <b>{report.avg_mv}</b> · Karsten lands ≈ <b>{report.karsten_lands}</b>",
        f"Curve (CMC→qty): {' '.join(curve_parts) or '—'}",
        f"Pips: {pips}",
        f"Pip share: {share}",
    ]
    if report.board_notes:
        lines.append("")
        lines.append("<b>Main / Sideboard</b>")
        lines.extend(f"• {n}" for n in report.board_notes[:5])
    if report.nonland_mana_sources:
        lines.append(f"Non-land mana sources: {report.nonland_mana_sources}")
    lines.append("")
    from app.analysis.mana_sources import analyze_mana_sources, format_mana_sources_brief

    lines.append(format_mana_sources_brief(analyze_mana_sources(deck)))
    try:
        from app.simulation.lands import describe_land_plugins

        plugins = describe_land_plugins(deck)
        if plugins:
            lines.append("")
            lines.append("<b>Special lands in sim</b>")
            lines.extend(f"• {p}" for p in plugins[:10])
    except Exception:  # noqa: BLE001
        pass
    if report.resolved_aliases:
        lines.append("")
        lines.append("<b>Понял как</b> (fuzzy Scryfall)")
        for orig, actual in report.resolved_aliases[:8]:
            lines.append(f"• {orig} → {actual}")
    if report.gaps:
        lines.append("")
        lines.append("<b>Gaps</b>")
        lines.extend(f"• {g}" for g in report.gaps[:8])
    if report.legality_warnings:
        lines.append("")
        lines.append("<b>Warnings</b>")
        lines.extend(f"• {w}" for w in report.legality_warnings[:10])
    if report.unresolved:
        lines.append("")
        lines.append("<b>Unresolved</b>: " + ", ".join(report.unresolved[:15]))
    lines.append("")
    if include_builder_commands:
        lines.append("Next: /simulate · /adjust · /byd · /export")
    else:
        lines.append("Next: /simulate · /export")
    return "\n".join(lines)


async def resolve_and_analyze(
    parsed: ParsedDeck,
    resolver: CardResolver,
    format_name: FormatName = FormatName.STANDARD,
) -> tuple[Deck, AnalysisReport]:
    names = [line.name for line in parsed.lines]
    resolved, unresolved = await resolver.resolve_names(names)
    # Map by original names from resolve_names
    deck = build_deck_from_parsed(parsed, resolved, unresolved, format_name)
    # Attach parse errors
    if parsed.errors:
        deck.unresolved.extend(parsed.errors)
    report = analyze_deck(deck)
    aliases: list[tuple[str, str]] = []
    for orig, card in resolved.items():
        actual = card.name.split("//")[0].strip()
        if normalize_name(orig) not in {normalize_name(card.name), normalize_name(actual)}:
            aliases.append((orig, card.name))
    report.resolved_aliases = aliases
    # Prefer parser notes if analyze didn't already add the same confirmation
    for note in parsed.notes:
        if note not in report.board_notes and note not in report.legality_warnings:
            if "75 карт" in note or "без sideboard" in note:
                report.legality_warnings.append(note)
            else:
                report.board_notes.append(note)
    return deck, report
