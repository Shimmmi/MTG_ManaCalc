from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from typing import Any

from app.analysis import AnalysisReport
from app.db.models import LandCatalogEntry
from app.domain import Archetype, Card, Deck, DeckEntry, ManaCost
from app.meta.priors import load_staple_priors, prior_weight

BASIC_NAMES = {
    "W": "Plains",
    "U": "Island",
    "B": "Swamp",
    "R": "Mountain",
    "G": "Forest",
}

_HARD_UTILITY_TAGS = frozenset({"manland", "removal", "tutor", "bounce", "sac"})


@dataclass
class ManabasePlan:
    target_lands: int
    karsten_lands: float
    picks: list[tuple[str, int]] = field(default_factory=list)  # (name, qty)
    notes: list[str] = field(default_factory=list)
    existing_lands: int = 0
    nonland_count: int = 0
    mode: str = "fill"  # fill | rewrite | surgical


@dataclass
class ManabaseDiff:
    keeps: list[tuple[str, int]] = field(default_factory=list)
    cuts: list[tuple[str, int]] = field(default_factory=list)
    adds: list[tuple[str, int]] = field(default_factory=list)
    target_lands: int = 0
    karsten_lands: float = 0.0
    notes: list[str] = field(default_factory=list)
    resulting_lands: list[tuple[str, int]] = field(default_factory=list)
    candidate_whitelist: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "keeps": self.keeps,
            "cuts": self.cuts,
            "adds": self.adds,
            "target_lands": self.target_lands,
            "karsten_lands": self.karsten_lands,
            "notes": self.notes,
            "resulting_lands": self.resulting_lands,
            "candidate_whitelist": self.candidate_whitelist,
        }

    @property
    def swap_budget_used(self) -> int:
        return sum(q for _, q in self.cuts) + sum(q for _, q in self.adds)


def _short_name(name: str) -> str:
    return name.split("//")[0].strip()


def _produces_set(entry: LandCatalogEntry) -> set[str]:
    return {c for c in (entry.produces or []) if c in "WUBRG"}


def _meta_bonus(name: str, meta_rates: dict[str, float] | None) -> float:
    if not meta_rates:
        return 0.0
    rate = meta_rates.get(name) or meta_rates.get(_short_name(name)) or 0.0
    # 0..1 inclusion → 0..12 score points
    return rate * 12.0


def _prior_bonus(
    name: str,
    colors: set[str],
    archetype: Archetype,
) -> float:
    return prior_weight(
        _short_name(name),
        colors=colors,
        archetype=archetype.value,
        priors=load_staple_priors(),
    )


def _is_dual_candidate(entry: LandCatalogEntry, colors: set[str]) -> bool:
    if entry.is_basic:
        return False
    tags = set(entry.tags or [])
    if tags & _HARD_UTILITY_TAGS:
        return False
    produces = _produces_set(entry)
    if len(produces) not in (2, 3):
        return False
    return produces <= colors


def _is_rainbow_fix(
    entry: LandCatalogEntry,
    colors: set[str],
    *,
    meta_rates: dict[str, float] | None,
    archetype: Archetype,
) -> bool:
    """4–5c fixing (Passage-like): allowed for 3+c or strong meta/prior."""
    if entry.is_basic:
        return False
    tags = set(entry.tags or [])
    if tags & _HARD_UTILITY_TAGS:
        return False
    produces = _produces_set(entry)
    if len(produces) < 4:
        return False
    name = _short_name(entry.name)
    rate = (meta_rates or {}).get(name, 0.0)
    prior = _prior_bonus(name, colors, archetype)
    if len(colors) >= 3:
        return True
    if rate >= 0.12 or prior >= 6:
        return True
    return False


