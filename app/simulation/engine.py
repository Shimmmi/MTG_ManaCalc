"""Monte Carlo goldfish: land drops, on-curve casts, failure attribution."""

from __future__ import annotations

import random
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from typing import Any

from app.domain import Card, Deck
from app.simulation.lands import (
    BoardState,
    DeckContext,
    build_deck_context,
    describe_land_plugins,
    play_land,
    sources_from_board,
)
from app.simulation.payment import can_pay, missing_pip_colors, parse_payment
from app.simulation.policy import (
    choose_land_to_play,
    london_bottom,
    on_curve_spells,
    should_keep,
    want_untapped_this_turn,
)

# Karsten 90% single-pip sources (60-card, OTP, spell occupies a slot).
KARSTEN_SOURCES_90_OTP = {1: 19, 2: 14, 3: 12, 4: 11, 5: 10, 6: 9, 7: 8}


@dataclass
class SimConfig:
    runs: int = 5000
    on_the_play: bool = True
    min_lands_keep: int = 2
    max_lands_keep: int = 5
    max_mulligans: int = 3
    turns: int = 5
    seed: int | None = None
    color_aware_mulligan: bool = True
    max_turns: int = 8


@dataclass
class SpellSimStats:
    name: str
    attempts: int = 0
    casts: int = 0
    curve_miss: int = 0
    color_miss: int = 0
    tapped_miss: int = 0

    @property
    def cast_rate(self) -> float:
        return round(self.casts / self.attempts, 4) if self.attempts else 0.0

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "attempts": self.attempts,
            "casts": self.casts,
            "curve_miss": self.curve_miss,
            "color_miss": self.color_miss,
            "tapped_miss": self.tapped_miss,
            "cast_rate": self.cast_rate,
        }


