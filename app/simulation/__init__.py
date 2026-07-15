from __future__ import annotations

import random
from collections import Counter
from dataclasses import dataclass, field
from typing import Any

from app.domain import Card, Deck


COLORS = ("W", "U", "B", "R", "G")


@dataclass
class SimConfig:
    runs: int = 5000
    on_the_play: bool = True
    min_lands_keep: int = 2
    max_lands_keep: int = 5
    max_mulligans: int = 3
    turns: int = 5
    seed: int | None = None


@dataclass
class SimResult:
    runs: int
    on_the_play: bool
    land_drop_rate: dict[int, float]  # turn -> P(had land drop available)
    avg_lands_in_hand_opener: float
    keep_rate_by_size: dict[int, float]
    cast_on_curve: dict[str, float]  # card name -> rate
    miss_land_drop_by_turn: dict[int, float]
    recommended_note: str
    karsten_lands: float | None = None
    current_lands: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "runs": self.runs,
            "on_the_play": self.on_the_play,
            "land_drop_rate": {str(k): v for k, v in self.land_drop_rate.items()},
            "avg_lands_in_hand_opener": self.avg_lands_in_hand_opener,
            "keep_rate_by_size": {str(k): v for k, v in self.keep_rate_by_size.items()},
            "cast_on_curve": self.cast_on_curve,
            "miss_land_drop_by_turn": {str(k): v for k, v in self.miss_land_drop_by_turn.items()},
            "recommended_note": self.recommended_note,
            "karsten_lands": self.karsten_lands,
            "current_lands": self.current_lands,
        }


def _is_land(card: Card) -> bool:
    return card.is_land


def _enters_tapped(card: Card) -> bool:
    text = (card.oracle_text or "").lower()
    if "enters the battlefield tapped" in text or "enters tapped" in text:
        # Optional tap (pathways): "you may"
        if "you may" in text and "untapped" in text:
            return False
        return True
    return False


def _produced(card: Card) -> list[str]:
    if card.produced_mana:
        return list(card.produced_mana)
    # Basics fallback from type line
    mapping = {
        "Plains": "W",
        "Island": "U",
        "Swamp": "B",
        "Mountain": "R",
        "Forest": "G",
    }
    for name, color in mapping.items():
        if name in card.type_line or name in card.name:
            return [color]
    # Color identity as last resort for duals missing produced_mana
    if card.color_identity:
        return list(card.color_identity)
    return ["C"]


def _can_pay(pool: Counter[str], cost_pips: dict[str, int], generic: int, total_cmc: float) -> bool:
    """Greedy colored payment then generic from remaining."""
    remaining = pool.copy()
    for color, need in cost_pips.items():
        if need <= 0:
            continue
        have = remaining.get(color, 0)
        if have < need:
            return False
        remaining[color] -= need
    # Total mana check
    total_available = sum(remaining.values()) + sum(
        pool.get(c, 0) - remaining.get(c, 0) for c in pool
    )
    # Simpler: total mana in pool >= cmc and colored paid
    if sum(pool.values()) < int(total_cmc) and not (
        # X spells: treat X=0
        total_cmc == 0
    ):
        # Recalculate: colored already reserved conceptually
        colored_paid = sum(cost_pips.values())
        leftover = sum(pool.values()) - colored_paid
        # After paying colored from matching, leftover includes wrong colors + C
        # Re-do properly:
        rem = pool.copy()
        for color, need in cost_pips.items():
            rem[color] = rem.get(color, 0) - need
        if any(v < 0 for v in rem.values()):
            return False
        return sum(rem.values()) >= max(generic, int(total_cmc) - colored_paid)
    rem = pool.copy()
    for color, need in cost_pips.items():
        rem[color] = rem.get(color, 0) - need
        if rem[color] < 0:
            return False
    needed_generic = max(generic, int(total_cmc) - sum(cost_pips.values()))
    return sum(v for v in rem.values() if v > 0) >= needed_generic


def _pay(pool: Counter[str], cost_pips: dict[str, int], generic: int, total_cmc: float) -> Counter[str]:
    rem = pool.copy()
    for color, need in cost_pips.items():
        rem[color] -= need
    needed_generic = max(generic, int(total_cmc) - sum(cost_pips.values()))
    # Spend colorless first, then any
    for _ in range(needed_generic):
        if rem.get("C", 0) > 0:
            rem["C"] -= 1
            continue
        for color in list(rem.keys()):
            if rem[color] > 0:
                rem[color] -= 1
                break
    return Counter({k: v for k, v in rem.items() if v > 0})


