"""SQLite engine pragmas for concurrent bot + AI workloads."""

from __future__ import annotations

import asyncio
import tempfile
from pathlib import Path

from sqlalchemy import text

from app.config import Settings
from app.db import create_engine, init_db


def test_sqlite_engine_enables_wal_and_busy_timeout():
    async def _run() -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "test.db"
            settings = Settings.model_validate(
                {
                    "BOT_TOKEN": "test-token",
                    "DATABASE_URL": f"sqlite+aiosqlite:///{db_path}",
                }
            )
            engine = create_engine(settings)
            await init_db(engine)
            async with engine.connect() as conn:
                journal = (await conn.execute(text("PRAGMA journal_mode"))).scalar()
                busy = (await conn.execute(text("PRAGMA busy_timeout"))).scalar()
                sync = (await conn.execute(text("PRAGMA synchronous"))).scalar()
            await engine.dispose()
            assert str(journal).lower() == "wal"
            assert int(busy) >= 30000
            # NORMAL == 1
            assert int(sync) == 1

    asyncio.run(_run())
