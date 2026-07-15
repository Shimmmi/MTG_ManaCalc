from __future__ import annotations

from pathlib import Path

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.config import Settings
from app.db.models import Base


def ensure_sqlite_dir(database_url: str) -> None:
    if database_url.startswith("sqlite"):
        # sqlite+aiosqlite:///./data/manacalc.db
        raw = database_url.split("///", 1)[-1]
        path = Path(raw)
        if path.parent and str(path.parent) not in (".", ""):
            path.parent.mkdir(parents=True, exist_ok=True)


def create_engine(settings: Settings):
    ensure_sqlite_dir(settings.database_url)
    return create_async_engine(settings.database_url, echo=False)


def create_session_factory(engine) -> async_sessionmaker[AsyncSession]:
    return async_sessionmaker(engine, expire_on_commit=False)


async def init_db(engine) -> None:
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
