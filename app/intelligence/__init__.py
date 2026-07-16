from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.routerai import analyze_card_intelligence
from app.config import Settings
from app.db.models import (
    CardAnalysisJob,
    CardIntelligence,
    CardIntelligenceTag,
    CardSynergyEdge,
    StandardCardCatalog,
)
from app.logging_setup import get_logger
from app.scryfall import normalize_name

log = get_logger(__name__)

SCHEMA_VERSION = 1

ALLOWED_ROLES = frozenset(
    {"threat", "enabler", "removal", "draw", "ramp", "finisher", "utility", "land", "interaction"}
)
ALLOWED_ARCH = frozenset({"aggro", "midrange", "control", "tempo", "ramp", "combo"})


def validate_intelligence(
    data: dict[str, Any],
    *,
    expected_name: str,
    expected_oracle_id: str,
    printed_mv: float,
) -> dict[str, Any]:
    """Normalize/validate AI JSON; soft-drop unknown roles/tags."""
    name = str(data.get("name") or expected_name).strip()
    if normalize_name(name.split("//")[0]) != normalize_name(expected_name.split("//")[0]):
        name = expected_name

    roles = [r for r in (data.get("roles") or []) if str(r).lower() in ALLOWED_ROLES]
    roles = [str(r).lower() for r in roles] or ["utility"]
    archetypes = [
        a for a in (data.get("archetypes") or []) if str(a).lower() in ALLOWED_ARCH
    ]
    archetypes = [str(a).lower() for a in archetypes]

    def _str_list(key: str) -> list[str]:
        raw = data.get(key) or []
        if not isinstance(raw, list):
            return []
        return [str(x).strip().lower().replace(" ", "_")[:64] for x in raw if str(x).strip()][:20]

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
        "cost_modifiers": _str_list("cost_modifiers"),
        "needs_tags": _str_list("needs_tags"),
        "provides_tags": _str_list("provides_tags"),
        "synergy_keywords": _str_list("synergy_keywords"),
        "anti_synergy": _str_list("anti_synergy"),
        "mana_colors": [
            c for c in (data.get("mana_colors") or []) if str(c).upper() in "WUBRG"
        ],
        "curve_impact": str(data.get("curve_impact") or "")[:128] or None,
        "notes_ru": str(data.get("notes_ru") or "")[:2000] or None,
        "synergy_with_hints": _str_list("synergy_with_hints"),
    }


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
    for tag in validated["provides_tags"]:
        session.add(
            CardIntelligenceTag(oracle_id=validated["oracle_id"], tag=tag, kind="provides")
        )
    for tag in validated["needs_tags"]:
        session.add(
            CardIntelligenceTag(oracle_id=validated["oracle_id"], tag=tag, kind="needs")
        )
    for tag in validated["synergy_keywords"]:
        session.add(
            CardIntelligenceTag(oracle_id=validated["oracle_id"], tag=tag, kind="synergy")
        )
    for tag in validated["anti_synergy"]:
        session.add(
            CardIntelligenceTag(oracle_id=validated["oracle_id"], tag=tag, kind="anti")
        )

    await session.commit()
    await session.refresh(row)
    return row


