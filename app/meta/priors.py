from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from app.logging_setup import get_logger

log = get_logger(__name__)

DEFAULT_PRIORS_PATH = Path(__file__).resolve().parents[2] / "data" / "staple_priors.json"


def load_staple_priors(path: Path | None = None) -> dict[str, dict[str, Any]]:
    """Return name -> prior dict from curated JSON."""
    p = path or DEFAULT_PRIORS_PATH
    try:
        raw = json.loads(p.read_text(encoding="utf-8"))
    except FileNotFoundError:
        log.warning("staple_priors_missing", path=str(p))
        return {}
    except json.JSONDecodeError as exc:
        log.warning("staple_priors_invalid", error=str(exc))
        return {}

    out: dict[str, dict[str, Any]] = {}
    for item in raw.get("lands") or []:
        name = (item.get("name") or "").strip()
        if name:
            out[name] = item
    return out


def prior_weight(
    name: str,
    *,
    colors: set[str],
    archetype: str,
    priors: dict[str, dict[str, Any]] | None = None,
) -> float:
    data = (priors or load_staple_priors()).get(name)
    if not data:
        return 0.0
    min_colors = int(data.get("min_colors") or 1)
    if len(colors) < min_colors:
        return 0.0
    allowed = data.get("archetypes") or []
    if allowed and archetype not in allowed and archetype != "unknown":
        return 0.0
    return float(data.get("weight") or 0)
