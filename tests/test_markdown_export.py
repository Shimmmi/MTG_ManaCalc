"""Markdown export of card intelligence for human review."""

from datetime import datetime, timezone
from pathlib import Path

from app.db.models import CardIntelligence
from app.intelligence.markdown_export import (
    card_to_markdown,
    rebuild_root_index,
    rebuild_set_index,
    slugify_card_name,
    write_card_markdown,
)


def _sample_intel() -> CardIntelligence:
    row = CardIntelligence(oracle_id="oid-1", name="Hamato Guardian Stance")
    row.schema_version = 2
    row.printed_mv = 2.0
    row.effective_mv_typical = 2.0
    row.roles = [{"tag": "threat", "w": 0.95}, {"tag": "pump", "w": 0.4}]
    row.archetypes = [{"tag": "aggro", "w": 0.5}]
    row.provides_tags = [{"tag": "combat_tricks", "w": 0.8}]
    row.needs_tags = [{"tag": "need_combat", "w": 0.3}]
    row.synergy_keywords = []
    row.anti_synergy = []
    row.cost_modifiers = []
    row.mana_colors = ["W", "U"]
    row.curve_impact = "combat"
    row.notes_ru = "Тестовая заметка"
    row.synergy_with_hints = ["threat"]
    row.model = "test-model"
    row.stale = False
    row.analyzed_at = datetime(2026, 7, 16, 12, 0, tzinfo=timezone.utc)
    return row


def test_slugify():
    assert slugify_card_name("Hamato Guardian Stance") == "hamato-guardian-stance"
    assert slugify_card_name("Foo // Bar") == "foo"


def test_write_card_markdown_and_indexes(tmp_path: Path):
    intel = _sample_intel()
    path = write_card_markdown(intel, set_code="TMT", docs_root=tmp_path)
    assert path.exists()
    assert path.name == "hamato-guardian-stance.md"
    text = path.read_text(encoding="utf-8")
    assert "# Hamato Guardian Stance" in text
    assert "threat (w=0.95)" in text
    assert "Тестовая заметка" in text
    assert "TMT" in text

    set_idx = rebuild_set_index("TMT", docs_root=tmp_path)
    assert set_idx is not None
    assert "Hamato Guardian Stance" in set_idx.read_text(encoding="utf-8")

    root_idx = rebuild_root_index(docs_root=tmp_path)
    assert "TMT" in root_idx.read_text(encoding="utf-8")


def test_card_to_markdown_contains_sections():
    md = card_to_markdown(_sample_intel(), set_code="WOE")
    for heading in ("## Roles", "## Provides", "## Needs", "## Notes (RU)"):
        assert heading in md


def test_bulk_export_from_db(tmp_path: Path):
    import asyncio
    import tempfile

    from app.config import Settings
    from app.db import create_engine, create_session_factory, init_db
    from app.db.models import FormatSnapshot, StandardCardCatalog
    from app.intelligence import upsert_intelligence
    from app.intelligence.markdown_export import export_intelligence_to_markdown

    async def _run() -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "t.db"
            settings = Settings.model_validate(
                {
                    "BOT_TOKEN": "t",
                    "DATABASE_URL": f"sqlite+aiosqlite:///{db_path}",
                    "CARD_INTEL_DOCS_DIR": str(tmp_path),
                }
            )
            engine = create_engine(settings)
            await init_db(engine)
            sf = create_session_factory(engine)
            async with sf() as session:
                snap = FormatSnapshot(format_name="standard", card_count=1, notes="t")
                session.add(snap)
                await session.flush()
                session.add(
                    StandardCardCatalog(
                        snapshot_id=snap.id,
                        oracle_id="oid-1",
                        scryfall_id="s1",
                        name="Hamato Guardian Stance",
                        name_normalized="hamato guardian stance",
                        mana_cost="{1}{W}",
                        cmc=2.0,
                        type_line="Instant",
                        oracle_text="Test",
                        colors=["W"],
                        color_identity=["W"],
                        keywords=[],
                        set_code="TMT",
                        is_land=False,
                        legal_standard=True,
                    )
                )
                await session.commit()
                await upsert_intelligence(
                    session,
                    {
                        "oracle_id": "oid-1",
                        "name": "Hamato Guardian Stance",
                        "roles": [{"tag": "threat", "w": 0.9}],
                        "archetypes": [{"tag": "aggro", "w": 0.5}],
                        "printed_mv": 2.0,
                        "effective_mv_typical": 2.0,
                        "cost_modifiers": [],
                        "needs_tags": [],
                        "provides_tags": [],
                        "synergy_keywords": [],
                        "anti_synergy": [],
                        "mana_colors": ["W"],
                        "curve_impact": None,
                        "notes_ru": "bulk",
                        "synergy_with_hints": [],
                    },
                    model="m",
                    snapshot_id=snap.id,
                    raw={},
                )
                out = await export_intelligence_to_markdown(
                    session, set_code="TMT", docs_root=tmp_path
                )
            assert out.written == 1
            assert out.sets.get("TMT") == 1
            md = tmp_path / "TMT" / "hamato-guardian-stance.md"
            assert md.exists()
            assert "bulk" in md.read_text(encoding="utf-8")
            await engine.dispose()

    asyncio.run(_run())