@dataclass
class _Battlefield:
    lands: list[tuple[Card, bool]] = field(default_factory=list)  # card, tapped_this_turn_etb

    def mana_pool(self, turn_untap: bool = True) -> Counter[str]:
        pool: Counter[str] = Counter()
        for card, etb_tapped in self.lands:
            if etb_tapped:
                continue
            for c in _produced(card):
                pool[c] += 1
        return pool


def _opening_hand(
    library: list[Card],
    rng: random.Random,
    cfg: SimConfig,
) -> tuple[list[Card], list[Card], int]:
    """London mulligan. Returns hand, library, hand_size_kept."""
    deck = library[:]
    rng.shuffle(deck)
    hand_size = 7
    mulls = 0
    while True:
        hand = deck[:hand_size]
        rest = deck[hand_size:]
        lands = sum(1 for c in hand if _is_land(c))
        keep = cfg.min_lands_keep <= lands <= cfg.max_lands_keep
        if keep or mulls >= cfg.max_mulligans or hand_size <= 4:
            # Bottom cards for London
            if mulls > 0 and hand_size < 7:
                # Already drew hand_size; London: draw 7 then bottom mulls
                pass
            return hand, rest, hand_size
        mulls += 1
        # London: shuffle, draw 7, bottom mulls
        deck = hand + rest
        rng.shuffle(deck)
        bottom = mulls
        hand = deck[:7]
        # Put bottom cards back (prefer bottom nonlands if too many lands, else lands)
        to_bottom = []
        remaining_hand = hand[:]
        for _ in range(bottom):
            # Bottom excess lands if many, else highest cmc nonland
            land_idxs = [i for i, c in enumerate(remaining_hand) if _is_land(c)]
            if len(land_idxs) > cfg.max_lands_keep:
                idx = land_idxs[-1]
            else:
                nonlands = [
                    (i, c) for i, c in enumerate(remaining_hand) if not _is_land(c)
                ]
                if nonlands:
                    idx = max(nonlands, key=lambda t: t[1].cmc)[0]
                else:
                    idx = 0
            to_bottom.append(remaining_hand.pop(idx))
        hand_size = 7 - bottom
        deck = remaining_hand + deck[7:] + to_bottom
        rng.shuffle(deck)
        # Next iteration uses hand_size conceptually but London already applied;
        # simplify: accept current hand
        lands = sum(1 for c in remaining_hand if _is_land(c))
        if cfg.min_lands_keep <= lands <= cfg.max_lands_keep or mulls >= cfg.max_mulligans:
            return remaining_hand, deck, hand_size


def _key_spells(deck: Deck, limit: int = 8) -> list[Card]:
    """Spells with colored pips worth tracking."""
    scored: list[tuple[int, Card]] = []
    seen: set[str] = set()
    for entry in deck.nonland_entries():
        card = entry.card
        if card.name in seen:
            continue
        seen.add(card.name)
        pips = card.mana_cost.colored_pip_count
        if pips >= 1:
            scored.append((pips * 10 - int(card.cmc), card))
    scored.sort(key=lambda t: t[0], reverse=True)
    return [c for _, c in scored[:limit]]


