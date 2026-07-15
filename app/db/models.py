from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import JSON, Boolean, DateTime, Float, Integer, String, Text, func
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    pass


class CardCache(Base):
    __tablename__ = "card_cache"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    oracle_id: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    name: Mapped[str] = mapped_column(String(256), index=True)
    name_normalized: Mapped[str] = mapped_column(String(256), unique=True, index=True)
    scryfall_id: Mapped[str] = mapped_column(String(64), index=True)
    mana_cost: Mapped[str | None] = mapped_column(String(64), nullable=True)
    cmc: Mapped[float] = mapped_column(Float, default=0.0)
    type_line: Mapped[str] = mapped_column(String(256), default="")
    oracle_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    colors: Mapped[list[Any]] = mapped_column(JSON, default=list)
    color_identity: Mapped[list[Any]] = mapped_column(JSON, default=list)
    produced_mana: Mapped[list[Any] | None] = mapped_column(JSON, nullable=True)
    legalities: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    layout: Mapped[str] = mapped_column(String(64), default="normal")
    raw: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
    )


class LandCatalogEntry(Base):
    __tablename__ = "lands_catalog"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    scryfall_id: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    oracle_id: Mapped[str] = mapped_column(String(64), index=True)
    name: Mapped[str] = mapped_column(String(256), index=True)
    type_line: Mapped[str] = mapped_column(String(256), default="")
    oracle_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    produces: Mapped[list[Any]] = mapped_column(JSON, default=list)
    tags: Mapped[list[Any]] = mapped_column(JSON, default=list)
    enters_tapped: Mapped[bool] = mapped_column(Boolean, default=False)
    is_utility: Mapped[bool] = mapped_column(Boolean, default=False)
    is_basic: Mapped[bool] = mapped_column(Boolean, default=False)
    legal_standard: Mapped[bool] = mapped_column(Boolean, default=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
    )


class UserProfile(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    telegram_id: Mapped[int] = mapped_column(Integer, unique=True, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    last_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
    )


class StoredDeck(Base):
    __tablename__ = "stored_decks"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    telegram_id: Mapped[int] = mapped_column(Integer, index=True)
    format_name: Mapped[str] = mapped_column(String(32), default="standard")
    archetype: Mapped[str] = mapped_column(String(32), default="unknown")
    raw_text: Mapped[str] = mapped_column(Text, default="")
    deck_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    analysis_json: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
    )
