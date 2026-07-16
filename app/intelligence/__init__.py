from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.ai.routerai import analyze_card_intelligence
from app.config import Settings
from app.db.models import (
    CardAnalysisJob,
    CardIntelligence,
    CardIntelligenceTag,
    CardSynergyEdge,
    StandardCardCatalog,
)
from app.intelligence.ontology import (
    ANTI_TAGS,
    ARCHETYPES,
    COST_MODIFIERS_HINTS,
    NEED_TAGS,
    PROVIDES_ALLOWED,
    ROLES,
    SYNERGY_ALLOWED,
    canonicalize,
    flatten_tags,
    parse_weighted_list,
    tag_names,
    tag_weights,
)
from app.logging_setup import get_logger
from app.scryfall import normalize_name

log = get_logger(__name__)

SCHEMA_VERSION = 2

ALLOWED_ROLES = ROLES
ALLOWED_ARCH = ARCHETYPES


@dataclass(frozen=True)
class CatalogCardRef:
    """Detached catalog fields so AI work does not need an open DB session."""

    oracle_id: str
    name: str
    mana_cost: str | None
    cmc: float
    type_line: str
    oracle_text: str | None
    colors: list[str]
    color_identity: list[str]
    keywords: list[str]
    snapshot_id: int | None
    is_land: bool = False
    set_code: str | None = None

    @classmethod
    def from_catalog(cls, card: StandardCardCatalog) -> CatalogCardRef:
        return cls(
            oracle_id=card.oracle_id,
            name=card.name,
            mana_cost=card.mana_cost,
            cmc=float(card.cmc or 0),
            type_line=card.type_line or "",
            oracle_text=card.oracle_text,
            colors=list(card.colors or []),
            color_identity=list(card.color_identity or []),
            keywords=list(card.keywords or []),
            snapshot_id=card.snapshot_id,
            is_land=bool(card.is_land),
            set_code=(card.set_code or None),
        )


def _parse_cost_modifiers(raw: Any) -> list[str]:
    if not isinstance(raw, list):
        return []
    out: list[str] = []
    for item in raw:
        slug = canonicalize(str(item if not isinstance(item, dict) else item.get("tag") or ""))
        if not slug:
            continue
        if slug in COST_MODIFIERS_HINTS or len(slug) <= 64:
            out.append(slug[:64])
        if len(out) >= 12:
            break
    return out


def validate_intelligence(
    data: dict[str, Any],
    *,
    expected_name: str,
    expected_oracle_id: str,
    printed_mv: float,
) -> dict[str, Any]:
    """Normalize/validate AI JSON (schema v2 weighted tags). Unknown tags dropped."""
    name = str(data.get("name") or expected_name).strip()
    if normalize_name(name.split("//")[0]) != normalize_name(expected_name.split("//")[0]):
        name = expected_name

    roles = parse_weighted_list(
        data.get("roles"), allowed=ROLES, default_w=0.7, max_items=8
    ) or [{"tag": "utility", "w": 0.5}]
    archetypes = parse_weighted_list(
        data.get("archetypes"), allowed=ARCHETYPES, default_w=0.6, max_items=4
    )
    provides = parse_weighted_list(
        data.get("provides") or data.get("provides_tags"),
        allowed=PROVIDES_ALLOWED,
        default_w=0.6,
        max_items=12,
    )
    needs = parse_weighted_list(
        data.get("needs") or data.get("needs_tags"),
        allowed=NEED_TAGS,
        default_w=0.6,
        max_items=10,
    )
    synergy = parse_weighted_list(
        data.get("synergy") or data.get("synergy_keywords"),
        allowed=SYNERGY_ALLOWED,
        default_w=0.6,
        max_items=10,
    )
    anti = parse_weighted_list(
        data.get("anti") or data.get("anti_synergy"),
        allowed=ANTI_TAGS,
        default_w=0.6,
        max_items=8,
    )

    try:
        eff = float(data.get("effective_mv_typical", printed_mv))
    except (TypeError, ValueError):
        eff = printed_mv
    try:
        printed = float(data.get("printed_mv", printed_mv))
    except (TypeError, ValueError):
        printed = printed_mv

    return {
        "oracle_id": expected_oracle_id,
        "name": expected_name.split("//")[0].strip(),
        "roles": roles,
        "archetypes": archetypes,
        "printed_mv": printed,
        "effective_mv_typical": max(0.0, min(eff, 16.0)),
        "cost_modifiers": _parse_cost_modifiers(data.get("cost_modifiers")),
        "needs_tags": needs,
        "provides_tags": provides,
        "synergy_keywords": synergy,
        "anti_synergy": anti,
        "mana_colors": [
            c for c in (data.get("mana_colors") or []) if str(c).upper() in "WUBRG"
        ],
        "curve_impact": str(data.get("curve_impact") or "")[:128] or None,
        "notes_ru": str(data.get("notes_ru") or "")[:2000] or None,
        "synergy_with_hints": flatten_tags(data.get("synergy_with_hints"))[:12],
    }