@dataclass
class SimResult:
    runs: int
    on_the_play: bool
    land_drop_rate: dict[int, float]
    avg_lands_in_hand_opener: float
    keep_rate_by_size: dict[int, float]
    cast_on_curve: dict[str, float]
    miss_land_drop_by_turn: dict[int, float]
    recommended_note: str
    karsten_lands: float | None = None
    current_lands: int = 0
    turns: int = 5
    attempts: int = 0
    curve_miss: int = 0
    color_miss: int = 0
    tapped_miss: int = 0
    avg_curve_miss_per_game: float = 0.0
    avg_color_miss_per_game: float = 0.0
    avg_tapped_miss_per_game: float = 0.0
    p_game_curve_miss: float = 0.0
    p_game_color_miss: float = 0.0
    p_game_tapped_miss: float = 0.0
    color_miss_by_color: dict[str, float] = field(default_factory=dict)
    per_spell: dict[str, SpellSimStats] = field(default_factory=dict)
    source_rate_by_turn: dict[int, dict[str, float]] = field(default_factory=dict)
    karsten_source_notes: list[str] = field(default_factory=list)
    land_plugins: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "runs": self.runs,
            "on_the_play": self.on_the_play,
            "land_drop_rate": {str(k): v for k, v in self.land_drop_rate.items()},
            "avg_lands_in_hand_opener": self.avg_lands_in_hand_opener,
            "keep_rate_by_size": {str(k): v for k, v in self.keep_rate_by_size.items()},
            "cast_on_curve": self.cast_on_curve,
            "miss_land_drop_by_turn": {
                str(k): v for k, v in self.miss_land_drop_by_turn.items()
            },
            "recommended_note": self.recommended_note,
            "karsten_lands": self.karsten_lands,
            "current_lands": self.current_lands,
            "turns": self.turns,
            "attempts": self.attempts,
            "curve_miss": self.curve_miss,
            "color_miss": self.color_miss,
            "tapped_miss": self.tapped_miss,
            "avg_curve_miss_per_game": self.avg_curve_miss_per_game,
            "avg_color_miss_per_game": self.avg_color_miss_per_game,
            "avg_tapped_miss_per_game": self.avg_tapped_miss_per_game,
            "p_game_curve_miss": self.p_game_curve_miss,
            "p_game_color_miss": self.p_game_color_miss,
            "p_game_tapped_miss": self.p_game_tapped_miss,
            "color_miss_by_color": self.color_miss_by_color,
            "per_spell": {k: v.to_dict() for k, v in self.per_spell.items()},
            "source_rate_by_turn": {
                str(t): dict(colors) for t, colors in self.source_rate_by_turn.items()
            },
            "karsten_source_notes": list(self.karsten_source_notes),
            "land_plugins": list(self.land_plugins),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> SimResult:
        per_spell: dict[str, SpellSimStats] = {}
        for name, raw in (data.get("per_spell") or {}).items():
            per_spell[name] = SpellSimStats(
                name=raw.get("name", name),
                attempts=int(raw.get("attempts", 0)),
                casts=int(raw.get("casts", 0)),
                curve_miss=int(raw.get("curve_miss", 0)),
                color_miss=int(raw.get("color_miss", 0)),
                tapped_miss=int(raw.get("tapped_miss", 0)),
            )
        source_rate: dict[int, dict[str, float]] = {}
        for t, colors in (data.get("source_rate_by_turn") or {}).items():
            source_rate[int(t)] = {str(c): float(v) for c, v in colors.items()}
        return cls(
            runs=int(data.get("runs", 0)),
            on_the_play=bool(data.get("on_the_play", True)),
            land_drop_rate={int(k): v for k, v in (data.get("land_drop_rate") or {}).items()},
            avg_lands_in_hand_opener=float(data.get("avg_lands_in_hand_opener") or 0),
            keep_rate_by_size={
                int(k): v for k, v in (data.get("keep_rate_by_size") or {}).items()
            },
            cast_on_curve=dict(data.get("cast_on_curve") or {}),
            miss_land_drop_by_turn={
                int(k): v for k, v in (data.get("miss_land_drop_by_turn") or {}).items()
            },
            recommended_note=str(data.get("recommended_note") or ""),
            karsten_lands=data.get("karsten_lands"),
            current_lands=int(data.get("current_lands") or 0),
            turns=int(data.get("turns") or 5),
            attempts=int(data.get("attempts") or 0),
            curve_miss=int(data.get("curve_miss") or 0),
            color_miss=int(data.get("color_miss") or 0),
            tapped_miss=int(data.get("tapped_miss") or 0),
            avg_curve_miss_per_game=float(data.get("avg_curve_miss_per_game") or 0),
            avg_color_miss_per_game=float(data.get("avg_color_miss_per_game") or 0),
            avg_tapped_miss_per_game=float(data.get("avg_tapped_miss_per_game") or 0),
            p_game_curve_miss=float(data.get("p_game_curve_miss") or 0),
            p_game_color_miss=float(data.get("p_game_color_miss") or 0),
            p_game_tapped_miss=float(data.get("p_game_tapped_miss") or 0),
            color_miss_by_color=dict(data.get("color_miss_by_color") or {}),
            per_spell=per_spell,
            source_rate_by_turn=source_rate,
            karsten_source_notes=list(data.get("karsten_source_notes") or []),
            land_plugins=list(data.get("land_plugins") or []),
        )


def _horizon(deck: Deck, cfg: SimConfig) -> int:
    cmcs = [int(e.card.cmc) for e in deck.nonland_entries() if e.card.cmc >= 1]
    max_c = max(cmcs) if cmcs else cfg.turns
    return max(cfg.turns, min(cfg.max_turns, max_c))


def _opening_hand(
    library: list[Card],
    rng: random.Random,
    cfg: SimConfig,
    ctx: DeckContext,
) -> tuple[list[Card], list[Card], int]:
    deck = library[:]
    rng.shuffle(deck)
    mulls = 0
    while True:
        hand = deck[:7]
        rest = deck[7:]
        if mulls > 0:
            hand, bottomed = london_bottom(hand, mulls, max_lands_keep=cfg.max_lands_keep)
            rest = rest + bottomed
        keep = should_keep(
            hand,
            min_lands=cfg.min_lands_keep,
            max_lands=cfg.max_lands_keep,
            color_aware=cfg.color_aware_mulligan,
            ctx=ctx,
        )
        if keep or mulls >= cfg.max_mulligans or len(hand) <= 4:
            return hand, rest, len(hand)
        mulls += 1
        deck = hand + rest
        rng.shuffle(deck)


