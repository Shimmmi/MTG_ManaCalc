"""Land simulation plugins: ETB, mana choice, basic land types."""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field
from typing import Protocol

from app.domain import Card, Deck
from app.simulation.payment import colors_from_oracle_and_produced

BASIC_TYPE_TO_COLOR = {
    "Plains": "W",
    "Island": "U",
    "Swamp": "B",
    "Mountain": "R",
    "Forest": "G",
}
COLOR_TO_BASIC = {v: k for k, v in BASIC_TYPE_TO_COLOR.items()}
BASIC_TYPES = tuple(BASIC_TYPE_TO_COLOR.keys())

_CONTROL_TYPES_RE = re.compile(
    r"control (?:an? )?([A-Za-z]+)(?: or (?:an? )?([A-Za-z]+))?",
    re.I,
)
_N_OR_MORE_RE = re.compile(
    r"if you (?:have|control) (\d+) or more other lands",
    re.I,
)
_FEWER_RE = re.compile(
    r"(?:two|2) or fewer other lands",
    re.I,
)
_TWO_OR_MORE_RE = re.compile(
    r"(?:two|2) or more other lands",
    re.I,
)
_UNLESS_BASIC_RE = re.compile(
    r"unless you control (?:an? )?("
    + "|".join(BASIC_TYPES)
    + r")(?: or (?:an? )?("
    + "|".join(BASIC_TYPES)
    + r"))?",
    re.I,
)
_ADD_COLOR_RE = re.compile(r"Add \{([WUBRGC])\}", re.I)
_ACTIVATE_ONLY_RE = re.compile(r"Activate only if you control", re.I)
_PAY_LIFE_RE = re.compile(
    r"pay 2 life|if you don't.*enters tapped|you may pay 2 life",
    re.I,
)


def _norm_name(name: str) -> str:
    return " ".join(name.strip().lower().split())


def basic_types_from_type_line(type_line: str) -> frozenset[str]:
    return frozenset(t for t in BASIC_TYPES if t in (type_line or ""))


def creature_subtypes(type_line: str) -> list[str]:
    if "Creature" not in (type_line or ""):
        return []
    faces = (type_line or "").split("//")
    out: list[str] = []
    for face in faces:
        if "Creature" not in face:
            continue
        if "—" not in face and "–" not in face:
            continue
        sep = "—" if "—" in face else "–"
        tail = face.split(sep, 1)[-1]
        for token in tail.replace("/", " ").split():
            cleaned = token.strip(" .,")
            if cleaned and cleaned[0].isupper():
                out.append(cleaned)
    return out


@dataclass
class DeckContext:
    pips_total: dict[str, int]
    color_identity: list[str]
    creature_type_colors: dict[str, set[str]]
    creature_type_counts: Counter[str]
    most_common_creature_type: str | None


def build_deck_context(deck: Deck) -> DeckContext:
    pips: Counter[str] = Counter()
    type_colors: dict[str, set[str]] = {}
    type_counts: Counter[str] = Counter()
    identity: set[str] = set()
    for entry in deck.mainboard:
        card = entry.card
        identity.update(c for c in card.color_identity if c in "WUBRG")
        if not card.is_land:
            for color, n in card.mana_cost.pips.items():
                if n:
                    pips[color] += n * entry.quantity
            for subtype in creature_subtypes(card.type_line):
                type_counts[subtype] += entry.quantity
                type_colors.setdefault(subtype, set()).update(
                    c for c in card.colors if c in "WUBRG"
                )
    most = type_counts.most_common(1)[0][0] if type_counts else None
    return DeckContext(
        pips_total={c: pips[c] for c in "WUBRG" if pips[c]},
        color_identity=sorted(identity, key=lambda c: "WUBRG".index(c)),
        creature_type_colors=type_colors,
        creature_type_counts=type_counts,
        most_common_creature_type=most,
    )