def intel_role_names(intel: CardIntelligence) -> set[str]:
    return tag_names(intel.roles)


def intel_arch_names(intel: CardIntelligence) -> set[str]:
    return tag_names(intel.archetypes)


async def upsert_intelligence(
    session: AsyncSession,
    validated: dict[str, Any],
    *,
    model: str,
    snapshot_id: int | None,
    raw: dict[str, Any],
) -> CardIntelligence:
    result = await session.execute(
        select(CardIntelligence).where(CardIntelligence.oracle_id == validated["oracle_id"])
    )
    row = result.scalar_one_or_none()
    if row is None:
        row = CardIntelligence(oracle_id=validated["oracle_id"])
        session.add(row)

    row.name = validated["name"]
    row.schema_version = SCHEMA_VERSION
    row.snapshot_id = snapshot_id
    row.printed_mv = validated["printed_mv"]
    row.effective_mv_typical = validated["effective_mv_typical"]
    row.roles = validated["roles"]
    row.archetypes = validated["archetypes"]
    row.cost_modifiers = validated["cost_modifiers"]
    row.needs_tags = validated["needs_tags"]
    row.provides_tags = validated["provides_tags"]
    row.synergy_keywords = validated["synergy_keywords"]
    row.anti_synergy = validated["anti_synergy"]
    row.mana_colors = validated["mana_colors"]
    row.curve_impact = validated["curve_impact"]
    row.notes_ru = validated["notes_ru"]
    row.synergy_with_hints = validated["synergy_with_hints"]
    row.raw_json = raw
    row.model = model
    row.stale = False
    row.analyzed_at = datetime.now(timezone.utc)

    await session.execute(
        delete(CardIntelligenceTag).where(
            CardIntelligenceTag.oracle_id == validated["oracle_id"]
        )
    )

    def _add_tags(items: list[dict[str, Any]], kind: str) -> None:
        for item in items:
            session.add(
                CardIntelligenceTag(
                    oracle_id=validated["oracle_id"],
                    tag=item["tag"],
                    kind=kind,
                    weight=float(item.get("w", 1.0)),
                )
            )

    _add_tags(validated["roles"], "role")
    _add_tags(validated["archetypes"], "archetype")
    _add_tags(validated["provides_tags"], "provides")
    _add_tags(validated["needs_tags"], "needs")
    _add_tags(validated["synergy_keywords"], "synergy")
    _add_tags(validated["anti_synergy"], "anti")

    await session.commit()
    await session.refresh(row)
    return row