async def rebuild_synergy_edges(session: AsyncSession, oracle_id: str) -> int:
    """Connect card to others sharing complementary needs/provides tags."""
    result = await session.execute(
        select(CardIntelligence).where(CardIntelligence.oracle_id == oracle_id)
    )
    src = result.scalar_one_or_none()
    if not src:
        return 0

    await session.execute(
        delete(CardSynergyEdge).where(CardSynergyEdge.from_oracle_id == oracle_id)
    )

    provides = set(src.provides_tags or [])
    needs = set(src.needs_tags or [])
    syn = set(src.synergy_keywords or [])

    others = await session.execute(
        select(CardIntelligence).where(
            CardIntelligence.oracle_id != oracle_id,
            CardIntelligence.stale.is_(False),
        )
    )
    n = 0
    for other in others.scalars().all():
        o_prov = set(other.provides_tags or [])
        o_needs = set(other.needs_tags or [])
        o_syn = set(other.synergy_keywords or [])
        score = 0.0
        reason = "tag_overlap"
        # This card needs what other provides
        match_np = needs & o_prov
        if match_np:
            score += 2.0 * len(match_np)
            reason = "enabler_payoff"
        match_pn = provides & o_needs
        if match_pn:
            score += 2.0 * len(match_pn)
            reason = "enabler_payoff"
        shared = syn & o_syn
        if shared:
            score += 1.0 * len(shared)
        if score <= 0:
            continue
        # Soft color gate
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
    session: AsyncSession,
    settings: Settings,
    card: StandardCardCatalog,
    *,
    model: str | None = None,
) -> CardIntelligence | None:
    payload = {
        "oracle_id": card.oracle_id,
        "name": card.name,
        "mana_cost": card.mana_cost,
        "cmc": card.cmc,
        "type_line": card.type_line,
        "oracle_text": card.oracle_text,
        "colors": card.colors,
        "color_identity": card.color_identity,
        "keywords": card.keywords,
    }
    model_name = model or settings.routerai_reasoning_model
    raw = await analyze_card_intelligence(settings, model=model_name, card_payload=payload)
    if not raw:
        return None
    validated = validate_intelligence(
        raw,
        expected_name=card.name,
        expected_oracle_id=card.oracle_id,
        printed_mv=float(card.cmc or 0),
    )
    row = await upsert_intelligence(
        session,
        validated,
        model=model_name,
        snapshot_id=card.snapshot_id,
        raw=raw,
    )
    await rebuild_synergy_edges(session, card.oracle_id)
    return row


async def create_set_job(
    session: AsyncSession,
    set_code: str,
    *,
    model: str,
    created_by: int | None,
    cards: list[StandardCardCatalog],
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


async def run_set_job(
    session: AsyncSession,
    settings: Settings,
    job_id: int,
    cards: list[StandardCardCatalog],
    *,
    progress_cb=None,
) -> CardAnalysisJob:
    result = await session.execute(
        select(CardAnalysisJob).where(CardAnalysisJob.id == job_id)
    )
    job = result.scalar_one()
    job.status = "running"
    await session.commit()

    # Resume: skip already analyzed non-stale
    existing = await session.execute(
        select(CardIntelligence.oracle_id).where(CardIntelligence.stale.is_(False))
    )
    done_ids = {r[0] for r in existing.all()}

    max_n = min(len(cards), settings.card_analysis_max_per_job)
    for i, card in enumerate(cards[:max_n]):
        if card.oracle_id in done_ids and job.cursor_name:
            # still allow re-run if stale; skip fresh
            intel = await get_intelligence(session, card.oracle_id)
            if intel and not intel.stale:
                job.done_count += 1
                continue
        try:
            row = await analyze_one_card(session, settings, card, model=job.model)
            if row:
                job.done_count += 1
                done_ids.add(card.oracle_id)
            else:
                job.failed_count += 1
        except Exception as exc:  # noqa: BLE001
            log.warning("analyze_set_card_failed", name=card.name, error=str(exc))
            job.failed_count += 1
        job.cursor_name = card.name
        job.updated_at = datetime.now(timezone.utc)
        await session.commit()
        if progress_cb and (i + 1) % 5 == 0:
            await progress_cb(job)

    job.status = "done"
    await session.commit()
    await session.refresh(job)
    return job


async def candidates_for_anchor(
    session: AsyncSession,
    anchor_oracle_id: str,
    *,
    limit: int = 80,
) -> list[tuple[CardIntelligence, float]]:
    """Rank other cards by synergy edges + tag overlap."""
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
        a_needs = set(anchor.needs_tags or [])
        a_prov = set(anchor.provides_tags or [])
        a_syn = set(anchor.synergy_keywords or [])
        for o in others.scalars().all():
            bonus = 0.0
            bonus += 1.5 * len(a_needs & set(o.provides_tags or []))
            bonus += 1.5 * len(a_prov & set(o.needs_tags or []))
            bonus += 1.0 * len(a_syn & set(o.synergy_keywords or []))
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
