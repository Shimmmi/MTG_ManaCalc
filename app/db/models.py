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


class MetaSnapshot(Base):
    __tablename__ = "meta_snapshots"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    format_name: Mapped[str] = mapped_column(String(32), default="standard", index=True)
    source: Mapped[str] = mapped_column(String(64), default="spicerack")
    num_decks: Mapped[int] = mapped_column(Integer, default=0)
    lookback_days: Mapped[int] = mapped_column(Integer, default=30)
    status: Mapped[str] = mapped_column(String(32), default="ok")  # ok | failed | running
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    fetched_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        index=True,
    )


class MetaLandStat(Base):
    __tablename__ = "meta_land_stats"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    snapshot_id: Mapped[int] = mapped_column(Integer, index=True)
    land_name: Mapped[str] = mapped_column(String(256), index=True)
    color_key: Mapped[str] = mapped_column(String(16), index=True, default="*")
    decks_present: Mapped[int] = mapped_column(Integer, default=0)
    copies_total: Mapped[int] = mapped_column(Integer, default=0)
    avg_copies: Mapped[float] = mapped_column(Float, default=0.0)
    inclusion_rate: Mapped[float] = mapped_column(Float, default=0.0)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
    )


class MetaSyncLock(Base):
    __tablename__ = "meta_sync_lock"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    lock_name: Mapped[str] = mapped_column(String(64), unique=True, default="meta_sync")
    locked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    locked_by: Mapped[str | None] = mapped_column(String(128), nullable=True)


class AiUsageCounter(Base):
    __tablename__ = "ai_usage_counters"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    telegram_id: Mapped[int] = mapped_column(Integer, index=True)
    day: Mapped[str] = mapped_column(String(10), index=True)  # YYYY-MM-DD UTC
    count: Mapped[int] = mapped_column(Integer, default=0)


class FormatSnapshot(Base):
    __tablename__ = "format_snapshots"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    format_name: Mapped[str] = mapped_column(String(32), default="standard", index=True)
    card_count: Mapped[int] = mapped_column(Integer, default=0)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    fetched_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        index=True,
    )


class StandardCardCatalog(Base):
    __tablename__ = "standard_card_catalog"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    snapshot_id: Mapped[int] = mapped_column(Integer, index=True)
    oracle_id: Mapped[str] = mapped_column(String(64), index=True)
    scryfall_id: Mapped[str] = mapped_column(String(64), index=True)
    name: Mapped[str] = mapped_column(String(256), index=True)
    name_normalized: Mapped[str] = mapped_column(String(256), index=True)
    mana_cost: Mapped[str | None] = mapped_column(String(64), nullable=True)
    cmc: Mapped[float] = mapped_column(Float, default=0.0)
    type_line: Mapped[str] = mapped_column(String(256), default="")
    oracle_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    colors: Mapped[list[Any]] = mapped_column(JSON, default=list)
    color_identity: Mapped[list[Any]] = mapped_column(JSON, default=list)
    keywords: Mapped[list[Any]] = mapped_column(JSON, default=list)
    set_code: Mapped[str | None] = mapped_column(String(16), index=True, nullable=True)
    collector_number: Mapped[str | None] = mapped_column(String(32), nullable=True)
    is_land: Mapped[bool] = mapped_column(Boolean, default=False)
    legal_standard: Mapped[bool] = mapped_column(Boolean, default=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
    )


class CardIntelligence(Base):
    __tablename__ = "card_intelligence"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    oracle_id: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    name: Mapped[str] = mapped_column(String(256), index=True)
    schema_version: Mapped[int] = mapped_column(Integer, default=1)
    snapshot_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    printed_mv: Mapped[float] = mapped_column(Float, default=0.0)
    effective_mv_typical: Mapped[float] = mapped_column(Float, default=0.0)
    roles: Mapped[list[Any]] = mapped_column(JSON, default=list)
    archetypes: Mapped[list[Any]] = mapped_column(JSON, default=list)
    cost_modifiers: Mapped[list[Any]] = mapped_column(JSON, default=list)
    needs_tags: Mapped[list[Any]] = mapped_column(JSON, default=list)
    provides_tags: Mapped[list[Any]] = mapped_column(JSON, default=list)
    synergy_keywords: Mapped[list[Any]] = mapped_column(JSON, default=list)
    anti_synergy: Mapped[list[Any]] = mapped_column(JSON, default=list)
    mana_colors: Mapped[list[Any]] = mapped_column(JSON, default=list)
    curve_impact: Mapped[str | None] = mapped_column(String(128), nullable=True)
    notes_ru: Mapped[str | None] = mapped_column(Text, nullable=True)
    synergy_with_hints: Mapped[list[Any]] = mapped_column(JSON, default=list)
    raw_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    model: Mapped[str | None] = mapped_column(String(128), nullable=True)
    stale: Mapped[bool] = mapped_column(Boolean, default=False)
    analyzed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
    )


class CardIntelligenceTag(Base):
    __tablename__ = "card_intelligence_tags"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    oracle_id: Mapped[str] = mapped_column(String(64), index=True)
    tag: Mapped[str] = mapped_column(String(64), index=True)
    kind: Mapped[str] = mapped_column(String(32), default="provides")  # needs|provides|synergy|anti|role|archetype
    weight: Mapped[float] = mapped_column(Float, default=1.0)


class CardSynergyEdge(Base):
    __tablename__ = "card_synergy_edges"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    from_oracle_id: Mapped[str] = mapped_column(String(64), index=True)
    to_oracle_id: Mapped[str] = mapped_column(String(64), index=True)
    score: Mapped[float] = mapped_column(Float, default=1.0)
    reason_code: Mapped[str] = mapped_column(String(64), default="tag_overlap")


class CardAnalysisJob(Base):
    __tablename__ = "card_analysis_jobs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    set_code: Mapped[str] = mapped_column(String(16), index=True)
    status: Mapped[str] = mapped_column(String(32), default="pending", index=True)
    # pending | running | done | failed | cancelled
    model: Mapped[str] = mapped_column(String(128), default="")
    total: Mapped[int] = mapped_column(Integer, default=0)
    done_count: Mapped[int] = mapped_column(Integer, default=0)
    failed_count: Mapped[int] = mapped_column(Integer, default=0)
    cursor_name: Mapped[str | None] = mapped_column(String(256), nullable=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_by: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
    )