def _attribute(
    n_lands: int,
    cmc: int,
    actual: list[frozenset[str]],
    full: list[frozenset[str]],
    pay,
) -> str | None:
    """Return miss bucket or None if castable with actual sources."""
    if can_pay(actual, pay):
        return None
    if n_lands < cmc:
        return "curve"
    if not can_pay(full, pay):
        return "color"
    return "tapped"


def run_simulation(
    deck: Deck,
    cfg: SimConfig,
    karsten_lands: float | None = None,
) -> SimResult:
    rng = random.Random(cfg.seed)
    library_cards = deck.iter_main_copies()
    ctx = build_deck_context(deck)
    plugins = describe_land_plugins(deck)
    current = deck.land_count()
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
            current_lands=current,
            land_plugins=plugins,
        )

    turns = _horizon(deck, cfg)
    track_names = {
        e.card.name
        for e in deck.nonland_entries()
        if 1 <= int(e.card.cmc) <= turns
    }

    land_drops_hit: Counter[int] = Counter()
    land_drops_total: Counter[int] = Counter()
    opener_lands_sum = 0
    keep_sizes: Counter[int] = Counter()
    spell_stats: dict[str, SpellSimStats] = {n: SpellSimStats(name=n) for n in track_names}
    color_miss_colors: Counter[str] = Counter()
    games_curve = games_color = games_tapped = 0
    source_hits: dict[int, Counter[str]] = defaultdict(Counter)
    source_n: Counter[int] = Counter()

    for _ in range(cfg.runs):
        hand, lib, hand_size = _opening_hand(library_cards, rng, cfg, ctx)
        keep_sizes[hand_size] += 1
        opener_lands_sum += sum(1 for c in hand if c.is_land)
        state = BoardState(lands=[], turn=1, hand=hand, want_untapped=True, ctx=ctx)
        game_curve = game_color = game_tapped = False

        for turn in range(1, turns + 1):
            for land in state.lands:
                land.tapped = False
            state.turn = turn

            if turn > 1 or not cfg.on_the_play:
                if lib:
                    hand.append(lib.pop(0))

            land_drops_total[turn] += 1
            lands_if_play = len(state.lands) + 1
            state.hand = hand
            state.want_untapped = want_untapped_this_turn(hand, lands_if_play)
            curve = on_curve_spells(hand, turn)
            choice = choose_land_to_play(hand, state, curve)
            if choice is not None:
                hand.remove(choice)
                state.hand = hand
                state.lands.append(play_land(choice, state))
                land_drops_hit[turn] += 1

            actual = sources_from_board(state, ignore_tapped=False)
            full = sources_from_board(state, ignore_tapped=True)
            n_lands = len(state.lands)
            source_n[turn] += 1
            for color in "WUBRG":
                if any(color in src for src in full):
                    source_hits[turn][color] += 1

            # Independent attribution for every on-curve spell in hand
            for spell in on_curve_spells(hand, turn):
                stats = spell_stats.setdefault(spell.name, SpellSimStats(name=spell.name))
                stats.attempts += 1
                pay = parse_payment(spell.mana_cost)
                bucket = _attribute(n_lands, int(spell.cmc), actual, full, pay)
                if bucket is None:
                    stats.casts += 1
                elif bucket == "curve":
                    stats.curve_miss += 1
                    game_curve = True
                elif bucket == "color":
                    stats.color_miss += 1
                    game_color = True
                    for color in missing_pip_colors(full, pay):
                        color_miss_colors[color] += 1
                else:
                    stats.tapped_miss += 1
                    game_tapped = True

            # Consume mana in priority order (does not change attribution)
            remaining = actual[:]
            for spell in on_curve_spells(hand, turn):
                pay = parse_payment(spell.mana_cost)
                if can_pay(remaining, pay):
                    hand.remove(spell)
                    # Drop one source per mana spent (approx consume)
                    spend = pay.min_mana
                    if spend <= 0:
                        continue
                    remaining = remaining[spend:] if spend < len(remaining) else []

        if game_curve:
            games_curve += 1
        if game_color:
            games_color += 1
        if game_tapped:
            games_tapped += 1

    n = max(cfg.runs, 1)
    land_drop_rate = {
        t: round(land_drops_hit[t] / max(land_drops_total[t], 1), 4)
        for t in range(1, turns + 1)
    }
    miss = {t: round(1 - land_drop_rate[t], 4) for t in land_drop_rate}
    cast_on_curve = {
        name: stats.cast_rate for name, stats in spell_stats.items() if stats.attempts
    }
    total_attempts = sum(s.attempts for s in spell_stats.values())
    total_curve = sum(s.curve_miss for s in spell_stats.values())
    total_color = sum(s.color_miss for s in spell_stats.values())
    total_tapped = sum(s.tapped_miss for s in spell_stats.values())
    color_share = {}
    color_n = sum(color_miss_colors.values()) or 1
    for color in "WUBRG":
        if color_miss_colors[color]:
            color_share[color] = round(color_miss_colors[color] / color_n, 4)
    if color_miss_colors.get("generic"):
        color_share["generic"] = round(color_miss_colors["generic"] / color_n, 4)

    source_rate: dict[int, dict[str, float]] = {}
    for t in range(1, turns + 1):
        denom = max(source_n[t], 1)
        source_rate[t] = {
            c: round(source_hits[t][c] / denom, 4)
            for c in "WUBRG"
            if ctx.pips_total.get(c, 0) >= 8
        }

    karsten_notes = _karsten_source_notes(ctx, source_rate, deck)
    note = _diagnostic_note(karsten_lands, current, miss, total_attempts, total_curve, total_color, total_tapped)

    return SimResult(
        runs=cfg.runs,
        on_the_play=cfg.on_the_play,
        land_drop_rate=land_drop_rate,
        avg_lands_in_hand_opener=round(opener_lands_sum / n, 2),
        keep_rate_by_size={
            size: round(keep_sizes[size] / n, 4) for size in sorted(keep_sizes)
        },
        cast_on_curve=cast_on_curve,
        miss_land_drop_by_turn=miss,
        recommended_note=note,
        karsten_lands=karsten_lands,
        current_lands=current,
        turns=turns,
        attempts=total_attempts,
        curve_miss=total_curve,
        color_miss=total_color,
        tapped_miss=total_tapped,
        avg_curve_miss_per_game=round(total_curve / n, 3),
        avg_color_miss_per_game=round(total_color / n, 3),
        avg_tapped_miss_per_game=round(total_tapped / n, 3),
        p_game_curve_miss=round(games_curve / n, 4),
        p_game_color_miss=round(games_color / n, 4),
        p_game_tapped_miss=round(games_tapped / n, 4),
        color_miss_by_color=color_share,
        per_spell=spell_stats,
        source_rate_by_turn=source_rate,
        karsten_source_notes=karsten_notes,
        land_plugins=plugins,
    )


