from __future__ import annotations

from pathlib import Path

from sqlalchemy import event
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.config import Settings
from app.db.models import Base


def ensure_sqlite_dir(database_url: str) -> None:
    if database_url.startswith("sqlite"):
        # sqlite+aiosqlite:///./data/manacalc.db
        raw = database_url.split("///", 1)[-1]
        path = Path(raw)
        if path.parent and str(path.parent) not in (".", ""):
            path.parent.mkdir(parents=True, exist_ok=True)


def _is_sqlite(url: str) -> bool:
    return url.startswith("sqlite")


def _configure_sqlite_connection(dbapi_connection, _connection_record) -> None:
    cursor = dbapi_connection.cursor()
    cursor.execute("PRAGMA journal_mode=WAL")
    cursor.execute("PRAGMA busy_timeout=30000")
    cursor.execute("PRAGMA synchronous=NORMAL")
    cursor.close()


def create_engine(settings: Settings):
    ensure_sqlite_dir(settings.database_url)
    kwargs: dict = {"echo": False}
    if _is_sqlite(settings.database_url):
        kwargs["connect_args"] = {"timeout": 30}
        kwargs["poolclass"] = NullPool
    engine = create_async_engine(settings.database_url, **kwargs)
    if _is_sqlite(settings.database_url):
        event.listen(engine.sync_engine, "connect", _configure_sqlite_connection)
    return engine


def create_session_factory(engine) -> async_sessionmaker[AsyncSession]:
    return async_sessionmaker(engine, expire_on_commit=False)


async def init_db(engine) -> None:
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
        await conn.run_sync(_ensure_sqlite_columns)


def _ensure_sqlite_columns(sync_conn) -> None:
    """Additive migrations for SQLite (create_all does not ALTER)."""
    try:
        rows = sync_conn.exec_driver_sql(
            "PRAGMA table_info(card_intelligence_tags)"
        ).fetchall()
    except Exception:  # noqa: BLE001
        return
    cols = {r[1] for r in rows}
    if "weight" not in cols:
        sync_conn.exec_driver_sql(
            "ALTER TABLE card_intelligence_tags ADD COLUMN weight FLOAT DEFAULT 1.0"
        )