@dataclass
class BattlefieldLand:
    card: Card
    tapped: bool
    plugin_id: str = "generic"
    chosen_basic: str | None = None
    chosen_creature_type: str | None = None


@dataclass
class BoardState:
    lands: list[BattlefieldLand] = field(default_factory=list)
    turn: int = 1
    hand: list[Card] = field(default_factory=list)
    want_untapped: bool = True
    ctx: DeckContext | None = None

    @property
    def other_lands_before_play(self) -> int:
        return len(self.lands)

    def board_basic_types(self) -> set[str]:
        types: set[str] = set()
        for land in self.lands:
            types |= set(plugin_for(land.card).basic_types(land, self))
        return types


class LandPlugin(Protocol):
    id: str
    label: str

    def matches(self, card: Card) -> bool: ...

    def etb_tapped(self, card: Card, state: BoardState) -> bool: ...

    def on_enter(self, land: BattlefieldLand, state: BoardState) -> None: ...

    def produces(self, land: BattlefieldLand, state: BoardState) -> frozenset[str]: ...

    def basic_types(self, land: BattlefieldLand, state: BoardState) -> frozenset[str]: ...


def _choose_basic(state: BoardState) -> str:
    need: Counter[str] = Counter()
    for card in state.hand:
        if card.is_land:
            continue
        for color, n in card.mana_cost.pips.items():
            if n and color in "WUBRG":
                need[color] += n
    have: Counter[str] = Counter()
    for land in state.lands:
        for color in plugin_for(land.card).produces(land, state):
            if color in "WUBRG":
                have[color] += 1
    ctx = state.ctx
    deck_pips = ctx.pips_total if ctx else {}
    identity = ctx.color_identity if ctx else list("WUBRG")
    scores: list[tuple[int, int, str]] = []
    for color in "WUBRG":
        if identity and color not in identity:
            continue
        deficit = need[color] - have[color]
        scores.append((deficit, deck_pips.get(color, 0), color))
    if not scores:
        return "Island"
    scores.sort(reverse=True)
    return COLOR_TO_BASIC[scores[0][2]]


class StartingTownPlugin:
    id = "starting_town"
    label = "Starting Town (untapped as 1–3rd land; any color)"

    def matches(self, card: Card) -> bool:
        return _norm_name(card.name.split("//")[0]) == "starting town"

    def etb_tapped(self, card: Card, state: BoardState) -> bool:
        n = state.other_lands_before_play
        text = card.oracle_text or ""
        match = _N_OR_MORE_RE.search(text)
        threshold = int(match.group(1)) if match else 3
        return n >= threshold

    def on_enter(self, land: BattlefieldLand, state: BoardState) -> None:
        return None

    def produces(self, land: BattlefieldLand, state: BoardState) -> frozenset[str]:
        return frozenset("WUBRGC")

    def basic_types(self, land: BattlefieldLand, state: BoardState) -> frozenset[str]:
        return frozenset()


class MultiversalPassagePlugin:
    id = "multiversal_passage"
    label = "Multiversal Passage (choose basic type, always untapped)"

    def matches(self, card: Card) -> bool:
        return _norm_name(card.name.split("//")[0]) == "multiversal passage"

    def etb_tapped(self, card: Card, state: BoardState) -> bool:
        return False

    def on_enter(self, land: BattlefieldLand, state: BoardState) -> None:
        land.chosen_basic = _choose_basic(state)

    def produces(self, land: BattlefieldLand, state: BoardState) -> frozenset[str]:
        basic = land.chosen_basic or _choose_basic(state)
        color = BASIC_TYPE_TO_COLOR.get(basic, "U")
        return frozenset({color})

    def basic_types(self, land: BattlefieldLand, state: BoardState) -> frozenset[str]:
        if land.chosen_basic:
            return frozenset({land.chosen_basic})
        return frozenset()