def _karsten_source_notes(
    ctx: DeckContext,
    source_rate: dict[int, dict[str, float]],
    deck: Deck,
) -> list[str]:
    notes: list[str] = []
    cheapest: dict[str, int] = {}
    for entry in deck.nonland_entries():
        pay = parse_payment(entry.card.mana_cost)
        cmc = int(entry.card.cmc)
        if cmc < 1:
            continue
        for color in pay.strict:
            cheapest[color] = min(cmc, cheapest.get(color, cmc))
    for color, cmc in cheapest.items():
        if ctx.pips_total.get(color, 0) < 8:
            continue
        rate = (source_rate.get(cmc) or {}).get(color)
        if rate is None:
            continue
        need = KARSTEN_SOURCES_90_OTP.get(min(cmc, 7), 10)
        flag = "ниже 90%" if rate < 0.90 else "ок vs 90%"
        notes.append(
            f"{color} к T{cmc}: {rate:.0%} ({flag}; таблица Карстена ≈ {need} источников для 1 pip)"
        )
    return notes[:6]


def _diagnostic_note(
    karsten_lands: float | None,
    current: int,
    miss: dict[int, float],
    attempts: int,
    curve: int,
    color: int,
    tapped: int,
) -> str:
    parts: list[str] = []
    if karsten_lands is not None:
        parts.append(
            f"Регрессия Карстена по числу земель ≈ {karsten_lands:.1f} (в колоде {current})."
        )
    t3 = miss.get(3, 0)
    if t3 > 0.15:
        parts.append(f"Высокий miss лендропа на T3 ({t3:.0%}) — проблема quantity/curve.")
    elif t3 < 0.05 and current >= 26:
        parts.append("Лендропы очень стабильны; земель может быть с запасом относительно кривой.")
    if attempts:
        lead = max(
            (("curve", curve), ("color", color), ("tapped", tapped)),
            key=lambda t: t[1],
        )
        if lead[1]:
            labels = {
                "curve": "нехватка земель к CMC",
                "color": "нехватка цвета при достаточном числе земель",
                "tapped": "нужный цвет есть, но земля вошла повёрнутой",
            }
            parts.append(f"Главный тип on-curve промаха: {labels[lead[0]]}.")
    return " ".join(parts) if parts else "Симуляция завершена."


