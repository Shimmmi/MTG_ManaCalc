"""Land-drop and mulligan policy for goldfish simulation."""

from __future__ import annotations

from app.domain import Card
from app.simulation.lands import (
    BoardState,
    DeckContext,
    play_land,
    potential_colors,
    sources_from_board,
)
from app.simulation.payment import can_pay, parse_payment


def cheapest_colored_spell(hand: list[Card]) -> Card | None:
    colored: list[Card] = []
    for card in hand:
        if card.is_land:
            continue
        cost = parse_payment(card.mana_cost)
        if cost.strict or cost.hybrid:
            colored.append(card)
    if not colored:
        return None
    return min(colored, key=lambda c: (int(c.cmc), -parse_payment(c.mana_cost).colored_pip_count))


def should_keep(
    hand: list[Card],
    *,
    min_lands: int,
    max_lands: int,
    color_aware: bool,
    ctx: DeckContext | None,
) -> bool:
    lands = [c for c in hand if c.is_land]
    n = len(lands)
    if not (min_lands <= n <= max_lands):
        return False
    if not color_aware:
        return True
    spell = cheapest_colored_spell(hand)
    if spell is None:
        return True
    pay = parse_payment(spell.mana_cost)
    needed: set[str] = set(pay.strict)
    for pair in pay.hybrid:
        needed |= set(pair)
    if not needed:
        return True
    available: set[str] = set()
    for land in lands:
        available |= set(c for c in potential_colors(land, ctx) if c in "WUBRG")
    return bool(available & needed)


def london_bottom(
    hand: list[Card],
    n: int,
    *,
    max_lands_keep: int,
) -> tuple[list[Card], list[Card]]:
    remaining = hand[:]
    bottom: list[Card] = []
    for _ in range(min(n, len(remaining) - 1 if remaining else 0)):
        if not remaining:
            break
        land_idxs = [i for i, c in enumerate(remaining) if c.is_land]
        if len(land_idxs) > max_lands_keep:
            idx = land_idxs[-1]
        else:
            nonlands = [(i, c) for i, c in enumerate(remaining) if not c.is_land]
            if nonlands:
                idx = max(nonlands, key=lambda t: t[1].cmc)[0]
            else:
                idx = 0
        bottom.append(remaining.pop(idx))
    return remaining, bottom


def on_curve_spells(hand: list[Card], turn: int) -> list[Card]:
    found: list[Card] = []
    for card in hand:
        if card.is_land:
            continue
        cmc = int(card.cmc)
        if cmc == turn and cmc >= 1:
            found.append(card)
    found.sort(
        key=lambda c: (
            -int(c.cmc),
            -parse_payment(c.mana_cost).colored_pip_count,
            c.name,
        )
    )
    return found


def want_untapped_this_turn(hand: list[Card], lands_after_drop: int) -> bool:
    for card in hand:
        if card.is_land:
            continue
        cmc = int(card.cmc)
        if 1 <= cmc <= lands_after_drop:
            return True
    return False


def _try_play(
    card: Card,
    state: BoardState,
) -> tuple[BoardState, PaymentCost | None]:
    new_state = BoardState(
        lands=list(state.lands),
        turn=state.turn,
        hand=state.hand,
        want_untapped=state.want_untapped,
        ctx=state.ctx,
    )
    new_state.lands = list(state.lands) + [play_land(card, new_state)]
    return new_state, None


def choose_land_to_play(
    hand: list[Card],
    state: BoardState,
    curve_spells: list[Card],
) -> Card | None:
    candidates = [c for c in hand if c.is_land]
    if not candidates:
        return None

    def score(card: Card) -> tuple[int, int, int, int]:
        trial_hand = list(state.hand)
        try:
            trial_hand.remove(card)
        except ValueError:
            pass
        trial = BoardState(
            lands=list(state.lands),
            turn=state.turn,
            hand=trial_hand,
            want_untapped=state.want_untapped,
            ctx=state.ctx,
        )
        played = play_land(card, trial)
        trial.lands = list(state.lands) + [played]
        actual = sources_from_board(trial, ignore_tapped=False)
        full = sources_from_board(trial, ignore_tapped=True)
        enables = 0
        for spell in curve_spells:
            pay = parse_payment(spell.mana_cost)
            if can_pay(actual, pay):
                enables += 20 + int(spell.cmc)
            elif can_pay(full, pay):
                enables += 2
        coverage = 0
        pip_need: dict[str, int] = {}
        for c in trial.hand:
            if c.is_land:
                continue
            pay = parse_payment(c.mana_cost)
            for color in pay.strict:
                pip_need[color] = pip_need.get(color, 0) + 1
        for color, n in pip_need.items():
            have = sum(1 for s in full if color in s)
            coverage += min(n, have)
        untapped_bonus = 0 if played.tapped else (3 if state.want_untapped else 1)
        # Prefer named fixing slightly when coverage ties
        plugin_bonus = 1 if played.plugin_id in {"starting_town", "multiversal_passage", "verge"} else 0
        return (enables, coverage, untapped_bonus, plugin_bonus)

    return max(candidates, key=score)