def _dual_score(
    entry: LandCatalogEntry,
    colors: set[str],
    *,
    meta_rates: dict[str, float] | None = None,
    archetype: Archetype = Archetype.UNKNOWN,
) -> tuple[float, str]:
    produces = _produces_set(entry)
    name = _short_name(entry.name)
    if _is_dual_candidate(entry, colors):
        tags = set(entry.tags or [])
        exact = 10 if produces <= colors and len(produces) == 2 else 6
        dual = 5 if "dual" in tags or len(produces) >= 2 else 0
        untapped = 3 if not entry.enters_tapped else -2
        premium = 0
        if "pain_or_shock" in tags:
            premium += 4
        if "check" in tags:
            premium += 3
        if "gainland" in tags:
            premium -= 1
        util_penalty = -2 if entry.is_utility else 0
        score = (
            exact
            + dual
            + untapped
            + premium
            + util_penalty
            + len(produces & colors)
            + _meta_bonus(name, meta_rates)
            + _prior_bonus(name, colors, archetype)
        )
        return (score, entry.name)

    if _is_rainbow_fix(entry, colors, meta_rates=meta_rates, archetype=archetype):
        untapped = 3 if not entry.enters_tapped else -1
        score = (
            8
            + untapped
            + _meta_bonus(name, meta_rates)
            + _prior_bonus(name, colors, archetype)
            + min(len(colors), 3)
        )
        return (score, entry.name)

    return (-100.0, entry.name)


def _utility_score(
    entry: LandCatalogEntry,
    colors: set[str],
    *,
    meta_rates: dict[str, float] | None = None,
    archetype: Archetype = Archetype.UNKNOWN,
) -> tuple[float, str]:
    produces = _produces_set(entry)
    name = _short_name(entry.name)
    if not entry.is_utility and "utility" not in (entry.tags or []):
        # Curated utility priors may still apply
        prior = _prior_bonus(name, colors, archetype)
        if prior <= 0 or not load_staple_priors().get(name, {}).get("utility"):
            return (-100.0, entry.name)

    if archetype == Archetype.AGGRO:
        return (-50.0, entry.name)

    # Rainbow utility hideouts: allow only with meta/prior, never auto-top
    if len(produces) >= 4 and not (produces & colors):
        rate = (meta_rates or {}).get(name, 0.0)
        prior = _prior_bonus(name, colors, archetype)
        if rate < 0.1 and prior < 5:
            return (-40.0, entry.name)

    if produces and not (produces & colors) and len(produces) <= 3:
        return (-30.0, entry.name)

    untapped = 2 if not entry.enters_tapped else 0
    score = (
        untapped
        + len(produces & colors)
        + _meta_bonus(name, meta_rates)
        + _prior_bonus(name, colors, archetype)
    )
    return (score, entry.name)


def _pick_basics_for_color(catalog: list[LandCatalogEntry], color: str) -> str:
    name = BASIC_NAMES.get(color, "Wastes")
    for entry in catalog:
        if entry.is_basic and color in _produces_set(entry):
            if _short_name(entry.name) in BASIC_NAMES.values():
                return _short_name(entry.name)
            name = _short_name(entry.name)
    return BASIC_NAMES.get(color, name)


def _target_land_count(report: AnalysisReport) -> tuple[int, list[str]]:
    nonland = report.nonland_count
    karsten = float(report.karsten_lands)
    L = int(round(karsten))
    L = max(20, min(28, L))
    notes: list[str] = []
    if nonland < 60:
        fit = 60 - nonland
        if fit != L:
            notes.append(
                f"Karsten ≈ {karsten:.1f}; для main 60 берём {fit} земель "
                f"(спеллов {nonland})."
            )
        L = fit
    else:
        notes.append(
            f"Спеллов {nonland} ≥ 60 — земли в 60-карточный main не влезают; "
            f"план по Karsten ≈ {karsten:.1f}."
        )
    return L, notes