def format_sim_message(result: SimResult) -> str:
    otp = "OTP (ход первым)" if result.on_the_play else "OTD (ход вторым)"
    lines = [
        f"<b>Симуляция</b> ({result.runs} игр, {otp}, T1–T{result.turns})",
        f"Земли в колоде: {result.current_lands}"
        + (
            f" · Карстен ≈ {result.karsten_lands:.1f}"
            if result.karsten_lands is not None
            else ""
        ),
        f"Земель в keep: {result.avg_lands_in_hand_opener}",
        "",
        "<b>Промахи on-curve</b>",
        "<i>Попытка = заклинание в руке на ходу своего CMC. Корзины взаимоисключающие: "
        "curve = земель меньше CMC; color = земель хватает, даже все развёрнутые не платят цвет; "
        "tapped = цвет есть, но часть земель повёрнута.</i>",
    ]
    att = max(result.attempts, 1)
    lines.append(
        f"Попыток: {result.attempts} · на игру curve {result.avg_curve_miss_per_game:.2f} / "
        f"color {result.avg_color_miss_per_game:.2f} / tapped {result.avg_tapped_miss_per_game:.2f}"
    )

    def _row(label: str, n: int, p_game: float) -> str:
        return (
            f"• {label}: {n} ({n / att:.0%} попыток; {p_game:.0%} игр ≥1)"
        )

    lines.append(_row("curve", result.curve_miss, result.p_game_curve_miss))
    lines.append(_row("color", result.color_miss, result.p_game_color_miss))
    lines.append(_row("tapped", result.tapped_miss, result.p_game_tapped_miss))
    if result.color_miss_by_color:
        bits = ", ".join(
            f"{c} {p:.0%}" for c, p in result.color_miss_by_color.items()
        )
        lines.append(f"Color miss по цвету: {bits}")

    lines.append("")
    lines.append("<b>P(land drop)</b>")
    for turn, rate in result.land_drop_rate.items():
        m = result.miss_land_drop_by_turn.get(turn, 0)
        lines.append(f"T{turn}: {rate:.1%} (miss {m:.1%})")

    ranked = sorted(
        (s for s in result.per_spell.values() if s.attempts >= max(20, result.runs * 0.02)),
        key=lambda s: (-s.attempts, s.name),
    )[:10]
    if ranked:
        lines.append("")
        lines.append("<b>Заклинания</b> (каст on-curve | в руке)")
        for s in ranked:
            a = max(s.attempts, 1)
            lines.append(
                f"• {s.name}: {s.cast_rate:.0%} "
                f"(curve {s.curve_miss / a:.0%}, color {s.color_miss / a:.0%}, "
                f"tapped {s.tapped_miss / a:.0%})"
            )

    if result.karsten_source_notes:
        lines.append("")
        lines.append("<b>Карстен · источники к ходу</b>")
        lines.extend(f"• {n}" for n in result.karsten_source_notes)

    if result.land_plugins:
        lines.append("")
        lines.append("<b>Utility / special lands</b>")
        lines.extend(f"• {n}" for n in result.land_plugins[:8])

    lines.append("")
    lines.append(result.recommended_note)
    lines.append("")
    lines.append(
        "<i>Модель: 1 земля = 1 мана выбранного цвета; goldfish без оппонента; "
        "dorks и MDFC как спелл не разыгрываются.</i>"
    )
    text = "\n".join(lines)
    if len(text) > 4000:
        text = text[:3990] + "…"
    return text
