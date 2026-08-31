"""Classify land ETB tapped behavior from oracle text.

MTG lands often say \"enters tapped\" even when they can enter untapped
(unless / pay life / if you don't). Callers must not treat a bare substring
match as \"always tapped\".
"""

from __future__ import annotations

import re
from typing import Literal

EtbMode = Literal["always", "conditional", "never"]

ETB_TAPPED_RE = re.compile(
    r"enters? the battlefield tapped|enters? tapped",
    re.IGNORECASE,
)


def classify_etb(oracle: str) -> EtbMode:
    """Return whether a land always, conditionally, or never enters tapped."""
    if not oracle or not ETB_TAPPED_RE.search(oracle):
        return "never"

    text = oracle.lower()

    # Pathways / choose-untapped: "you may have it enter … untapped"
    if "you may" in text and "untapped" in text:
        return "conditional"

    # Fast lands, temples, checks: "enters tapped unless …"
    if "unless" in text:
        return "conditional"

    # Shocks: "you may pay 2 life. If you don't, it enters tapped."
    if "if you don't" in text:
        return "conditional"

    if "pay 2 life" in text or "you may pay 2 life" in text:
        return "conditional"

    # Starting Town / similar: tapped only after N other lands
    if re.search(r"if you (?:have|control) \d+ or more(?: other)? lands", text):
        return "conditional"

    return "always"


def enters_tapped_always(oracle: str) -> bool:
    """True only for lands that unconditionally enter tapped."""
    return classify_etb(oracle) == "always"


def enters_tapped_for_scoring(oracle: str) -> bool:
    """Catalog/scoring boolean: True only when ETB is unconditionally tapped."""
    return enters_tapped_always(oracle)
