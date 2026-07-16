"""Archetype-aware deck composition notes from card intelligence + meta."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from typing import Any

from app.db.models import CardIntelligence
from app.domain import Archetype, Deck
from app.intelligence.ontology import tag_names, tag_weights


@dataclass
class CompositionGap:
    bucket: str
    actual: float
    target_min: float | None
    target_max: float | None
    severity: str  # soft | critical
    note_ru: str


@dataclass
class CompositionReport:
    archetype: str
    metrics: dict[str, float] = field(default_factory=dict)
    gaps: list[CompositionGap] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    meta_notes: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "archetype": self.archetype,
            "metrics": self.metrics,
            "gaps": [
                {
                    "bucket": g.bucket,
                    "actual": g.actual,
                    "target_min": g.target_min,
                    "target_max": g.target_max,
                    "severity": g.severity,
                    "note_ru": g.note_ru,
                }
                for g in self.gaps
            ],
            "notes": self.notes,
            "meta_notes": self.meta_notes,
        }


# Soft targets: weighted copies (qty * tag weight) on ~36 nonlands
PROFILES: dict[str, dict[str, tuple[float | None, float | None]]] = {
    # bucket -> (min, max) ; None = unconstrained
    "aggro": {
        "threats": (14.0, None),
        "spot_interaction": (4.0, 8.0),
        "sweepers": (None, 2.0),
        "counters": (None, 1.0),
        "early_curve": (10.0, None),
        "avg_eff_mv": (None, 2.8),
    },
    "midrange": {
        "threats": (10.0, 14.0),
        "spot_interaction": (8.0, 12.0),
        "draw": (4.0, 8.0),
        "sweepers": (0.0, 3.0),
    },
    "control": {
        "counters": (4.0, 8.0),
        "control_interaction": (8.0, 12.0),
        "draw": (6.0, 10.0),
        "early_threats": (None, 6.0),
    },
    "tempo": {
        "spot_interaction": (8.0, 12.0),
        "early_threats": (8.0, 12.0),
        "counters": (2.0, 6.0),
    },
    "ramp": {
        "ramp": (8.0, 12.0),
        "finishers": (6.0, 10.0),
        "spot_interaction": (4.0, 8.0),
    },
}


def _arch_key(archetype: Archetype | str, intel_archs: set[str] | None = None) -> str:
    if intel_archs:
        for a in ("aggro", "control", "tempo", "ramp", "midrange", "combo"):
            if a in intel_archs:
                return "midrange" if a == "combo" else a
    if isinstance(archetype, Archetype):
        v = archetype.value
    else:
        v = str(archetype or "midrange")
    if v not in PROFILES:
        return "midrange"
    return v


def _accumulate_metrics(
    deck: Deck,
    intel_by_oracle: dict[str, CardIntelligence],
) -> dict[str, float]:
    m: dict[str, float] = defaultdict(float)
    eff_mv_sum = 0.0
    eff_mv_n = 0
    for entry in deck.nonland_entries():
        qty = entry.quantity
        card = entry.card
        intel = intel_by_oracle.get(card.oracle_id or "")
        roles = tag_weights(intel.roles) if intel else {}
        provides = tag_weights(intel.provides_tags) if intel else {}
        # Heuristic fallbacks without intel
        if not intel:
            text = (card.oracle_text or "").lower()
            if "destroy target" in text or "exile target" in text:
                provides["spot_removal"] = 0.7
            if "counter target" in text:
                provides["counterspell"] = 0.8
            if card.cmc <= 2 and "creature" in (card.type_line or "").lower():
                provides["cheap_creature"] = 0.8
                roles["threat"] = 0.6

        def add(bucket: str, w: float) -> None:
            m[bucket] += qty * w

        for tag, w in roles.items():
            if tag in {"threat", "finisher"}:
                add("threats", w)
            if tag == "finisher":
                add("finishers", w)
            if tag == "draw":
                add("draw", w)
            if tag == "ramp":
                add("ramp", w)
            if tag in {"removal", "interaction", "discard", "counter"}:
                add("spot_interaction", w * (0.7 if tag == "removal" else 1.0))

        for tag, w in provides.items():
            if tag in {"spot_removal", "exile_removal", "fight_bite", "bounce", "discard"}:
                add("spot_interaction", w)
            if tag == "sweeper":
                add("sweepers", w)
            if tag == "counterspell":
                add("counters", w)
                add("spot_interaction", w * 0.5)
            if tag in {"cheap_creature", "two_drop"}:
                add("early_curve", w)
                add("early_threats", w * 0.8)
            if tag == "top_end":
                add("finishers", w)

        # control_interaction = spot + sweepers + counters
        # filled later

        if intel and intel.effective_mv_typical is not None:
            eff_mv_sum += float(intel.effective_mv_typical) * qty
            eff_mv_n += qty
        else:
            eff_mv_sum += float(card.cmc or 0) * qty
            eff_mv_n += qty

    m["control_interaction"] = (
        m.get("spot_interaction", 0) + m.get("sweepers", 0) + m.get("counters", 0)
    )
    m["avg_eff_mv"] = (eff_mv_sum / eff_mv_n) if eff_mv_n else 0.0
    return dict(m)


def analyze_composition(
    deck: Deck,
    intel_by_oracle: dict[str, CardIntelligence],
    *,
    archetype: Archetype | str | None = None,
    spell_rates: dict[str, float] | None = None,
    deck_names: set[str] | None = None,
) -> CompositionReport:
    arch_votes: set[str] = set()
    for intel in intel_by_oracle.values():
        arch_votes |= tag_names(intel.archetypes)
    arch = _arch_key(archetype or deck.archetype, arch_votes or None)
    metrics = _accumulate_metrics(deck, intel_by_oracle)
    profile = PROFILES.get(arch, PROFILES["midrange"])
    gaps: list[CompositionGap] = []
    notes: list[str] = []

    labels = {
        "threats": "угроз (threats)",
        "spot_interaction": "точечного interaction (removal/bounce/discard)",
        "sweepers": "sweeper'ов",
        "counters": "counterspell",
        "draw": "draw",
        "ramp": "ramp",
        "finishers": "finisher'ов",
        "early_curve": "ранних дропов (1–2)",
        "early_threats": "ранних угроз",
        "control_interaction": "ответов (removal+sweepers+counters)",
        "avg_eff_mv": "среднего effective MV",
    }

    for bucket, (lo, hi) in profile.items():
        actual = float(metrics.get(bucket, 0.0))
        if lo is not None and actual < lo:
            sev = "critical" if actual < lo * 0.5 else "soft"
            note = (
                f"Мало {labels.get(bucket, bucket)} для {arch} "
                f"(≈{actual:.1f} при цели {lo:.0f}+)."
            )
            gaps.append(
                CompositionGap(bucket, actual, lo, hi, sev, note)
            )
            notes.append(note)
        if hi is not None and actual > hi:
            # avg_eff_mv high is bad for aggro; sweepers high bad for aggro
            sev = "soft"
            note = (
                f"Много {labels.get(bucket, bucket)} для {arch} "
                f"(≈{actual:.1f} при цели ≤{hi:.0f})."
            )
            gaps.append(
                CompositionGap(bucket, actual, lo, hi, sev, note)
            )
            notes.append(note)

    meta_notes: list[str] = []
    if spell_rates and deck_names is not None:
        staples = sorted(spell_rates.items(), key=lambda t: (-t[1], t[0]))[:20]
        for name, rate in staples:
            if rate < 0.35:
                continue
            # Only hint interaction/draw-ish staples missing
            if name in deck_names:
                continue
            # Limit noise
            if len(meta_notes) >= 4:
                break
            meta_notes.append(
                f"В мете часто <b>{name}</b> (inclusion ≈{rate:.0%}), у вас нет."
            )

    return CompositionReport(
        archetype=arch,
        metrics={k: round(v, 2) for k, v in metrics.items()},
        gaps=gaps,
        notes=notes[:8],
        meta_notes=meta_notes,
    )


def format_composition_message(report: CompositionReport) -> str:
    lines = [f"<b>Composition</b> ({report.archetype})"]
    if report.notes:
        for n in report.notes:
            lines.append(f"• {n}")
    else:
        lines.append("• По профилю архетипа критических дыр не видно.")
    for n in report.meta_notes[:4]:
        lines.append(f"• {n}")
    return "\n".join(lines)


def critical_buckets(report: CompositionReport) -> list[str]:
    return [g.bucket for g in report.gaps if g.severity == "critical"]


# Map composition gaps -> preferred provide/role tags for BYD refill
REFILL_TAGS: dict[str, set[str]] = {
    "spot_interaction": {"spot_removal", "exile_removal", "bounce", "discard", "removal", "interaction"},
    "counters": {"counterspell", "counter"},
    "control_interaction": {"spot_removal", "sweeper", "counterspell", "removal"},
    "draw": {"draw"},
    "ramp": {"ramp"},
    "threats": {"threat", "finisher", "cheap_creature"},
    "early_curve": {"cheap_creature", "two_drop"},
    "early_threats": {"cheap_creature", "threat"},
    "finishers": {"finisher", "top_end"},
    "sweepers": {"sweeper"},
}
