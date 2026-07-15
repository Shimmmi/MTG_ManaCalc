from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import StoredDeck, UserProfile


async def upsert_user(session: AsyncSession, telegram_id: int) -> UserProfile:
    result = await session.execute(
        select(UserProfile).where(UserProfile.telegram_id == telegram_id)
    )
    user = result.scalar_one_or_none()
    if user:
        user.last_seen_at = datetime.now(timezone.utc)
    else:
        user = UserProfile(telegram_id=telegram_id)
        session.add(user)
    await session.commit()
    return user


async def save_deck(
    session: AsyncSession,
    telegram_id: int,
    *,
    raw_text: str,
    deck_json: dict,
    analysis_json: dict | None,
    format_name: str = "standard",
    archetype: str = "unknown",
) -> StoredDeck:
    result = await session.execute(
        select(StoredDeck)
        .where(StoredDeck.telegram_id == telegram_id)
        .order_by(StoredDeck.updated_at.desc())
    )
    existing = result.scalars().first()
    if existing:
        existing.raw_text = raw_text
        existing.deck_json = deck_json
        existing.analysis_json = analysis_json
        existing.format_name = format_name
        existing.archetype = archetype
        deck = existing
    else:
        deck = StoredDeck(
            telegram_id=telegram_id,
            raw_text=raw_text,
            deck_json=deck_json,
            analysis_json=analysis_json,
            format_name=format_name,
            archetype=archetype,
        )
        session.add(deck)
    await session.commit()
    await session.refresh(deck)
    return deck


async def get_latest_deck(session: AsyncSession, telegram_id: int) -> StoredDeck | None:
    result = await session.execute(
        select(StoredDeck)
        .where(StoredDeck.telegram_id == telegram_id)
        .order_by(StoredDeck.updated_at.desc())
    )
    return result.scalars().first()


async def delete_user_data(session: AsyncSession, telegram_id: int) -> int:
    r1 = await session.execute(delete(StoredDeck).where(StoredDeck.telegram_id == telegram_id))
    r2 = await session.execute(delete(UserProfile).where(UserProfile.telegram_id == telegram_id))
    await session.commit()
    return (r1.rowcount or 0) + (r2.rowcount or 0)