class CourtyardPlugin:
    id = "courtyard"
    label = "Courtyard/Territory (choose creature type)"

    _NAMES = {"secluded courtyard", "unclaimed territory", "cavern of souls"}

    def matches(self, card: Card) -> bool:
        return _norm_name(card.name.split("//")[0]) in self._NAMES

    def etb_tapped(self, card: Card, state: BoardState) -> bool:
        return False

    def on_enter(self, land: BattlefieldLand, state: BoardState) -> None:
        ctx = state.ctx
        land.chosen_creature_type = ctx.most_common_creature_type if ctx else None

    def produces(self, land: BattlefieldLand, state: BoardState) -> frozenset[str]:
        ctx = state.ctx
        chosen = land.chosen_creature_type
        colors: set[str] = {"C"}
        if ctx and chosen and chosen in ctx.creature_type_colors:
            colors |= ctx.creature_type_colors[chosen]
        elif ctx and ctx.color_identity:
            colors |= set(ctx.color_identity)
        else:
            colors |= set("WUBRG")
        return frozenset(colors)

    def basic_types(self, land: BattlefieldLand, state: BoardState) -> frozenset[str]:
        return frozenset()


class VergePlugin:
    id = "verge"
    label = "Verge (second color if you control listed basic types)"

    def matches(self, card: Card) -> bool:
        text = card.oracle_text or ""
        return bool(_ACTIVATE_ONLY_RE.search(text) and "Add {" in text)

    def etb_tapped(self, card: Card, state: BoardState) -> bool:
        return False

    def on_enter(self, land: BattlefieldLand, state: BoardState) -> None:
        return None

    def produces(self, land: BattlefieldLand, state: BoardState) -> frozenset[str]:
        always, gated, types = _parse_verge(land.card.oracle_text or "")
        out: set[str] = set(always)
        if types and (types & state.board_basic_types()):
            out |= set(gated)
        elif not types:
            out |= set(gated)
        return frozenset(out) or colors_from_oracle_and_produced(
            land.card.produced_mana,
            land.card.oracle_text,
            land.card.color_identity,
            land.card.type_line,
            land.card.name,
        )

    def basic_types(self, land: BattlefieldLand, state: BoardState) -> frozenset[str]:
        return basic_types_from_type_line(land.card.type_line)


class ShockPlugin:
    id = "shock"
    label = "Shock/pain (untapped if this turn needs mana)"

    def matches(self, card: Card) -> bool:
        text = card.oracle_text or ""
        if not _PAY_LIFE_RE.search(text):
            return False
        if _norm_name(card.name.split("//")[0]) == "multiversal passage":
            return False
        return True

    def etb_tapped(self, card: Card, state: BoardState) -> bool:
        return not state.want_untapped

    def on_enter(self, land: BattlefieldLand, state: BoardState) -> None:
        return None

    def produces(self, land: BattlefieldLand, state: BoardState) -> frozenset[str]:
        return colors_from_oracle_and_produced(
            land.card.produced_mana,
            land.card.oracle_text,
            land.card.color_identity,
            land.card.type_line,
            land.card.name,
        )

    def basic_types(self, land: BattlefieldLand, state: BoardState) -> frozenset[str]:
        return basic_types_from_type_line(land.card.type_line)


class FastLandPlugin:
    id = "fast_land"
    label = "Fast land (untapped with ≤2 other lands)"

    def matches(self, card: Card) -> bool:
        text = card.oracle_text or ""
        return bool(_FEWER_RE.search(text) and "unless" in text.lower())

    def etb_tapped(self, card: Card, state: BoardState) -> bool:
        return state.other_lands_before_play > 2

    def on_enter(self, land: BattlefieldLand, state: BoardState) -> None:
        return None

    def produces(self, land: BattlefieldLand, state: BoardState) -> frozenset[str]:
        return colors_from_oracle_and_produced(
            land.card.produced_mana,
            land.card.oracle_text,
            land.card.color_identity,
            land.card.type_line,
            land.card.name,
        )

    def basic_types(self, land: BattlefieldLand, state: BoardState) -> frozenset[str]:
        return basic_types_from_type_line(land.card.type_line)


