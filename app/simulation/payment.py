"""Mana payment: each land is one source that produces one mana of a chosen color."""

from __future__ import annotations

import re
from dataclasses import dataclass

from app.domain import COLOR_PIP_RE, GENERIC_RE, HYBRID_RE, PHYREXIAN_RE, ManaCost

COLORS = ("W", "U", "B", "R", "G")


@dataclass(frozen=True)
class PaymentCost:
    """Casting cost for matching against sources (X treated as 0)."""

    strict: tuple[str, ...]
    hybrid: tuple[frozenset[str], ...]
    phyrexian: tuple[str, ...]
    generic: int
    cmc: int

    @property
    def colored_pip_count(self) -> int:
        return len(self.strict) + len(self.hybrid) + len(self.phyrexian)

    @property
    def min_mana(self) -> int:
        """Mana needed if every phyrexian pip is paid with life."""
        return len(self.strict) + len(self.hybrid) + self.generic

    def colors_needed(self) -> set[str]:
        out: set[str] = set(self.strict)
        for pair in self.hybrid:
            out |= set(pair)
        out.update(self.phyrexian)
        return out


def parse_payment(cost: ManaCost) -> PaymentCost:
    raw = cost.raw or ""
    strict = tuple(m.group(1) for m in COLOR_PIP_RE.finditer(raw))
    hybrid = tuple(frozenset((a, b)) for a, b in HYBRID_RE.findall(raw))
    phyrexian = tuple(PHYREXIAN_RE.findall(raw))
    generic = sum(int(m.group(1)) for m in GENERIC_RE.finditer(raw))
    if cost.has_x:
        cmc = generic + len(strict) + len(hybrid) + len(phyrexian)
    else:
        cmc = int(cost.cmc) if cost.cmc else generic + len(strict) + len(hybrid) + len(phyrexian)
    return PaymentCost(
        strict=strict,
        hybrid=hybrid,
        phyrexian=phyrexian,
        generic=generic,
        cmc=max(cmc, generic + len(strict) + len(hybrid)),
    )


def can_pay(sources: list[frozenset[str]], cost: PaymentCost | ManaCost) -> bool:
    """True if `sources` (one frozenset of producible colors each) can pay `cost`.

    A source yields exactly one mana. Colorless ``C`` pays only generic;
    WUBRG pays that color or generic.
    Phyrexian pips are paid with the color if a source remains, otherwise with life.
    """
    pay = cost if isinstance(cost, PaymentCost) else parse_payment(cost)
    srcs = [frozenset(s) for s in sources]
    if len(srcs) < pay.min_mana:
        return False
    used = [False] * len(srcs)
    return _search(srcs, pay, 0, 0, 0, used)


def missing_pip_colors(sources: list[frozenset[str]], cost: PaymentCost | ManaCost) -> list[str]:
    """Greedy leftover strict/hybrid colors when payment fails (diagnostic)."""
    pay = cost if isinstance(cost, PaymentCost) else parse_payment(cost)
    if can_pay(sources, pay):
        return []
    srcs = [frozenset(s) for s in sources]
    used = [False] * len(srcs)
    missing: list[str] = []

    def _take(color: str) -> bool:
        options = [
            (i, len(srcs[i]))
            for i, src in enumerate(srcs)
            if not used[i] and color in src
        ]
        if not options:
            return False
        options.sort(key=lambda t: t[1])
        used[options[0][0]] = True
        return True

    order = sorted(pay.strict, key=lambda c: sum(1 for s in srcs if c in s))
    for color in order:
        if not _take(color):
            missing.append(color)
    for pair in pay.hybrid:
        options = [
            (i, len(srcs[i]))
            for i, src in enumerate(srcs)
            if not used[i] and (src & pair)
        ]
        if not options:
            missing.extend(sorted(pair))
            continue
        options.sort(key=lambda t: t[1])
        used[options[0][0]] = True
    if not missing and pay.min_mana > len(srcs):
        missing.append("generic")
    return missing or ["generic"]


def _search(
    srcs: list[frozenset[str]],
    pay: PaymentCost,
    si: int,
    hi: int,
    pi: int,
    used: list[bool],
) -> bool:
    if si < len(pay.strict):
        color = pay.strict[si]
        candidates = [
            (i, len(srcs[i]))
            for i, src in enumerate(srcs)
            if not used[i] and color in src
        ]
        candidates.sort(key=lambda t: t[1])
        for i, _ in candidates:
            used[i] = True
            if _search(srcs, pay, si + 1, hi, pi, used):
                return True
            used[i] = False
        return False
    if hi < len(pay.hybrid):
        pair = pay.hybrid[hi]
        candidates = [
            (i, len(srcs[i]))
            for i, src in enumerate(srcs)
            if not used[i] and (srcs[i] & pair)
        ]
        candidates.sort(key=lambda t: t[1])
        for i, _ in candidates:
            used[i] = True
            if _search(srcs, pay, si, hi + 1, pi, used):
                return True
            used[i] = False
        return False
    if pi < len(pay.phyrexian):
        # Pay with life (no source)
        if _search(srcs, pay, si, hi, pi + 1, used):
            return True
        color = pay.phyrexian[pi]
        for i, src in enumerate(srcs):
            if used[i] or color not in src:
                continue
            used[i] = True
            if _search(srcs, pay, si, hi, pi + 1, used):
                return True
            used[i] = False
        return False
    leftover = sum(1 for flag in used if not flag)
    return leftover >= pay.generic


_ADD_COLOR_RE = re.compile(r"Add \{([WUBRGC])\}", re.I)
_ADD_OR_RE = re.compile(
    r"Add \{([WUBRGC])\} or \{([WUBRGC])\}",
    re.I,
)
_ANY_COLOR_RE = re.compile(r"mana of any color|mana of any type", re.I)


def colors_from_oracle_and_produced(
    produced_mana: list[str] | None,
    oracle: str | None,
    color_identity: list[str] | None,
    type_line: str = "",
    name: str = "",
) -> frozenset[str]:
    """Possible colors for a generic land (choice set, not simultaneous mana)."""
    if produced_mana:
        colors = frozenset(c for c in produced_mana if c in "WUBRGC")
        if colors:
            return colors
    text = oracle or ""
    if _ANY_COLOR_RE.search(text):
        return frozenset("WUBRGC")
    found: set[str] = set()
    for match in _ADD_OR_RE.finditer(text):
        found.add(match.group(1).upper())
        found.add(match.group(2).upper())
    for match in _ADD_COLOR_RE.finditer(text):
        found.add(match.group(1).upper())
    if found:
        return frozenset(found)
    mapping = {
        "Plains": "W",
        "Island": "U",
        "Swamp": "B",
        "Mountain": "R",
        "Forest": "G",
        "Wastes": "C",
    }
    for land_name, color in mapping.items():
        if land_name in type_line or land_name in name:
            found.add(color)
    if found:
        return frozenset(found)
    ident = [c for c in (color_identity or []) if c in "WUBRG"]
    if ident:
        return frozenset(ident)
    return frozenset({"C"})
