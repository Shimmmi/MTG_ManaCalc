from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.analysis import analyze_deck
from app.analysis.composition import (
    REFILL_TAGS,
    analyze_composition,
    critical_buckets,
    format_composition_message,
)
from app.catalog import LandCatalogService
from app.catalog.manabase import ManabaseDiff, apply_diff_to_deck, rewrite_manabase
from app.db.models import CardIntelligence, StandardCardCatalog
from app.domain import Archetype, Card, Deck, DeckEntry, FormatName, ManaCost
from app.intelligence import candidates_for_anchor, intel_arch_names, intel_role_names
from app.intelligence.ontology import tag_names, tag_weights
from app.meta import land_rates_for_colors, spell_rates_for_colors
from app.scryfall import ScryfallClient


@dataclass
class BydResult:
    anchor_name: str
    deck: Deck
    rationale: list[str] = field(default_factory=list)
    picks: list[tuple[str, int, float]] = field(default_factory=list)  # name, qty, score
    missing_intel: bool = False
    composition_notes: list[str] = field(default_factory=list)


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
    roles = intel_role_names(intel)
    tags = tag_names(intel.provides_tags)
    return bool(
        roles & {"removal", "interaction", "discard", "counter"}
        or tags
        & {
            "spot_removal",
            "exile_removal",
            "sweeper",
            "bounce",
            "counterspell",
            "discard",
            "removal",
        }
    )


def _pick_qty(intel: CardIntelligence, score: float) -> int:
    roles = intel_role_names(intel)
    role_w = tag_weights(intel.roles)
    threat_w = max(role_w.get("threat", 0), role_w.get("finisher", 0))
    if "finisher" in roles or "threat" in roles:
        return 4 if score >= 3 or threat_w >= 0.85 else 3
    if roles & {"enabler", "ramp", "draw"}:
        return 4 if score >= 2 else 3
    if _is_interaction(intel):
        return 3 if score >= 2 else 2
    return 2 if score >= 1.5 else 1


def _intel_matches_refill(intel: CardIntelligence, bucket: str) -> bool:
    want = REFILL_TAGS.get(bucket, set())
    if not want:
        return False
    have = intel_role_names(intel) | tag_names(intel.provides_tags)
    return bool(have & want)