class CheckLandPlugin:
    id = "check"
    label = "Check land (untapped if you control listed types)"

    def matches(self, card: Card) -> bool:
        text = card.oracle_text or ""
        if "unless you control" not in text.lower():
            return False
        if _FEWER_RE.search(text):
            return False
        return bool(_UNLESS_BASIC_RE.search(text) or "basic land" in text.lower())

    def etb_tapped(self, card: Card, state: BoardState) -> bool:
        text = card.oracle_text or ""
        if "basic land" in text.lower() and "unless" in text.lower():
            return not any(
                "Basic" in land.card.type_line or land.card.is_basic_land
                for land in state.lands
            )
        match = _UNLESS_BASIC_RE.search(text)
        if not match:
            if _TWO_OR_MORE_RE.search(text) and "unless" in text.lower():
                return state.other_lands_before_play < 2
            return False
        needed = {g for g in match.groups() if g}
        needed = {n[:1].upper() + n[1:].lower() for n in needed}
        have = state.board_basic_types()
        return not bool(needed & have)

    def on_enter(self, land: BattlefieldLand, state: BoardState) -> None:
        return None

    def produces(self, land: BattlefieldLand, state: BoardState) -> frozenset[str]:
        return colors_from_oracle_and_produced(
            land.card.produced_mana,
            land.card.oracle_text,
            land.card.color_identity,
            land.card.type_line,
            land.card.name,
        )

    def basic_types(self, land: BattlefieldLand, state: BoardState) -> frozenset[str]:
        return basic_types_from_type_line(land.card.type_line)


class ThresholdETBPlugin:
    id = "threshold_etb"
    label = "ETB tapped if N+ other lands"

    def matches(self, card: Card) -> bool:
        text = card.oracle_text or ""
        if _norm_name(card.name.split("//")[0]) == "starting town":
            return False
        return bool(_N_OR_MORE_RE.search(text))

    def etb_tapped(self, card: Card, state: BoardState) -> bool:
        match = _N_OR_MORE_RE.search(card.oracle_text or "")
        if not match:
            return False
        return state.other_lands_before_play >= int(match.group(1))

    def on_enter(self, land: BattlefieldLand, state: BoardState) -> None:
        return None

    def produces(self, land: BattlefieldLand, state: BoardState) -> frozenset[str]:
        return colors_from_oracle_and_produced(
            land.card.produced_mana,
            land.card.oracle_text,
            land.card.color_identity,
            land.card.type_line,
            land.card.name,
        )

    def basic_types(self, land: BattlefieldLand, state: BoardState) -> frozenset[str]:
        return basic_types_from_type_line(land.card.type_line)


class SlowLandPlugin:
    id = "slow_land"
    label = "Slow land (untapped with 2+ other lands)"

    def matches(self, card: Card) -> bool:
        text = (card.oracle_text or "").lower()
        return bool(
            "unless" in text
            and _TWO_OR_MORE_RE.search(text)
            and "fewer" not in text
            and "unless you control a" not in text
        )

    def etb_tapped(self, card: Card, state: BoardState) -> bool:
        return state.other_lands_before_play < 2

    def on_enter(self, land: BattlefieldLand, state: BoardState) -> None:
        return None

    def produces(self, land: BattlefieldLand, state: BoardState) -> frozenset[str]:
        return colors_from_oracle_and_produced(
            land.card.produced_mana,
            land.card.oracle_text,
            land.card.color_identity,
            land.card.type_line,
            land.card.name,
        )

    def basic_types(self, land: BattlefieldLand, state: BoardState) -> frozenset[str]:
        return basic_types_from_type_line(land.card.type_line)


