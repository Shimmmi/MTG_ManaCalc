from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field

from sqlalchemy.ext.asyncio import AsyncSession

from app.analysis import analyze_deck
from app.catalog.manabase import ManabaseDiff, apply_diff_to_deck, rewrite_manabase
from app.catalog import LandCatalogService
from app.db.models import CardIntelligence, StandardCardCatalog
from app.domain import Archetype, Card, Deck, DeckEntry, FormatName, ManaCost
from app.intelligence import candidates_for_anchor, get_intelligence
from app.meta import land_rates_for_colors
from app.scryfall import ScryfallClient


@dataclass
class BydResult:
    anchor_name: str
    deck: Deck
    rationale: list[str] = field(default_factory=list)
    picks: list[tuple[str, int, float]] = field(default_factory=list)  # name, qty, score
    missing_intel: bool = False


def _card_from_catalog(row: StandardCardCatalog) -> Card:
    return Card(
        oracle_id=row.oracle_id,
        scryfall_id=row.scryfall_id,
        name=row.name.split("//")[0].strip(),
        mana_cost=ManaCost.parse(row.mana_cost, row.cmc),
        type_line=row.type_line,
        oracle_text=row.oracle_text,
        colors=list(row.colors or []),
        color_identity=list(row.color_identity or []),
        produced_mana=None,
        legalities={"standard": "legal"},
        layout="normal",
        raw={
            "set": row.set_code,
            "collector_number": row.collector_number,
            "games": ["paper", "arena"],
        },
    )


def _is_interaction(intel: CardIntelligence) -> bool:
    roles = set(intel.roles or [])
    tags = set(intel.provides_tags or [])
    return bool(roles & {"removal", "interaction"}) or "removal" in tags or "counter" in tags


def _pick_qty(intel: CardIntelligence, score: float) -> int:
    roles = set(intel.roles or [])
    if "finisher" in roles or "threat" in roles:
        return 4 if score >= 3 else 3
    if "enabler" in roles or "ramp" in roles or "draw" in roles:
        return 4 if score >= 2 else 3
    if _is_interaction(intel):
        return 3 if score >= 2 else 2
    return 2 if score >= 1.5 else 1