async def rebuild_synergy_edges(session: AsyncSession, oracle_id: str) -> int:
    """Connect card to others using weighted need↔provide and synergy overlap."""
    result = await session.execute(
        select(CardIntelligence).where(CardIntelligence.oracle_id == oracle_id)
    )
    src = result.scalar_one_or_none()
    if not src:
        return 0

    await session.execute(
        delete(CardSynergyEdge).where(CardSynergyEdge.from_oracle_id == oracle_id)
    )

    provides = tag_weights(src.provides_tags)
    needs = tag_weights(src.needs_tags)
    syn = tag_weights(src.synergy_keywords)
    anti = tag_weights(src.anti_synergy)

    others = await session.execute(
        select(CardIntelligence).where(
            CardIntelligence.oracle_id != oracle_id,
            CardIntelligence.stale.is_(False),
        )
    )
    n = 0
    for other in others.scalars().all():
        o_prov = tag_weights(other.provides_tags)
        o_needs = tag_weights(other.needs_tags)
        o_syn = tag_weights(other.synergy_keywords)
        o_anti = tag_weights(other.anti_synergy)
        score = 0.0
        reason = "tag_overlap"
        for tag, w_need in needs.items():
            if tag in o_prov:
                score += 2.0 * w_need * o_prov[tag]
                reason = "enabler_payoff"
        for tag, w_prov in provides.items():
            if tag in o_needs:
                score += 2.0 * w_prov * o_needs[tag]
                reason = "enabler_payoff"
        for tag, w_syn in syn.items():
            if tag in o_syn:
                score += 1.0 * w_syn * o_syn[tag]
        for tag, w_anti in anti.items():
            if tag in o_syn or tag in o_prov:
                score -= 1.5 * w_anti
        for tag, w_anti in o_anti.items():
            if tag in syn or tag in provides:
                score -= 1.5 * w_anti
        if score <= 0:
            continue
        sc = set(src.mana_colors or [])
        oc = set(other.mana_colors or [])
        if sc and oc and not (sc & oc) and len(sc | oc) > 3:
            score *= 0.4
        session.add(
            CardSynergyEdge(
                from_oracle_id=oracle_id,
                to_oracle_id=other.oracle_id,
                score=round(score, 2),
                reason_code=reason,
            )
        )
        n += 1
    await session.commit()
    return n


async def get_intelligence(
    session: AsyncSession, oracle_id: str
) -> CardIntelligence | None:
    result = await session.execute(
        select(CardIntelligence).where(CardIntelligence.oracle_id == oracle_id)
    )
    return result.scalar_one_or_none()


async def get_intelligence_by_name(
    session: AsyncSession, name: str
) -> CardIntelligence | None:
    norm = normalize_name(name.split("//")[0])
    result = await session.execute(select(CardIntelligence))
    for row in result.scalars().all():
        if normalize_name(row.name.split("//")[0]) == norm:
            return row
    return None


async def mark_stale_outside_catalog(session: AsyncSession) -> int:
    cat = await session.execute(select(StandardCardCatalog.oracle_id))
    legal = {r[0] for r in cat.all()}
    result = await session.execute(select(CardIntelligence))
    n = 0
    for row in result.scalars().all():
        if row.oracle_id not in legal and not row.stale:
            row.stale = True
            n += 1
    await session.commit()
    return n


async def analyze_one_card(
    session_factory: async_sessionmaker[AsyncSession],
    settings: Settings,
    card: StandardCardCatalog | CatalogCardRef,
    *,
    model: str | None = None,
) -> CardIntelligence | None:
    ref = card if isinstance(card, CatalogCardRef) else CatalogCardRef.from_catalog(card)
    payload = {
        "oracle_id": ref.oracle_id,
        "name": ref.name,
        "mana_cost": ref.mana_cost,
        "cmc": ref.cmc,
        "type_line": ref.type_line,
        "oracle_text": ref.oracle_text,
        "colors": ref.colors,
        "color_identity": ref.color_identity,
        "keywords": ref.keywords,
    }
    model_name = model or settings.routerai_reasoning_model
    # AI HTTP must not run under an open SQLite transaction.
    raw = await analyze_card_intelligence(settings, model=model_name, card_payload=payload)
    if not raw:
        return None
    validated = validate_intelligence(
        raw,
        expected_name=ref.name,
        expected_oracle_id=ref.oracle_id,
        printed_mv=float(ref.cmc or 0),
    )
    async with session_factory() as session:
        row = await upsert_intelligence(
            session,
            validated,
            model=model_name,
            snapshot_id=ref.snapshot_id,
            raw=raw,
        )
        await rebuild_synergy_edges(session, ref.oracle_id)
    try:
        from app.intelligence.markdown_export import export_card_intelligence_safe

        export_card_intelligence_safe(
            row,
            set_code=ref.set_code,
            docs_root=settings.card_intel_docs_dir,
        )
    except Exception as exc:  # noqa: BLE001
        log.warning("card_intel_md_hook_failed", name=ref.name, error=str(exc))
    return row