def _allocate_picks(
    need: int,
    colors: list[str],
    color_set: set[str],
    report: AnalysisReport,
    catalog: list[LandCatalogEntry],
    meta_rates: dict[str, float] | None,
) -> tuple[Counter[str], list[str]]:
    notes: list[str] = []
    picks: Counter[str] = Counter()
    remaining = need
    if need <= 0:
        return picks, notes
    if not color_set:
        picks["Mountain"] += need
        notes.append("Color identity пустой — Mountain fallback.")
        return picks, notes

    # Duals + rainbow fixing
    dual_budget = 0
    if len(color_set) >= 2:
        if need >= 16:
            dual_budget = min(12, need - len(color_set), remaining)
        else:
            dual_budget = min(8, need // 2, remaining)
        scored = sorted(
            catalog,
            key=lambda e: _dual_score(
                e, color_set, meta_rates=meta_rates, archetype=report.archetype
            ),
            reverse=True,
        )
        chosen: list[LandCatalogEntry] = []
        for entry in scored:
            score, _ = _dual_score(
                entry, color_set, meta_rates=meta_rates, archetype=report.archetype
            )
            if score < 5:
                break
            if not (
                _is_dual_candidate(entry, color_set)
                or _is_rainbow_fix(
                    entry, color_set, meta_rates=meta_rates, archetype=report.archetype
                )
            ):
                continue
            chosen.append(entry)
            if len(chosen) >= max(dual_budget, 4):
                break

        dual_slots = dual_budget
        for entry in chosen:
            if dual_slots <= 0:
                break
            qty = min(4, dual_slots)
            # Rainbow fixing: at most 2–3 copies typically
            if _is_rainbow_fix(
                entry, color_set, meta_rates=meta_rates, archetype=report.archetype
            ):
                qty = min(qty, 3)
            name = _short_name(entry.name)
            picks[name] += qty
            dual_slots -= qty
            remaining -= qty
            rate = (meta_rates or {}).get(name)
            if rate and rate >= 0.15:
                notes.append(f"Meta staple: {name} (inclusion ≈ {rate:.0%}).")

    # Utility 0–2 for non-aggro
    util_budget = 0
    if report.archetype in (Archetype.CONTROL, Archetype.MIDRANGE, Archetype.RAMP):
        util_budget = min(2, remaining)
    if util_budget > 0:
        utils = sorted(
            catalog,
            key=lambda e: _utility_score(
                e, color_set, meta_rates=meta_rates, archetype=report.archetype
            ),
            reverse=True,
        )
        for entry in utils:
            if util_budget <= 0 or remaining <= 0:
                break
            score, _ = _utility_score(
                entry, color_set, meta_rates=meta_rates, archetype=report.archetype
            )
            if score < 0:
                break
            name = _short_name(entry.name)
            picks[name] += 1
            util_budget -= 1
            remaining -= 1
            rate = (meta_rates or {}).get(name)
            if rate and rate >= 0.1:
                notes.append(f"Meta utility: {name} (inclusion ≈ {rate:.0%}).")

    pips = report.pips_total or {c: 1 for c in colors}
    pip_total = sum(pips.get(c, 0) for c in colors) or len(colors)
    basic_names = {c: _pick_basics_for_color(catalog, c) for c in colors}

    if remaining > 0 and colors:
        exact = []
        for c in colors:
            share = (pips.get(c, 0) / pip_total) * remaining
            floor_q = int(share)
            exact.append((c, floor_q, share - floor_q))
        used = sum(q for _, q, _ in exact)
        leftover = remaining - used
        exact.sort(key=lambda t: t[2], reverse=True)
        qty_by_color = {c: q for c, q, _ in exact}
        for i in range(leftover):
            qty_by_color[exact[i % len(exact)][0]] += 1
        if remaining >= len(colors):
            for c in colors:
                if qty_by_color.get(c, 0) == 0:
                    donor = max(colors, key=lambda x: qty_by_color.get(x, 0))
                    if qty_by_color[donor] > 1:
                        qty_by_color[donor] -= 1
                        qty_by_color[c] = 1
        for c, qty in qty_by_color.items():
            if qty > 0:
                picks[basic_names[c]] += qty
                remaining -= qty

    if remaining > 0:
        primary = max(colors, key=lambda c: pips.get(c, 0))
        picks[basic_names[primary]] += remaining

    return picks, notes


def build_manabase(
    deck: Deck,
    report: AnalysisReport,
    catalog: list[LandCatalogEntry],
    *,
    meta_rates: dict[str, float] | None = None,
) -> ManabasePlan:
    """Fill missing land slots (does not replace existing lands)."""
    colors = [c for c in report.color_identity if c in "WUBRG"]
    color_set = set(colors)
    nonland = report.nonland_count
    existing = report.land_count
    L, notes = _target_land_count(report)

    plan = ManabasePlan(
        target_lands=L,
        karsten_lands=float(report.karsten_lands),
        existing_lands=existing,
        nonland_count=nonland,
        notes=notes,
        mode="fill",
    )

    need = L if existing == 0 else max(0, L - existing)
    if existing > 0:
        plan.notes.append(
            f"В колоде уже {existing} земель — не заменяем; добавляем ещё {need}."
        )
        if need == 0:
            plan.notes.append("Число земель уже около целевого.")
            return plan

    picks, extra = _allocate_picks(need, colors, color_set, report, catalog, meta_rates)
    plan.notes.extend(extra)
    plan.picks = [(name, qty) for name, qty in picks.items() if qty > 0]
    plan.picks.sort(key=lambda t: (-t[1], t[0]))
    plan.notes.append(
        "Рекомендация по каталогу Standard + meta priors. "
        "Ставки — paper tournament sample, не Arena ladder. Проверьте ротацию."
    )
    return plan


def rewrite_manabase(
    deck: Deck,
    report: AnalysisReport,
    catalog: list[LandCatalogEntry],
    *,
    meta_rates: dict[str, float] | None = None,
) -> ManabasePlan:
    """Replace entire land package for target land count."""
    colors = [c for c in report.color_identity if c in "WUBRG"]
    color_set = set(colors)
    nonland = report.nonland_count
    L, notes = _target_land_count(report)
    notes.append("Режим rewrite: земли колоды заменяются целиком.")

    plan = ManabasePlan(
        target_lands=L,
        karsten_lands=float(report.karsten_lands),
        existing_lands=0,
        nonland_count=nonland,
        notes=notes,
        mode="rewrite",
    )
    picks, extra = _allocate_picks(L, colors, color_set, report, catalog, meta_rates)
    plan.notes.extend(extra)
    plan.picks = [(name, qty) for name, qty in picks.items() if qty > 0]
    plan.picks.sort(key=lambda t: (-t[1], t[0]))
    plan.notes.append(
        "Meta sample (magic.gg Standard) + curated priors. Arena ranked + paper tops."
    )
    return plan


def _catalog_by_name(catalog: list[LandCatalogEntry]) -> dict[str, LandCatalogEntry]:
    out: dict[str, LandCatalogEntry] = {}
    for e in catalog:
        out[_short_name(e.name)] = e
        out[e.name] = e
    return out


def surgical_adjust(
    deck: Deck,
    report: AnalysisReport,
    catalog: list[LandCatalogEntry],
    *,
    meta_rates: dict[str, float] | None = None,
    max_swaps: int = 8,
) -> ManabaseDiff:
    """
    Propose surgical cuts/adds vs current land package.
    Soft Karsten target (±2 OK). Does not touch nonlands.
    """
    colors = [c for c in report.color_identity if c in "WUBRG"]
    color_set = set(colors)
    L, notes = _target_land_count(report)
    current = Counter(
        {_short_name(e.card.name): e.quantity for e in deck.land_entries()}
    )
    if not current:
        # No lands — fall back to full allocate as adds
        picks, extra = _allocate_picks(L, colors, color_set, report, catalog, meta_rates)
        notes.extend(extra)
        notes.append("Земель не было — предложен полный пакет (как adds).")
        resulting = [(n, q) for n, q in picks.items() if q > 0]
        resulting.sort(key=lambda t: (-t[1], t[0]))
        return ManabaseDiff(
            adds=resulting,
            target_lands=L,
            karsten_lands=float(report.karsten_lands),
            notes=notes,
            resulting_lands=resulting,
            candidate_whitelist=_candidate_whitelist(catalog, color_set, meta_rates),
        )

    ideal_plan = rewrite_manabase(deck, report, catalog, meta_rates=meta_rates)
    ideal = Counter({n: q for n, q in ideal_plan.picks})

    # Diff ideal vs current with swap budget
    cuts: Counter[str] = Counter()
    adds: Counter[str] = Counter()
    keeps: Counter[str] = Counter()

    all_names = set(current) | set(ideal)
    for name in all_names:
        cur_q = current.get(name, 0)
        ide_q = ideal.get(name, 0)
        if cur_q and ide_q:
            keep = min(cur_q, ide_q)
            keeps[name] = keep
            if cur_q > ide_q:
                cuts[name] = cur_q - ide_q
            elif ide_q > cur_q:
                adds[name] = ide_q - cur_q
        elif cur_q and not ide_q:
            cuts[name] = cur_q
        elif ide_q and not cur_q:
            adds[name] = ide_q

    # Cap swaps: prefer cutting worst (low meta / tapped / off-color) first
    cat_map = _catalog_by_name(catalog)
    cut_items = sorted(
        cuts.items(),
        key=lambda t: (
            _meta_bonus(t[0], meta_rates),
            -(1 if cat_map.get(t[0]) and cat_map[t[0]].enters_tapped else 0),
            t[0],
        ),
    )
    add_items = sorted(
        adds.items(),
        key=lambda t: (
            -_dual_score(
                cat_map[t[0]],
                color_set,
                meta_rates=meta_rates,
                archetype=report.archetype,
            )[0]
            if t[0] in cat_map
            else -_meta_bonus(t[0], meta_rates),
            t[0],
        ),
    )

    budget = max_swaps
    final_cuts: Counter[str] = Counter()
    final_adds: Counter[str] = Counter()
    for name, qty in cut_items:
        if budget <= 0:
            break
        take = min(qty, budget)
        final_cuts[name] = take
        budget -= take
    # Match add count to cuts when land count already near target
    land_delta = L - report.land_count
    add_budget = min(sum(final_cuts.values()) + max(0, land_delta), max_swaps)
    add_budget = max(add_budget, 0)
    for name, qty in add_items:
        if add_budget <= 0:
            break
        take = min(qty, add_budget)
        final_adds[name] = take
        add_budget -= take

    # Rebuild resulting package
    resulting = Counter(current)
    for n, q in final_cuts.items():
        resulting[n] -= q
        if resulting[n] <= 0:
            del resulting[n]
    for n, q in final_adds.items():
        resulting[n] += q

    # Soft land-count nudge if still far from L and budget remains
    total = sum(resulting.values())
    if total < L and sum(final_cuts.values()) + sum(final_adds.values()) < max_swaps:
        need = min(L - total, max_swaps - sum(final_cuts.values()) - sum(final_adds.values()))
        extra_picks, _ = _allocate_picks(
            need, colors, color_set, report, catalog, meta_rates
        )
        for n, q in extra_picks.items():
            final_adds[n] += q
            resulting[n] += q

    if abs(sum(resulting.values()) - L) <= 2:
        notes.append(
            f"Целевое число земель ≈ {L} (Karsten {report.karsten_lands:.1f}); "
            f"после правок {sum(resulting.values())}."
        )
    else:
        notes.append(
            f"После хирургических свапов земель {sum(resulting.values())} "
            f"(цель {L}). Для полной пересборки — режим rewrite."
        )

    if report.archetype == Archetype.AGGRO and any(
        load_staple_priors().get(n, {}).get("utility") for n in final_adds
    ):
        # Strip utility adds for aggro
        for n in list(final_adds):
            if load_staple_priors().get(n, {}).get("utility"):
                resulting[n] -= final_adds[n]
                if resulting[n] <= 0:
                    del resulting[n]
                del final_adds[n]
                notes.append(f"Aggro: не добавляем utility {n}.")

    notes.append(
        "Хирургическая корректировка (не полная замена). "
        "Meta — magic.gg Standard sample (ranked + paper tops)."
    )

    keep_list = [(n, q) for n, q in keeps.items() if q > 0]
    # Recompute keeps after final cuts
    keep_list = []
    for n, q in current.items():
        left = resulting.get(n, 0)
        if left > 0:
            keep_list.append((n, min(q, left)))
    keep_list.sort(key=lambda t: (-t[1], t[0]))
    cut_list = [(n, q) for n, q in final_cuts.items() if q > 0]
    cut_list.sort(key=lambda t: (-t[1], t[0]))
    add_list = [(n, q) for n, q in final_adds.items() if q > 0]
    add_list.sort(key=lambda t: (-t[1], t[0]))
    result_list = [(n, q) for n, q in resulting.items() if q > 0]
    result_list.sort(key=lambda t: (-t[1], t[0]))

    return ManabaseDiff(
        keeps=keep_list,
        cuts=cut_list,
        adds=add_list,
        target_lands=L,
        karsten_lands=float(report.karsten_lands),
        notes=notes,
        resulting_lands=result_list,
        candidate_whitelist=_candidate_whitelist(catalog, color_set, meta_rates),
    )


def _candidate_whitelist(
    catalog: list[LandCatalogEntry],
    colors: set[str],
    meta_rates: dict[str, float] | None,
) -> list[str]:
    names: set[str] = set(BASIC_NAMES.values())
    for e in catalog:
        prod = _produces_set(e)
        name = _short_name(e.name)
        if e.is_basic:
            names.add(name)
            continue
        if prod & colors or _is_rainbow_fix(
            e, colors, meta_rates=meta_rates, archetype=Archetype.MIDRANGE
        ):
            names.add(name)
        if (meta_rates or {}).get(name, 0) >= 0.05:
            names.add(name)
    for n in load_staple_priors():
        names.add(n)
    return sorted(names)


def apply_ai_swaps(
    deck: Deck,
    swaps: list[dict],
    *,
    card_by_name: dict[str, Card] | None = None,
) -> Deck:
    """
    Apply validated AI land/card swaps to mainboard.

    Each swap: {cut: str|None, add: str|None, qty: int}.
    Missing cut in deck is skipped; add uses deck copy, card_by_name, or a land stub.
    """
    extras = {_short_name(k).lower(): v for k, v in (card_by_name or {}).items()}

    # Preserve first-seen Card object per short name (case-insensitive key)
    cards: dict[str, Card] = {}
    qtys: dict[str, int] = {}
    order: list[str] = []
    for entry in deck.mainboard:
        key = _short_name(entry.card.name).lower()
        if key not in cards:
            cards[key] = entry.card
            order.append(key)
            qtys[key] = 0
        qtys[key] += int(entry.quantity)

    for raw in swaps:
        cut = str(raw.get("cut") or "").strip()
        add = str(raw.get("add") or "").strip()
        qty = max(1, min(int(raw.get("qty") or 1), 4))
        if cut:
            ck = _short_name(cut).lower()
            if ck in qtys and qtys[ck] > 0:
                qtys[ck] = max(0, qtys[ck] - qty)
        if add:
            ak = _short_name(add).lower()
            if ak not in cards:
                card = extras.get(ak)
                if card is None:
                    colors: list[str] = []
                    for c, basic in BASIC_NAMES.items():
                        if basic.lower() == ak:
                            colors = [c]
                            break
                    card = Card(
                        oracle_id="",
                        scryfall_id="",
                        name=add.split("//")[0].strip(),
                        mana_cost=ManaCost.parse("", 0),
                        type_line="Basic Land" if colors else "Land",
                        oracle_text="",
                        colors=[],
                        color_identity=list(colors),
                        produced_mana=list(colors) or None,
                        legalities={"standard": "legal"},
                        layout="normal",
                    )
                cards[ak] = card
                order.append(ak)
                qtys[ak] = 0
            qtys[ak] = qtys.get(ak, 0) + qty

    main: list[DeckEntry] = []
    for key in order:
        q = qtys.get(key, 0)
        if q <= 0:
            continue
        main.append(DeckEntry(card=cards[key], quantity=q, board="main"))

    return Deck(
        mainboard=main,
        sideboard=list(deck.sideboard),
        format_name=deck.format_name,
        archetype=deck.archetype,
        unresolved=list(deck.unresolved),
    )


def apply_diff_to_deck(deck: Deck, diff: ManabaseDiff) -> Deck:
    """Return new Deck with land package replaced by resulting_lands."""
    nonlands = list(deck.nonland_entries())
    lands: list[DeckEntry] = []
    by_name = {_short_name(e.card.name): e.card for e in deck.land_entries()}
    for name, qty in diff.resulting_lands:
        card = by_name.get(name)
        if card is None:
            # Synthetic stub — resolve later for export; enough for analysis
            colors = []
            for c, basic in BASIC_NAMES.items():
                if basic == name:
                    colors = [c]
                    break
            card = Card(
                oracle_id="",
                scryfall_id="",
                name=name,
                mana_cost=ManaCost.parse("", 0),
                type_line="Basic Land" if name in BASIC_NAMES.values() else "Land",
                oracle_text="",
                colors=[],
                color_identity=colors,
                produced_mana=colors or None,
                legalities={"standard": "legal"},
                layout="normal",
            )
        lands.append(DeckEntry(card=card, quantity=qty, board="main"))
    return Deck(
        mainboard=nonlands + lands,
        sideboard=list(deck.sideboard),
        format_name=deck.format_name,
        archetype=deck.archetype,
        unresolved=list(deck.unresolved),
    )


def format_diff_message(diff: ManabaseDiff) -> str:
    lines = [
        "<b>Mana base adjust</b> (surgical)",
        f"Target lands: <b>{diff.target_lands}</b> (Karsten ≈ {diff.karsten_lands:.1f})",
        "",
        "<b>Cuts</b>",
    ]
    if diff.cuts:
        lines.extend(f"• −{q} {n}" for n, q in diff.cuts)
    else:
        lines.append("• —")
    lines.append("")
    lines.append("<b>Adds</b>")
    if diff.adds:
        lines.extend(f"• +{q} {n}" for n, q in diff.adds)
    else:
        lines.append("• —")
    lines.append("")
    lines.append("<b>Resulting lands</b>")
    lines.extend(f"• {q} {n}" for n, q in diff.resulting_lands)
    if diff.notes:
        lines.append("")
        lines.extend(f"• {n}" for n in diff.notes[:8])
    return "\n".join(lines)


def format_decklist_from_diff(deck: Deck, diff: ManabaseDiff) -> str:
    lines: list[str] = []
    for entry in deck.nonland_entries():
        lines.append(f"{entry.quantity} {entry.card.name}")
    for name, qty in diff.resulting_lands:
        lines.append(f"{qty} {name}")
    if deck.sideboard:
        lines.append("Sideboard")
        for entry in deck.sideboard:
            lines.append(f"{entry.quantity} {entry.card.name}")
    return "\n".join(lines)


def format_decklist_text(deck: Deck, plan: ManabasePlan) -> str:
    """Plain-text list for fill/rewrite plans."""
    lines: list[str] = []
    for entry in deck.nonland_entries():
        lines.append(f"{entry.quantity} {entry.card.name}")

    if plan.mode != "rewrite" and plan.existing_lands > 0:
        for entry in deck.land_entries():
            lines.append(f"{entry.quantity} {entry.card.name}")

    for name, qty in plan.picks:
        lines.append(f"{qty} {name}")

    if deck.sideboard:
        lines.append("Sideboard")
        for entry in deck.sideboard:
            lines.append(f"{entry.quantity} {entry.card.name}")
    return "\n".join(lines)


def format_manabase_messages(deck: Deck, plan: ManabasePlan) -> list[str]:
    colors = "".join(report_colors(deck, plan))
    breakdown = ", ".join(f"{q} {n}" for n, q in plan.picks) or "—"
    header = [
        f"<b>Mana base plan</b> ({plan.mode})",
        f"Colors: <b>{colors or '—'}</b>",
        f"Target lands: <b>{plan.target_lands}</b> (Karsten ≈ {plan.karsten_lands:.1f})",
        f"Nonlands: {plan.nonland_count} · Existing lands: {plan.existing_lands}",
        f"Picks: {breakdown}",
    ]
    if plan.notes:
        header.append("")
        header.extend(f"• {n}" for n in plan.notes)

    deck_text = format_decklist_text(deck, plan)
    if plan.mode == "rewrite":
        main_total = plan.nonland_count + sum(q for _, q in plan.picks)
    else:
        main_total = plan.nonland_count + plan.existing_lands + sum(q for _, q in plan.picks)
    list_msg = (
        f"<b>Итоговый деклист</b> (main ≈ {main_total})\n"
        f"<pre>{_escape_pre(deck_text)}</pre>"
    )

    plan_msg = "\n".join(header)
    if len(plan_msg) + len(list_msg) + 2 < 4000:
        return [plan_msg + "\n\n" + list_msg]
    return [plan_msg, list_msg]


def report_colors(deck: Deck, plan: ManabasePlan) -> list[str]:
    identity: set[str] = set()
    for e in deck.mainboard:
        identity.update(e.card.color_identity)
    return [c for c in "WUBRG" if c in identity]


def _escape_pre(text: str) -> str:
    return (
        text.replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
    )
