"""Resume /analyze_set: skip existing intel and reuse incomplete job."""

from __future__ import annotations

import asyncio
import tempfile
from pathlib import Path
from unittest.mock import AsyncMock, patch

from sqlalchemy import select

from app.config import Settings
from app.db import create_engine, create_session_factory, init_db
from app.db.models import CardAnalysisJob, CardIntelligence, FormatSnapshot, StandardCardCatalog
from app.intelligence import (
    CatalogCardRef,
    create_set_job,
    find_resumable_set_job,
    run_set_job,
    upsert_intelligence,
)


def _settings(db_path: Path) -> Settings:
    return Settings.model_validate(
        {
            "BOT_TOKEN": "test-token",
            "DATABASE_URL": f"sqlite+aiosqlite:///{db_path}",
            "CARD_ANALYSIS_MAX_PER_JOB": 100,
        }
    )


def _ref(name: str, oid: str) -> CatalogCardRef:
    return CatalogCardRef(
        oracle_id=oid,
        name=name,
        mana_cost="{1}{U}",
        cmc=2.0,
        type_line="Creature",
        oracle_text="Flying",
        colors=["U"],
        color_identity=["U"],
        keywords=[],
        snapshot_id=1,
        is_land=False,
    )


async def _seed_catalog(session, names: list[tuple[str, str]]) -> None:
    snap = FormatSnapshot(format_name="standard", card_count=len(names), notes="test")
    session.add(snap)
    await session.flush()
    for name, oid in names:
        session.add(
            StandardCardCatalog(
                snapshot_id=snap.id,
                oracle_id=oid,
                scryfall_id=oid,
                name=name,
                name_normalized=name.lower(),
                mana_cost="{1}",
                cmc=1.0,
                type_line="Creature",
                oracle_text="Test",
                colors=["U"],
                color_identity=["U"],
                keywords=[],
                set_code="TMT",
                is_land=False,
                legal_standard=True,
            )
        )
    await session.commit()


def test_run_set_job_skips_existing_intel_without_ai():
    async def _run() -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "t.db"
            settings = _settings(db_path)
            engine = create_engine(settings)
            await init_db(engine)
            sf = create_session_factory(engine)

            refs = [_ref("Alpha", "o1"), _ref("Beta", "o2"), _ref("Gamma", "o3")]
            async with sf() as session:
                await _seed_catalog(session, [(r.name, r.oracle_id) for r in refs])
                await upsert_intelligence(
                    session,
                    {
                        "oracle_id": "o1",
                        "name": "Alpha",
                        "roles": [{"tag": "threat", "w": 1.0}],
                        "archetypes": [{"tag": "aggro", "w": 1.0}],
                        "printed_mv": 1.0,
                        "effective_mv_typical": 1.0,
                        "cost_modifiers": [],
                        "needs_tags": [],
                        "provides_tags": [],
                        "synergy_keywords": [],
                        "anti_synergy": [],
                        "mana_colors": ["U"],
                        "curve_impact": None,
                        "notes_ru": None,
                        "synergy_with_hints": [],
                    },
                    model="test-model",
                    snapshot_id=1,
                    raw={},
                )
                await upsert_intelligence(
                    session,
                    {
                        "oracle_id": "o2",
                        "name": "Beta",
                        "roles": [{"tag": "draw", "w": 1.0}],
                        "archetypes": [],
                        "printed_mv": 2.0,
                        "effective_mv_typical": 2.0,
                        "cost_modifiers": [],
                        "needs_tags": [],
                        "provides_tags": [],
                        "synergy_keywords": [],
                        "anti_synergy": [],
                        "mana_colors": ["U"],
                        "curve_impact": None,
                        "notes_ru": None,
                        "synergy_with_hints": [],
                    },
                    model="test-model",
                    snapshot_id=1,
                    raw={},
                )
                job = await create_set_job(
                    session,
                    "TMT",
                    model="test-model",
                    created_by=1,
                    cards=refs,
                )
                job_id = job.id

            ai_calls: list[str] = []

            async def fake_analyze(session_factory, settings, card, *, model=None):
                ref = card if isinstance(card, CatalogCardRef) else None
                name = ref.name if ref else getattr(card, "name", "?")
                ai_calls.append(name)
                # Persist minimal intel for Gamma
                async with session_factory() as session:
                    return await upsert_intelligence(
                        session,
                        {
                            "oracle_id": "o3",
                            "name": "Gamma",
                            "roles": [{"tag": "utility", "w": 0.5}],
                            "archetypes": [],
                            "printed_mv": 2.0,
                            "effective_mv_typical": 2.0,
                            "cost_modifiers": [],
                            "needs_tags": [],
                            "provides_tags": [],
                            "synergy_keywords": [],
                            "anti_synergy": [],
                            "mana_colors": ["U"],
                            "curve_impact": None,
                            "notes_ru": None,
                            "synergy_with_hints": [],
                        },
                        model="test-model",
                        snapshot_id=1,
                        raw={},
                    )

            with patch("app.intelligence.analyze_one_card", new=AsyncMock(side_effect=fake_analyze)):
                # Patch where run_set_job looks it up — same module
                with patch(
                    "app.intelligence.__init__.analyze_one_card",
                    new=AsyncMock(side_effect=fake_analyze),
                ):
                    from app import intelligence as intel_mod

                    with patch.object(
                        intel_mod, "analyze_one_card", new=AsyncMock(side_effect=fake_analyze)
                    ):
                        job = await run_set_job(sf, settings, job_id, refs)

            assert ai_calls == ["Gamma"]
            assert job.done_count == 3
            assert getattr(job, "skipped_existing", 0) == 2
            assert job.status == "done"
            await engine.dispose()

    asyncio.run(_run())