async def create_set_job(
    session: AsyncSession,
    set_code: str,
    *,
    model: str,
    created_by: int | None,
    cards: list[StandardCardCatalog] | list[CatalogCardRef],
) -> CardAnalysisJob:
    job = CardAnalysisJob(
        set_code=set_code.upper(),
        status="pending",
        model=model,
        total=len(cards),
        done_count=0,
        failed_count=0,
        created_by=created_by,
    )
    session.add(job)
    await session.commit()
    await session.refresh(job)
    return job


async def find_resumable_set_job(
    session: AsyncSession,
    set_code: str,
    *,
    model: str,
    stale_running_minutes: int = 15,
) -> CardAnalysisJob | None:
    """Latest incomplete job for set+model (pending/running, or orphaned running)."""
    code = set_code.upper()
    result = await session.execute(
        select(CardAnalysisJob)
        .where(
            CardAnalysisJob.set_code == code,
            CardAnalysisJob.model == model,
            CardAnalysisJob.status.in_(("pending", "running")),
        )
        .order_by(CardAnalysisJob.id.desc())
    )
    job = result.scalars().first()
    if job is None:
        return None
    if job.done_count >= job.total and job.total > 0:
        return None
    # Orphan running jobs are still resumable (handler will continue them).
    _ = stale_running_minutes  # reserved for future TTL cleanup messaging
    return job


async def _persist_job_progress(
    session_factory: async_sessionmaker[AsyncSession],
    job_id: int,
    *,
    done_count: int,
    failed_count: int,
    skipped_existing: int,
    cursor_name: str | None,
    status: str | None = None,
) -> CardAnalysisJob:
    async with session_factory() as session:
        result = await session.execute(
            select(CardAnalysisJob).where(CardAnalysisJob.id == job_id)
        )
        job = result.scalar_one()
        job.done_count = done_count
        job.failed_count = failed_count
        job.cursor_name = cursor_name
        job.updated_at = datetime.now(timezone.utc)
        if status is not None:
            job.status = status
        # Store skip count in error field only when finishing? Keep error clean.
        # Use notes via cursor: optional — skipped tracked by caller return attrs.
        await session.commit()
        await session.refresh(job)
        return job


async def run_set_job(
    session_factory: async_sessionmaker[AsyncSession],
    settings: Settings,
    job_id: int,
    cards: list[StandardCardCatalog] | list[CatalogCardRef],
    *,
    progress_cb=None,
) -> CardAnalysisJob:
    refs = [
        c if isinstance(c, CatalogCardRef) else CatalogCardRef.from_catalog(c) for c in cards
    ]

    async with session_factory() as session:
        result = await session.execute(
            select(CardAnalysisJob).where(CardAnalysisJob.id == job_id)
        )
        job = result.scalar_one()
        job.status = "running"
        model_name = job.model
        # Keep prior failed_count on resume; recount done from intel below.
        prior_failed = int(job.failed_count or 0)
        await session.commit()

    async with session_factory() as session:
        existing = await session.execute(
            select(CardIntelligence.oracle_id).where(CardIntelligence.stale.is_(False))
        )
        done_ids = {r[0] for r in existing.all()}
        await session.rollback()

    max_n = min(len(refs), settings.card_analysis_max_per_job)
    work = refs[:max_n]

    # Recount: how many already have non-stale intel (quick check, no AI).
    skipped_existing = sum(1 for ref in work if ref.oracle_id in done_ids)
    done_count = skipped_existing
    failed_count = prior_failed
    cursor_name: str | None = None
    for ref in work:
        if ref.oracle_id in done_ids:
            cursor_name = ref.name
        else:
            break

    job = await _persist_job_progress(
        session_factory,
        job_id,
        done_count=done_count,
        failed_count=failed_count,
        skipped_existing=skipped_existing,
        cursor_name=cursor_name,
        status="running",
    )
    if progress_cb:
        await progress_cb(job, skipped_existing=skipped_existing)

    for i, ref in enumerate(work):
        if ref.oracle_id in done_ids:
            # Already counted in recount; keep cursor moving for UX.
            cursor_name = ref.name
            if progress_cb and (i + 1) % 25 == 0:
                job = await _persist_job_progress(
                    session_factory,
                    job_id,
                    done_count=done_count,
                    failed_count=failed_count,
                    skipped_existing=skipped_existing,
                    cursor_name=cursor_name,
                )
                await progress_cb(job, skipped_existing=skipped_existing)
            continue

        try:
            row = await analyze_one_card(
                session_factory, settings, ref, model=model_name
            )
            if row:
                done_count += 1
                done_ids.add(ref.oracle_id)
            else:
                failed_count += 1
        except Exception as exc:  # noqa: BLE001
            log.warning("analyze_set_card_failed", name=ref.name, error=str(exc))
            failed_count += 1
        cursor_name = ref.name
        job = await _persist_job_progress(
            session_factory,
            job_id,
            done_count=done_count,
            failed_count=failed_count,
            skipped_existing=skipped_existing,
            cursor_name=cursor_name,
        )
        if progress_cb and (i + 1) % 5 == 0:
            await progress_cb(job, skipped_existing=skipped_existing)

    job = await _persist_job_progress(
        session_factory,
        job_id,
        done_count=done_count,
        failed_count=failed_count,
        skipped_existing=skipped_existing,
        cursor_name=cursor_name,
        status="done",
    )
    # Attach for handler UX (not a DB column)
    setattr(job, "skipped_existing", skipped_existing)
    try:
        from app.intelligence.markdown_export import rebuild_root_index, rebuild_set_index

        set_code = (job.set_code or "_unknown").upper()
        rebuild_set_index(set_code, docs_root=settings.card_intel_docs_dir)
        rebuild_root_index(docs_root=settings.card_intel_docs_dir)
    except Exception as exc:  # noqa: BLE001
        log.warning("card_intel_md_index_failed", error=str(exc), job_id=job_id)
    return job



