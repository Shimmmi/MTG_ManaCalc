from __future__ import annotations

from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.config import Settings
from app.db.models import MetaLandStat, MetaSnapshot, MetaSyncLock
from app.ingest import parse_decklist_text
from app.logging_setup import get_logger
from app.meta.priors import load_staple_priors, prior_weight
from app.meta.magicgg import fetch_standard_meta_decklists
from app.scryfall import normalize_name

log = get_logger(__name__)

COLOR_ORDER = "WUBRG"


def color_key_from_identity(colors: list[str] | set[str]) -> str:
    s = {c for c in colors if c in COLOR_ORDER}
    return "".join(c for c in COLOR_ORDER if c in s) or "*"


def color_key_fallbacks(key: str) -> list[str]:
    """Exact key, then pairwise subsets, then global *."""
    keys: list[str] = []
    if key and key != "*":
        keys.append(key)
        colors = list(key)
        if len(colors) >= 3:
            for i, a in enumerate(colors):
                for b in colors[i + 1 :]:
                    pair = color_key_from_identity([a, b])
                    if pair not in keys:
                        keys.append(pair)
        for c in colors:
            mono = color_key_from_identity([c])
            if mono not in keys:
                keys.append(mono)
    keys.append("*")
    return keys


def _guess_identity_from_lines(names_qty: list[tuple[str, int]]) -> set[str]:
    """Best-effort identity from card names (basics)."""
    basics = {
        "plains": "W",
        "island": "U",
        "swamp": "B",
        "mountain": "R",
        "forest": "G",
    }
    colors: set[str] = set()
    for name, _qty in names_qty:
        n = normalize_name(name.split("//")[0])
        if n in basics:
            colors.add(basics[n])
    return colors


async def try_acquire_lock(session: AsyncSession, locked_by: str, ttl_minutes: int = 30) -> bool:
    result = await session.execute(
        select(MetaSyncLock).where(MetaSyncLock.lock_name == "meta_sync")
    )
    row = result.scalar_one_or_none()
    now = datetime.now(timezone.utc)
    if row is None:
        session.add(
            MetaSyncLock(lock_name="meta_sync", locked_at=now, locked_by=locked_by)
        )
        await session.commit()
        return True
    if row.locked_at is not None:
        locked_at = row.locked_at
        if locked_at.tzinfo is None:
            locked_at = locked_at.replace(tzinfo=timezone.utc)
        if now - locked_at < timedelta(minutes=ttl_minutes):
            return False
    row.locked_at = now
    row.locked_by = locked_by
    await session.commit()
    return True


async def release_lock(session: AsyncSession) -> None:
    result = await session.execute(
        select(MetaSyncLock).where(MetaSyncLock.lock_name == "meta_sync")
    )
    row = result.scalar_one_or_none()
    if row:
        row.locked_at = None
        row.locked_by = None
        await session.commit()


async def sync_meta(
    session: AsyncSession,
    settings: Settings,
    *,
    locked_by: str = "manual",
) -> MetaSnapshot:
    """Fetch magic.gg Standard lists and rebuild land stats. Fail-soft on errors."""
    if not await try_acquire_lock(session, locked_by):
        raise RuntimeError("Meta sync already running")

    running = MetaSnapshot(
        format_name="standard",
        source="magicgg",
        num_decks=0,
        lookback_days=settings.meta_lookback_days,
        status="running",
    )
    session.add(running)
    await session.commit()
    await session.refresh(running)

    try:
        texts = await fetch_standard_meta_decklists(settings)
        # Aggregate: color_key -> land_name -> (decks_present, copies)
        decks_by_key: Counter[str] = Counter()
        present: dict[str, Counter[str]] = defaultdict(Counter)
        copies: dict[str, Counter[str]] = defaultdict(Counter)
        global_decks = 0

        for text in texts:
            parsed = parse_decklist_text(text)
            main_lines = [
                (line.name.split("//")[0].strip(), line.quantity)
                for line in parsed.lines
                if line.board == "main"
            ]
            if not main_lines:
                continue
            identity = _guess_identity_from_lines(main_lines)
            keys = ["*"]
            if identity:
                keys.append(color_key_from_identity(identity))
            global_decks += 1
            for key in keys:
                decks_by_key[key] += 1
                for name, qty in main_lines:
                    present[key][name] += 1
                    copies[key][name] += qty

        # Prefer land-looking names: keep entries that are in priors OR look basic
        # OR will be intersected with catalog at query time. Store all for flexibility.
        await session.execute(
            delete(MetaLandStat).where(MetaLandStat.snapshot_id == running.id)
        )
        # Also clear older snapshots' stats to keep DB lean — keep last successful only
        old = await session.execute(
            select(MetaSnapshot).where(
                MetaSnapshot.status == "ok",
                MetaSnapshot.id != running.id,
            )
        )
        for snap in old.scalars().all():
            await session.execute(
                delete(MetaLandStat).where(MetaLandStat.snapshot_id == snap.id)
            )

        for key, land_counts in present.items():
            deck_n = max(decks_by_key.get(key, 0), 1)
            for land_name, decks_present in land_counts.items():
                total_copies = copies[key][land_name]
                session.add(
                    MetaLandStat(
                        snapshot_id=running.id,
                        land_name=land_name,
                        color_key=key,
                        decks_present=decks_present,
                        copies_total=total_copies,
                        avg_copies=round(total_copies / max(decks_present, 1), 2),
                        inclusion_rate=round(decks_present / deck_n, 4),
                    )
                )

        running.num_decks = global_decks
        running.status = "ok"
        running.error = None
        await session.commit()
        log.info(
            "meta_sync_ok",
            decks=global_decks,
            snapshot_id=running.id,
            source="magicgg",
        )
        return running
    except Exception as exc:  # noqa: BLE001
        from app.meta.spicerack import format_http_error

        if isinstance(exc, RuntimeError) and str(exc).strip():
            err_text = str(exc).strip()
        else:
            err_text = format_http_error(
                exc, host_hint=settings.magicgg_base_url or "magic.gg"
            )
        log.exception("meta_sync_failed", error=err_text)
        running.status = "failed"
        running.error = err_text[:500]
        await session.commit()
        raise RuntimeError(err_text) from exc
    finally:
        await release_lock(session)