async def build_deck_around(
    session: AsyncSession,
    scryfall: ScryfallClient,
    *,
    anchor_catalog: StandardCardCatalog,
    anchor_intel: CardIntelligence,
) -> BydResult:
    rationale: list[str] = []
    roles = intel_role_names(anchor_intel)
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
                f"(printed {anchor_intel.printed_mv:.0f}): "
                f"{', '.join(anchor_intel.cost_modifiers or []) or 'cost reduction'}."
            )
    if int(anchor_intel.schema_version or 1) < 2:
        rationale.append(
            "<i>Card intel schema v1 (без весов) — рекомендуется re-analyze_set.</i>"
        )

    ranked = await candidates_for_anchor(session, anchor_catalog.oracle_id, limit=100)

    cat_rows = await session.execute(
        select(StandardCardCatalog).where(StandardCardCatalog.legal_standard.is_(True))
    )
    by_oracle = {r.oracle_id: r for r in cat_rows.scalars().all()}
    intel_by_oracle: dict[str, CardIntelligence] = {anchor_intel.oracle_id: anchor_intel}
    for intel, _score in ranked:
        intel_by_oracle[intel.oracle_id] = intel

    colors = set(anchor_intel.mana_colors or anchor_catalog.color_identity or [])
    nonland_target = 36
    picks: Counter[str] = Counter()
    pick_scores: dict[str, float] = {}
    pick_oracle: dict[str, str] = {}

    anchor_name = anchor_catalog.name.split("//")[0].strip()
    picks[anchor_name] = 4
    pick_scores[anchor_name] = 100.0
    pick_oracle[anchor_name] = anchor_catalog.oracle_id

    interaction = 0
    threats = 4
    for intel, score in ranked:
        cat = by_oracle.get(intel.oracle_id)
        if not cat or cat.is_land:
            continue
        oc = set(intel.mana_colors or cat.color_identity or [])
        if colors and oc and not (colors & oc):
            if score < 4:
                continue
        iroles = intel_role_names(intel)
        if path == "payoff" and not (
            iroles & {"enabler", "ramp", "draw", "removal", "interaction", "discard", "counter"}
            or tag_names(intel.provides_tags) & tag_names(anchor_intel.needs_tags)
        ):
            if score < 3:
                continue
        if path == "enabler" and not (
            iroles & {"threat", "finisher"}
            or tag_names(intel.needs_tags) & tag_names(anchor_intel.provides_tags)
        ):
            if score < 3:
                continue

        if tag_names(intel.anti_synergy) & tag_names(anchor_intel.synergy_keywords):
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
        pick_oracle[name] = intel.oracle_id
        if _is_interaction(intel):
            interaction += qty
        if iroles & {"threat", "finisher"}:
            threats += qty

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
            pick_oracle[name] = intel.oracle_id

    rationale.append(
        f"Nonlands: {sum(picks.values())} · interaction≈{interaction} · threats≈{threats}."
    )

    def _build_main() -> list[DeckEntry]:
        main: list[DeckEntry] = []
        for name, qty in picks.items():
            row = None
            oid = pick_oracle.get(name)
            if oid and oid in by_oracle:
                row = by_oracle[oid]
            else:
                for r in by_oracle.values():
                    if r.name.split("//")[0].strip() == name:
                        row = r
                        break
            if not row:
                continue
            main.append(DeckEntry(card=_card_from_catalog(row), quantity=qty, board="main"))
        return main

    deck = Deck(mainboard=_build_main(), format_name=FormatName.STANDARD)
    archs = intel_arch_names(anchor_intel)
    if "aggro" in archs:
        deck.archetype = Archetype.AGGRO
    elif "control" in archs:
        deck.archetype = Archetype.CONTROL
    elif "ramp" in archs:
        deck.archetype = Archetype.RAMP
    else:
        deck.archetype = Archetype.MIDRANGE

    # Composition check + one soft refill pass
    spell_wl = {
        r.name.split("//")[0].strip()
        for r in by_oracle.values()
        if not r.is_land
    }
    spell_rates = await spell_rates_for_colors(
        session, sorted(colors) or list(anchor_catalog.color_identity or []), spell_whitelist=spell_wl
    )
    deck_names = set(picks)
    intel_map = {
        pick_oracle[n]: intel_by_oracle[pick_oracle[n]]
        for n in picks
        if pick_oracle.get(n) in intel_by_oracle
    }
    report = analyze_composition(
        deck,
        intel_map,
        archetype=deck.archetype,
        spell_rates=spell_rates,
        deck_names=deck_names,
    )

    crit = critical_buckets(report)
    if crit and sum(picks.values()) <= nonland_target:
        bucket = crit[0]
        for intel, score in ranked:
            if sum(picks.values()) >= nonland_target:
                break
            if not _intel_matches_refill(intel, bucket):
                continue
            cat = by_oracle.get(intel.oracle_id)
            if not cat or cat.is_land:
                continue
            name = cat.name.split("//")[0].strip()
            if name in picks:
                continue
            oc = set(intel.mana_colors or cat.color_identity or [])
            if colors and oc and not (colors & oc) and score < 4:
                continue
            qty = min(2, nonland_target - sum(picks.values()))
            if qty <= 0:
                break
            # Trim lowest-score non-anchor to make room if needed
            if sum(picks.values()) + qty > nonland_target:
                removable = sorted(
                    ((n, pick_scores.get(n, 0)) for n in picks if n != anchor_name),
                    key=lambda t: t[1],
                )
                for rn, _rs in removable:
                    if sum(picks.values()) + qty <= nonland_target:
                        break
                    if picks[rn] <= 1:
                        del picks[rn]
                    else:
                        picks[rn] -= 1
            picks[name] += qty
            pick_scores[name] = score
            pick_oracle[name] = intel.oracle_id
            rationale.append(
                f"Composition refill: +{qty} {name} (gap: {bucket})."
            )
            break

        deck = Deck(mainboard=_build_main(), format_name=FormatName.STANDARD)
        deck.archetype = (
            Archetype.AGGRO
            if "aggro" in archs
            else Archetype.CONTROL
            if "control" in archs
            else Archetype.RAMP
            if "ramp" in archs
            else Archetype.MIDRANGE
        )
        intel_map = {
            pick_oracle[n]: intel_by_oracle[pick_oracle[n]]
            for n in picks
            if pick_oracle.get(n) in intel_by_oracle
        }
        report = analyze_composition(
            deck,
            intel_map,
            archetype=deck.archetype,
            spell_rates=spell_rates,
            deck_names=set(picks),
        )

    composition_notes = report.notes + report.meta_notes
    for n in composition_notes[:6]:
        rationale.append(n)

    report_mana = analyze_deck(deck)
    lands_svc = LandCatalogService(session, scryfall)
    if await lands_svc.count() == 0:
        await lands_svc.sync_standard_lands()
    catalog = await lands_svc.all_legal()
    wl = {e.name.split("//")[0].strip() for e in catalog}
    meta_rates = await land_rates_for_colors(
        session, report_mana.color_identity, land_whitelist=wl
    )
    plan = rewrite_manabase(deck, report_mana, catalog, meta_rates=meta_rates)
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
    rationale.append(format_composition_message(report))

    pick_list = [
        (n, q, pick_scores.get(n, 0.0))
        for n, q in sorted(picks.items(), key=lambda t: (-pick_scores.get(t[0], 0), t[0]))
    ]
    return BydResult(
        anchor_name=anchor_name,
        deck=deck,
        rationale=rationale,
        picks=pick_list,
        composition_notes=composition_notes,
    )