async def candidates_for_anchor(
    session: AsyncSession,
    anchor_oracle_id: str,
    *,
    limit: int = 80,
) -> list[tuple[CardIntelligence, float]]:
    """Rank other cards by weighted synergy edges + tag overlap."""
    edges = await session.execute(
        select(CardSynergyEdge)
        .where(CardSynergyEdge.from_oracle_id == anchor_oracle_id)
        .order_by(CardSynergyEdge.score.desc())
    )
    scored: dict[str, float] = {}
    for e in edges.scalars().all():
        scored[e.to_oracle_id] = scored.get(e.to_oracle_id, 0) + float(e.score)

    anchor = await get_intelligence(session, anchor_oracle_id)
    if anchor:
        others = await session.execute(
            select(CardIntelligence).where(
                CardIntelligence.oracle_id != anchor_oracle_id,
                CardIntelligence.stale.is_(False),
            )
        )
        a_needs = tag_weights(anchor.needs_tags)
        a_prov = tag_weights(anchor.provides_tags)
        a_syn = tag_weights(anchor.synergy_keywords)
        for o in others.scalars().all():
            bonus = 0.0
            o_prov = tag_weights(o.provides_tags)
            o_needs = tag_weights(o.needs_tags)
            o_syn = tag_weights(o.synergy_keywords)
            for tag, w in a_needs.items():
                if tag in o_prov:
                    bonus += 1.5 * w * o_prov[tag]
            for tag, w in a_prov.items():
                if tag in o_needs:
                    bonus += 1.5 * w * o_needs[tag]
            for tag, w in a_syn.items():
                if tag in o_syn:
                    bonus += 1.0 * w * o_syn[tag]
            if bonus:
                scored[o.oracle_id] = scored.get(o.oracle_id, 0) + bonus

    if not scored:
        return []

    ids = list(scored.keys())
    result = await session.execute(
        select(CardIntelligence).where(
            CardIntelligence.oracle_id.in_(ids),
            CardIntelligence.stale.is_(False),
        )
    )
    rows = list(result.scalars().all())
    ranked = [(r, scored.get(r.oracle_id, 0)) for r in rows]
    ranked.sort(key=lambda t: (-t[1], t[0].name))
    return ranked[:limit]


async def mark_intel_stale_for_v2(session: AsyncSession) -> int:
    """Mark schema_version < 2 rows stale so admin can re-run analyze_set."""
    result = await session.execute(select(CardIntelligence))
    n = 0
    for row in result.scalars().all():
        if int(row.schema_version or 1) < SCHEMA_VERSION and not row.stale:
            row.stale = True
            n += 1
    await session.commit()
    return n
