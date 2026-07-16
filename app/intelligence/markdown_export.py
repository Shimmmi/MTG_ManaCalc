"""Export card intelligence rows to Markdown under docs/ for manual review."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import CardIntelligence, StandardCardCatalog
from app.intelligence.ontology import flatten_tags, tag_weights
from app.logging_setup import get_logger

log = get_logger(__name__)

DEFAULT_DOCS_ROOT = Path("docs/card_intelligence")


def slugify_card_name(name: str) -> str:
    base = name.split("//")[0].strip().lower()
    slug = re.sub(r"[^a-z0-9]+", "-", base).strip("-")
    return slug or "card"


def _fmt_weighted(items: Any) -> list[str]:
    weights = tag_weights(items, default=1.0)
    if not weights:
        flat = [f"- {t}" for t in flatten_tags(items)]
        return flat or ["- —"]
    lines: list[str] = []
    for tag, w in sorted(weights.items(), key=lambda t: (-t[1], t[0])):
        lines.append(f"- {tag} (w={w:.2f})")
    return lines or ["- —"]


def card_to_markdown(intel: CardIntelligence, *, set_code: str) -> str:
    analyzed = intel.analyzed_at
    analyzed_s = analyzed.isoformat() if analyzed else "—"
    colors = ", ".join(str(c) for c in (intel.mana_colors or [])) or "—"
    mods = ", ".join(str(m) for m in (intel.cost_modifiers or [])) or "—"
    hints = ", ".join(str(h) for h in (intel.synergy_with_hints or [])) or "—"

    sections = [
        f"# {intel.name}",
        "",
        f"- **oracle_id**: `{intel.oracle_id}`",
        f"- **set**: {set_code or '_unknown'}",
        f"- **model**: `{intel.model or '—'}`",
        f"- **schema_version**: {intel.schema_version}",
        f"- **analyzed_at**: {analyzed_s}",
        f"- **printed_mv**: {intel.printed_mv:.2f}",
        f"- **effective_mv_typical**: {intel.effective_mv_typical:.2f}",
        f"- **stale**: {bool(intel.stale)}",
        "",
        "## Roles",
        *_fmt_weighted(intel.roles),
        "",
        "## Archetypes",
        *_fmt_weighted(intel.archetypes),
        "",
        "## Provides",
        *_fmt_weighted(intel.provides_tags),
        "",
        "## Needs",
        *_fmt_weighted(intel.needs_tags),
        "",
        "## Synergy",
        *_fmt_weighted(intel.synergy_keywords),
        "",
        "## Anti",
        *_fmt_weighted(intel.anti_synergy),
        "",
        "## Cost modifiers / Curve / Colors",
        f"- **cost_modifiers**: {mods}",
        f"- **curve_impact**: {intel.curve_impact or '—'}",
        f"- **mana_colors**: {colors}",
        "",
        "## Notes (RU)",
        intel.notes_ru or "—",
        "",
        "## Synergy hints",
        hints,
        "",
    ]
    return "\n".join(sections)


def docs_root_from_settings(docs_root: str | Path | None) -> Path:
    if docs_root is None or docs_root == "":
        return DEFAULT_DOCS_ROOT
    return Path(docs_root)


def write_card_markdown(
    intel: CardIntelligence,
    *,
    set_code: str | None,
    docs_root: str | Path | None = None,
) -> Path:
    root = docs_root_from_settings(docs_root)
    code = (set_code or "_unknown").upper()
    set_dir = root / code
    set_dir.mkdir(parents=True, exist_ok=True)
    path = set_dir / f"{slugify_card_name(intel.name)}.md"
    path.write_text(card_to_markdown(intel, set_code=code), encoding="utf-8")
    return path


def rebuild_set_index(set_code: str, *, docs_root: str | Path | None = None) -> Path | None:
    root = docs_root_from_settings(docs_root)
    code = (set_code or "_unknown").upper()
    set_dir = root / code
    if not set_dir.is_dir():
        return None
    files = sorted(
        p for p in set_dir.glob("*.md") if p.name != "_index.md" and not p.name.startswith(".")
    )
    lines = [
        f"# {code} — card intelligence",
        "",
        f"Cards: **{len(files)}**",
        "",
    ]
    for p in files:
        title = p.stem.replace("-", " ").title()
        # Prefer H1 from file if present
        try:
            first = p.read_text(encoding="utf-8").splitlines()[0]
            if first.startswith("# "):
                title = first[2:].strip()
        except OSError:
            pass
        lines.append(f"- [{title}]({p.name})")
    lines.append("")
    index = set_dir / "_index.md"
    index.write_text("\n".join(lines), encoding="utf-8")
    return index


def rebuild_root_index(*, docs_root: str | Path | None = None) -> Path:
    root = docs_root_from_settings(docs_root)
    root.mkdir(parents=True, exist_ok=True)
    set_dirs = sorted(
        p for p in root.iterdir() if p.is_dir() and not p.name.startswith(".")
    )
    lines = [
        "# Card intelligence index",
        "",
        "Generated from `/analyze_set` / `/analyze_card`. Source of truth is also SQLite `card_intelligence`.",
        "",
    ]
    for d in set_dirs:
        n = len([p for p in d.glob("*.md") if p.name != "_index.md"])
        lines.append(f"- [{d.name}]({d.name}/_index.md) — {n} cards")
    lines.append("")
    index = root / "_index.md"
    index.write_text("\n".join(lines), encoding="utf-8")
    return index


def export_card_intelligence_safe(
    intel: CardIntelligence,
    *,
    set_code: str | None,
    docs_root: str | Path | None = None,
) -> Path | None:
    """Write MD; log and swallow errors so analysis jobs never fail on I/O."""
    try:
        path = write_card_markdown(intel, set_code=set_code, docs_root=docs_root)
        log.info("card_intel_md_written", path=str(path), name=intel.name)
        return path
    except Exception as exc:  # noqa: BLE001
        log.warning(
            "card_intel_md_failed",
            name=getattr(intel, "name", None),
            error=str(exc),
        )
        return None


@dataclass
class ExportIntelMdResult:
    written: int = 0
    skipped_stale: int = 0
    missing_catalog: int = 0
    sets: dict[str, int] = field(default_factory=dict)
    errors: list[str] = field(default_factory=list)


async def export_intelligence_to_markdown(
    session: AsyncSession,
    *,
    set_code: str | None = None,
    docs_root: str | Path | None = None,
    include_stale: bool = False,
) -> ExportIntelMdResult:
    """
    Dump existing card_intelligence rows to Markdown (no AI).

    set_code=None → all sets that appear in Standard catalog for intel rows.
    """
    result = ExportIntelMdResult()
    root = docs_root_from_settings(docs_root)

    q = (
        select(CardIntelligence, StandardCardCatalog.set_code)
        .outerjoin(
            StandardCardCatalog,
            StandardCardCatalog.oracle_id == CardIntelligence.oracle_id,
        )
        .order_by(CardIntelligence.name)
    )
    if set_code:
        q = q.where(StandardCardCatalog.set_code == set_code.upper())

    rows = (await session.execute(q)).all()
    touched_sets: set[str] = set()

    for intel, cat_set in rows:
        if intel.stale and not include_stale:
            result.skipped_stale += 1
            continue
        code = (cat_set or "_unknown").upper()
        if cat_set is None:
            result.missing_catalog += 1
        path = export_card_intelligence_safe(
            intel, set_code=code, docs_root=root
        )
        if path is None:
            result.errors.append(intel.name)
            continue
        result.written += 1
        result.sets[code] = result.sets.get(code, 0) + 1
        touched_sets.add(code)

    for code in sorted(touched_sets):
        rebuild_set_index(code, docs_root=root)
    if touched_sets or set_code is None:
        rebuild_root_index(docs_root=root)

    log.info(
        "card_intel_md_bulk_export",
        written=result.written,
        skipped_stale=result.skipped_stale,
        sets=len(result.sets),
        filter_set=set_code,
    )
    return result