def test_find_resumable_set_job_returns_incomplete():
    async def _run() -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "t.db"
            settings = _settings(db_path)
            engine = create_engine(settings)
            await init_db(engine)
            sf = create_session_factory(engine)
            refs = [_ref("A", "a1"), _ref("B", "b1")]
            async with sf() as session:
                job = await create_set_job(
                    session, "TMT", model="m1", created_by=1, cards=refs
                )
                job.status = "running"
                job.done_count = 1
                await session.commit()
                job_id = job.id

                found = await find_resumable_set_job(session, "TMT", model="m1")
                assert found is not None
                assert found.id == job_id

                # Different model → no resume
                assert await find_resumable_set_job(session, "TMT", model="other") is None

                # Completed → no resume
                job.status = "done"
                job.done_count = 2
                await session.commit()
                assert await find_resumable_set_job(session, "TMT", model="m1") is None

            await engine.dispose()

    asyncio.run(_run())


def test_resume_same_job_id_skips_ai_for_done_cards():
    async def _run() -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "t.db"
            settings = _settings(db_path)
            engine = create_engine(settings)
            await init_db(engine)
            sf = create_session_factory(engine)
            refs = [_ref("One", "x1"), _ref("Two", "x2")]

            async with sf() as session:
                job = await create_set_job(
                    session, "TMT", model="m1", created_by=1, cards=refs
                )
                job.status = "running"
                job.done_count = 1
                job.cursor_name = "One"
                await session.commit()
                job_id = job.id
                await upsert_intelligence(
                    session,
                    {
                        "oracle_id": "x1",
                        "name": "One",
                        "roles": [{"tag": "threat", "w": 1.0}],
                        "archetypes": [],
                        "printed_mv": 1.0,
                        "effective_mv_typical": 1.0,
                        "cost_modifiers": [],
                        "needs_tags": [],
                        "provides_tags": [],
                        "synergy_keywords": [],
                        "anti_synergy": [],
                        "mana_colors": ["U"],
                        "curve_impact": None,
                        "notes_ru": None,
                        "synergy_with_hints": [],
                    },
                    model="m1",
                    snapshot_id=None,
                    raw={},
                )

            calls: list[str] = []

            async def fake_analyze(session_factory, settings, card, *, model=None):
                ref = card if isinstance(card, CatalogCardRef) else card
                calls.append(ref.name)
                async with session_factory() as session:
                    return await upsert_intelligence(
                        session,
                        {
                            "oracle_id": "x2",
                            "name": "Two",
                            "roles": [{"tag": "utility", "w": 0.5}],
                            "archetypes": [],
                            "printed_mv": 1.0,
                            "effective_mv_typical": 1.0,
                            "cost_modifiers": [],
                            "needs_tags": [],
                            "provides_tags": [],
                            "synergy_keywords": [],
                            "anti_synergy": [],
                            "mana_colors": ["U"],
                            "curve_impact": None,
                            "notes_ru": None,
                            "synergy_with_hints": [],
                        },
                        model="m1",
                        snapshot_id=None,
                        raw={},
                    )

            from app import intelligence as intel_mod

            with patch.object(
                intel_mod, "analyze_one_card", new=AsyncMock(side_effect=fake_analyze)
            ):
                async with sf() as session:
                    found = await find_resumable_set_job(session, "TMT", model="m1")
                    assert found is not None
                    assert found.id == job_id
                job = await run_set_job(sf, settings, job_id, refs)

            assert calls == ["Two"]
            assert job.id == job_id
            assert job.done_count == 2
            assert job.status == "done"

            async with sf() as session:
                rows = (
                    await session.execute(select(CardIntelligence.oracle_id))
                ).all()
                assert {r[0] for r in rows} == {"x1", "x2"}
                still = await find_resumable_set_job(session, "TMT", model="m1")
                assert still is None

            await engine.dispose()

    asyncio.run(_run())