async def build_deck_around(
    session: AsyncSession,
    scryfall: ScryfallClient,
    *,
    anchor_catalog: StandardCardCatalog,
    anchor_intel: CardIntelligence,
) -> BydResult:
    rationale: list[str] = []
    roles = set(anchor_intel.roles or [])
    if roles & {"threat", "finisher"}:
        path = "payoff"
        rationale.append(
            f"Anchor <b>{anchor_intel.name}</b> — payoff/threat; набираем enablers под needs_tags."
        )
    elif roles & {"enabler", "ramp", "draw"}:
        path = "enabler"
        rationale.append(
            f"Anchor <b>{anchor_intel.name}</b> — enabler; набираем payoffs под provides_tags."
        )
    else:
        path = "shell"
        rationale.append(f"Anchor <b>{anchor_intel.name}</b> — utility/shell build.")

    if anchor_intel.effective_mv_typical and anchor_intel.printed_mv:
        if abs(anchor_intel.effective_mv_typical - anchor_intel.printed_mv) >= 1.5:
            rationale.append(
                f"Effective MV ≈ {anchor_intel.effective_mv_typical:.1f} "
                f"(printed {anchor_intel.printed_mv:.0f}): {', '.join(anchor_intel.cost_modifiers or []) or 'cost reduction'}."
            )

    ranked = await candidates_for_anchor(session, anchor_catalog.oracle_id, limit=100)
    # Load catalog map
    from sqlalchemy import select

    from app.db.models import StandardCardCatalog as SCC

    cat_rows = await session.execute(
        select(SCC).where(SCC.legal_standard.is_(True))
    )
    by_oracle = {r.oracle_id: r for r in cat_rows.scalars().all()}

    colors = set(anchor_intel.mana_colors or anchor_catalog.color_identity or [])
    nonland_target = 36  # leave ~24 lands
    picks: Counter[str] = Counter()
    pick_scores: dict[str, float] = {}

    # Always include anchor as 4-of (unless legendary — still 4 for Standard usually ok)
    anchor_name = anchor_catalog.name.split("//")[0].strip()
    picks[anchor_name] = 4
    pick_scores[anchor_name] = 100.0

    interaction = 0
    threats = 4  # anchor
    for intel, score in ranked:
        cat = by_oracle.get(intel.oracle_id)
        if not cat or cat.is_land:
            continue
        # Color fit
        oc = set(intel.mana_colors or cat.color_identity or [])
        if colors and oc and not (colors & oc):
            # allow splash only for high score
            if score < 4:
                continue
        # Path filter
        iroles = set(intel.roles or [])
        if path == "payoff" and not (
            iroles & {"enabler", "ramp", "draw", "removal", "interaction"}
            or set(intel.provides_tags or []) & set(anchor_intel.needs_tags or [])
        ):
            if score < 3:
                continue
        if path == "enabler" and not (
            iroles & {"threat", "finisher"}
            or set(intel.needs_tags or []) & set(anchor_intel.provides_tags or [])
        ):
            if score < 3:
                continue

        # Anti-synergy soft skip
        if set(intel.anti_synergy or []) & set(anchor_intel.synergy_keywords or []):
            continue

        name = cat.name.split("//")[0].strip()
        if name in picks:
            continue
        qty = _pick_qty(intel, score)
        if sum(picks.values()) + qty > nonland_target:
            qty = nonland_target - sum(picks.values())
        if qty <= 0:
            break
        picks[name] += qty
        pick_scores[name] = score
        if _is_interaction(intel):
            interaction += qty
        if iroles & {"threat", "finisher"}:
            threats += qty

    # Fill curve with cheap interaction / cantrips from remaining high-score if under target
    if sum(picks.values()) < nonland_target:
        for intel, score in ranked:
            if sum(picks.values()) >= nonland_target:
                break
            cat = by_oracle.get(intel.oracle_id)
            if not cat or cat.is_land:
                continue
            name = cat.name.split("//")[0].strip()
            if name in picks:
                continue
            if cat.cmc > 3:
                continue
            oc = set(intel.mana_colors or cat.color_identity or [])
            if colors and oc and not (colors & oc):
                continue
            need = nonland_target - sum(picks.values())
            qty = min(2, need)
            picks[name] += qty
            pick_scores[name] = score

    rationale.append(
        f"Nonlands: {sum(picks.values())} · interaction≈{interaction} · threats≈{threats}."
    )
    if interaction < 6:
        rationale.append("Мало interaction — проверьте мету вручную / добавьте removal.")

    # Build deck entries from catalog
    main: list[DeckEntry] = []
    for name, qty in picks.items():
        # find catalog row
        row = None
        for r in by_oracle.values():
            if r.name.split("//")[0].strip() == name:
                row = r
                break
        if not row:
            continue
        main.append(DeckEntry(card=_card_from_catalog(row), quantity=qty, board="main"))

    deck = Deck(mainboard=main, format_name=FormatName.STANDARD)
    # Archetype from intel
    archs = anchor_intel.archetypes or []
    if "aggro" in archs:
        deck.archetype = Archetype.AGGRO
    elif "control" in archs:
        deck.archetype = Archetype.CONTROL
    elif "ramp" in archs:
        deck.archetype = Archetype.RAMP
    else:
        deck.archetype = Archetype.MIDRANGE

    report = analyze_deck(deck)
    lands_svc = LandCatalogService(session, scryfall)
    if await lands_svc.count() == 0:
        await lands_svc.sync_standard_lands()
    catalog = await lands_svc.all_legal()
    wl = {e.name.split("//")[0].strip() for e in catalog}
    meta_rates = await land_rates_for_colors(
        session, report.color_identity, land_whitelist=wl
    )
    plan = rewrite_manabase(deck, report, catalog, meta_rates=meta_rates)
    diff = ManabaseDiff(
        resulting_lands=list(plan.picks),
        target_lands=plan.target_lands,
        karsten_lands=plan.karsten_lands,
        notes=plan.notes,
        adds=list(plan.picks),
        candidate_whitelist=list(wl),
    )
    deck = apply_diff_to_deck(deck, diff)
    rationale.append(
        f"Manabase: {plan.target_lands} lands (Karsten ≈ {plan.karsten_lands:.1f})."
    )

    pick_list = [
        (n, q, pick_scores.get(n, 0.0))
        for n, q in sorted(picks.items(), key=lambda t: (-pick_scores.get(t[0], 0), t[0]))
    ]
    return BydResult(
        anchor_name=anchor_name,
        deck=deck,
        rationale=rationale,
        picks=pick_list,
    )