async def latest_ok_snapshot(session: AsyncSession) -> MetaSnapshot | None:
    result = await session.execute(
        select(MetaSnapshot)
        .where(MetaSnapshot.status == "ok")
        .order_by(MetaSnapshot.fetched_at.desc())
    )
    return result.scalars().first()


async def land_rates_for_colors(
    session: AsyncSession,
    colors: list[str],
    *,
    land_whitelist: set[str] | None = None,
) -> dict[str, float]:
    """
    Return land_name -> inclusion_rate for best matching color_key.
    Optionally filter to whitelist (catalog land names).
    """
    snap = await latest_ok_snapshot(session)
    if snap is None:
        return _rates_from_priors_only(colors)

    key = color_key_from_identity(colors)
    rates: dict[str, float] = {}
    for candidate in color_key_fallbacks(key):
        result = await session.execute(
            select(MetaLandStat).where(
                MetaLandStat.snapshot_id == snap.id,
                MetaLandStat.color_key == candidate,
            )
        )
        rows = list(result.scalars().all())
        if not rows and candidate != "*":
            continue
        for row in rows:
            name = row.land_name
            if land_whitelist is not None:
                # Case-insensitive match against whitelist
                wl = {normalize_name(n): n for n in land_whitelist}
                canon = wl.get(normalize_name(name))
                if not canon:
                    continue
                name = canon
            # Prefer higher-specificity keys: don't overwrite better rates
            if name not in rates:
                rates[name] = float(row.inclusion_rate)
        if rates and candidate != "*":
            break

    # Blend curated priors as soft floor
    priors = load_staple_priors()
    color_set = set(colors)
    for name, prior in priors.items():
        if land_whitelist is not None:
            wl = {normalize_name(n): n for n in land_whitelist}
            canon = wl.get(normalize_name(name))
            if not canon:
                continue
            name = canon
        w = prior_weight(name, colors=color_set, archetype="unknown", priors=priors)
        if w <= 0:
            continue
        soft = min(0.35, w / 20.0)
        rates[name] = max(rates.get(name, 0.0), soft)

    return rates


def _rates_from_priors_only(colors: list[str]) -> dict[str, float]:
    priors = load_staple_priors()
    color_set = set(colors)
    rates: dict[str, float] = {}
    for name in priors:
        w = prior_weight(name, colors=color_set, archetype="unknown", priors=priors)
        if w > 0:
            rates[name] = min(0.35, w / 20.0)
    return rates


async def spell_rates_for_colors(
    session: AsyncSession,
    colors: list[str],
    *,
    spell_whitelist: set[str] | None = None,
    min_rate: float = 0.0,
) -> dict[str, float]:
    """
    Non-land card_name -> inclusion_rate from MetaLandStat (same table, all mainboard names).
    Prefer whitelist of legal nonland catalog names when provided.
    """
    snap = await latest_ok_snapshot(session)
    if snap is None:
        return {}

    key = color_key_from_identity(colors)
    rates: dict[str, float] = {}
    for candidate in color_key_fallbacks(key):
        result = await session.execute(
            select(MetaLandStat).where(
                MetaLandStat.snapshot_id == snap.id,
                MetaLandStat.color_key == candidate,
            )
        )
        rows = list(result.scalars().all())
        if not rows and candidate != "*":
            continue
        for row in rows:
            name = row.land_name
            rate = float(row.inclusion_rate)
            if rate < min_rate:
                continue
            if spell_whitelist is not None:
                wl = {normalize_name(n): n for n in spell_whitelist}
                canon = wl.get(normalize_name(name))
                if not canon:
                    continue
                name = canon
            if name not in rates:
                rates[name] = rate
        if rates and candidate != "*":
            break
    return rates


async def peer_staples(
    session: AsyncSession,
    colors: list[str],
    *,
    limit: int = 15,
    land_whitelist: set[str] | None = None,
) -> list[tuple[str, float]]:
    rates = await land_rates_for_colors(session, colors, land_whitelist=land_whitelist)
    return sorted(rates.items(), key=lambda t: (-t[1], t[0]))[:limit]


def needs_periodic_sync(snapshot: MetaSnapshot | None, interval_hours: int) -> bool:
    if snapshot is None:
        return True
    fetched = snapshot.fetched_at
    if fetched.tzinfo is None:
        fetched = fetched.replace(tzinfo=timezone.utc)
    return datetime.now(timezone.utc) - fetched >= timedelta(hours=interval_hours)


async def maybe_sync_meta_background(
    session_factory: async_sessionmaker[AsyncSession],
    settings: Settings,
) -> None:
    """Single-flight periodic sync; swallow errors."""
    try:
        async with session_factory() as session:
            snap = await latest_ok_snapshot(session)
            if not needs_periodic_sync(snap, settings.meta_sync_interval_hours):
                return
            await sync_meta(session, settings, locked_by="periodic")
    except Exception as exc:  # noqa: BLE001
        log.warning("periodic_meta_sync_skip", error=str(exc))