class GenericLandPlugin:
    id = "generic"
    label = "Generic land"

    def matches(self, card: Card) -> bool:
        return True

    def etb_tapped(self, card: Card, state: BoardState) -> bool:
        from app.analysis.etb import classify_etb

        mode = classify_etb(card.oracle_text or "")
        if mode == "always":
            return True
        if mode == "never":
            return False
        # Conditional leftover: treat as untapped when this turn needs mana
        return not state.want_untapped

    def on_enter(self, land: BattlefieldLand, state: BoardState) -> None:
        return None

    def produces(self, land: BattlefieldLand, state: BoardState) -> frozenset[str]:
        return colors_from_oracle_and_produced(
            land.card.produced_mana,
            land.card.oracle_text,
            land.card.color_identity,
            land.card.type_line,
            land.card.name,
        )

    def basic_types(self, land: BattlefieldLand, state: BoardState) -> frozenset[str]:
        return basic_types_from_type_line(land.card.type_line)


_PLUGINS: list[LandPlugin] = [
    StartingTownPlugin(),
    MultiversalPassagePlugin(),
    CourtyardPlugin(),
    VergePlugin(),
    ShockPlugin(),
    FastLandPlugin(),
    CheckLandPlugin(),
    ThresholdETBPlugin(),
    SlowLandPlugin(),
    GenericLandPlugin(),
]
_GENERIC = _PLUGINS[-1]


def plugin_for(card: Card) -> LandPlugin:
    for plugin in _PLUGINS:
        if plugin.matches(card):
            return plugin
    return _GENERIC


def play_land(card: Card, state: BoardState) -> BattlefieldLand:
    plugin = plugin_for(card)
    tapped = plugin.etb_tapped(card, state)
    land = BattlefieldLand(card=card, tapped=tapped, plugin_id=plugin.id)
    plugin.on_enter(land, state)
    return land


def sources_from_board(
    state: BoardState, *, ignore_tapped: bool
) -> list[frozenset[str]]:
    out: list[frozenset[str]] = []
    for land in state.lands:
        if land.tapped and not ignore_tapped:
            continue
        plugin = plugin_for(land.card)
        colors = plugin.produces(land, state)
        out.append(colors if colors else frozenset({"C"}))
    return out


def potential_colors(card: Card, ctx: DeckContext | None) -> frozenset[str]:
    plugin = plugin_for(card)
    dummy = BattlefieldLand(card=card, tapped=False, plugin_id=plugin.id)
    state = BoardState(lands=[], turn=1, hand=[], want_untapped=True, ctx=ctx)
    plugin.on_enter(dummy, state)
    return plugin.produces(dummy, state)


def describe_land_plugins(deck: Deck) -> list[str]:
    lines: list[str] = []
    for entry in deck.land_entries():
        plugin = plugin_for(entry.card)
        if plugin.id == "generic":
            from app.analysis.etb import classify_etb

            mode = classify_etb(entry.card.oracle_text or "")
            if mode == "never" and not entry.card.is_basic_land:
                lines.append(
                    f"{entry.quantity} {entry.card.name} → dual/mono (1 мана на выбор)"
                )
            elif mode != "never":
                lines.append(
                    f"{entry.quantity} {entry.card.name} → {plugin.label} ({mode} ETB)"
                )
            continue
        lines.append(f"{entry.quantity} {entry.card.name} → {plugin.label}")
    return lines


def _parse_verge(oracle: str) -> tuple[set[str], set[str], set[str]]:
    """Return (always_colors, gated_colors, required_basic_types)."""
    always: set[str] = set()
    gated: set[str] = set()
    types: set[str] = set()
    chunks = re.split(r"\n+", oracle)
    for chunk in chunks:
        colors = {m.group(1).upper() for m in _ADD_COLOR_RE.finditer(chunk)}
        if not colors:
            continue
        if _ACTIVATE_ONLY_RE.search(chunk):
            gated |= colors
            match = _CONTROL_TYPES_RE.search(chunk)
            if match:
                for g in match.groups():
                    if not g:
                        continue
                    title = g[:1].upper() + g[1:].lower()
                    if title in BASIC_TYPE_TO_COLOR:
                        types.add(title)
        else:
            always |= colors
    return always, gated, types