def run_simulation(
    deck: Deck,
    cfg: SimConfig,
    karsten_lands: float | None = None,
) -> SimResult:
    rng = random.Random(cfg.seed)
    library_cards = deck.iter_main_copies()
    if len(library_cards) < 7:
        return SimResult(
            runs=0,
            on_the_play=cfg.on_the_play,
            land_drop_rate={},
            avg_lands_in_hand_opener=0.0,
            keep_rate_by_size={},
            cast_on_curve={},
            miss_land_drop_by_turn={},
            recommended_note="Deck too small to simulate.",
            karsten_lands=karsten_lands,
            current_lands=deck.land_count(),
        )

    key_spells = _key_spells(deck)
    land_drops_hit = Counter()  # turn -> hits
    land_drops_total = Counter()
    opener_lands_sum = 0
    keep_sizes: Counter[int] = Counter()
    cast_success: Counter[str] = Counter()
    cast_attempts: Counter[str] = Counter()

    for _ in range(cfg.runs):
        hand, lib, hand_size = _opening_hand(library_cards, rng, cfg)
        keep_sizes[hand_size] += 1
        opener_lands_sum += sum(1 for c in hand if _is_land(c))
        bf = _Battlefield()
        # Track which key spells we want to cast on curve this game
        targets = {c.name: c for c in key_spells}

        for turn in range(1, cfg.turns + 1):
            # Untap: clear ETB tapped flags from previous turn
            bf.lands = [(c, False) for c, _ in bf.lands]

            # Draw
            if turn > 1 or not cfg.on_the_play:
                if lib:
                    hand.append(lib.pop(0))
            elif turn == 1 and cfg.on_the_play:
                pass  # no draw on the play T1

            # Land drop
            land_drops_total[turn] += 1
            land_candidates = [c for c in hand if _is_land(c)]
            played = False
            if land_candidates:
                # Prefer untapped if we need mana this turn
                untapped = [c for c in land_candidates if not _enters_tapped(c)]
                choice = untapped[0] if untapped else land_candidates[0]
                hand.remove(choice)
                bf.lands.append((choice, _enters_tapped(choice)))
                played = True
                land_drops_hit[turn] += 1
            if not played:
                pass  # miss

            pool = bf.mana_pool()
            # Try to cast one spell on curve (cmc == turn) if possible
            castables = [
                c
                for c in hand
                if not _is_land(c) and int(c.cmc) == turn and c.name in targets
            ]
            # Also track any key spell at its cmc
            for c in list(hand):
                if _is_land(c):
                    continue
                if c.name not in targets:
                    continue
                if int(c.cmc) != turn:
                    continue
                cast_attempts[c.name] += 1
                cost = c.mana_cost
                if _can_pay(pool, cost.pips, cost.generic, cost.cmc):
                    cast_success[c.name] += 1
                    hand.remove(c)
                    pool = _pay(pool, cost.pips, cost.generic, cost.cmc)
                    break
            # If none of key spells, still try any on-curve spell for mana pressure realism
            if castables:
                pass

    land_drop_rate = {
        t: round(land_drops_hit[t] / max(land_drops_total[t], 1), 4) for t in range(1, cfg.turns + 1)
    }
    miss = {t: round(1 - land_drop_rate[t], 4) for t in land_drop_rate}
    cast_on_curve = {
        name: round(cast_success[name] / max(cast_attempts[name], 1), 4)
        for name in cast_attempts
    }
    keep_rate = {
        size: round(keep_sizes[size] / cfg.runs, 4) for size in sorted(keep_sizes)
    }

    current = deck.land_count()
    note_parts = []
    if karsten_lands is not None:
        note_parts.append(f"Karsten baseline ≈ {karsten_lands:.1f} lands (you have {current}).")
    t3_miss = miss.get(3, 0)
    if t3_miss > 0.15:
        note_parts.append(
            f"High miss rate on T3 land drop ({t3_miss:.0%}) — consider +1–2 lands."
        )
    elif t3_miss < 0.05 and current >= 26:
        note_parts.append("Very consistent land drops; you might cut a land for a spell.")
    else:
        note_parts.append("Land drops look reasonable for this curve.")

    return SimResult(
        runs=cfg.runs,
        on_the_play=cfg.on_the_play,
        land_drop_rate=land_drop_rate,
        avg_lands_in_hand_opener=round(opener_lands_sum / max(cfg.runs, 1), 2),
        keep_rate_by_size=keep_rate,
        cast_on_curve=cast_on_curve,
        miss_land_drop_by_turn=miss,
        recommended_note=" ".join(note_parts),
        karsten_lands=karsten_lands,
        current_lands=current,
    )


def format_sim_message(result: SimResult) -> str:
    otp = "on the play" if result.on_the_play else "on the draw"
    lines = [
        f"<b>Simulation</b> ({result.runs} runs, {otp})",
        f"Lands in deck: {result.current_lands}",
        f"Avg lands in kept opener: {result.avg_lands_in_hand_opener}",
        "",
        "<b>P(land drop available)</b>",
    ]
    for turn, rate in result.land_drop_rate.items():
        miss = result.miss_land_drop_by_turn.get(turn, 0)
        lines.append(f"T{turn}: {rate:.1%} (miss {miss:.1%})")
    if result.cast_on_curve:
        lines.append("")
        lines.append("<b>Cast on curve (key spells)</b>")
        for name, rate in list(result.cast_on_curve.items())[:8]:
            lines.append(f"• {name}: {rate:.1%}")
    lines.append("")
    lines.append(result.recommended_note)
    lines.append("")
    lines.append("<i>Model limits: no combat/interaction; dorks not fully simulated; "
                 "tapped lands approximated.</i>")
    return "\n".join(lines)
