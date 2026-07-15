#!/usr/bin/env bash
# Optional cron helper: sync Standard land catalog
set -euo pipefail
cd "$(dirname "$0")/.."
python - <<'PY'
import asyncio
from app.config import get_settings
from app.db import create_engine, create_session_factory, init_db
from app.catalog import LandCatalogService
from app.scryfall import ScryfallClient

async def main():
    settings = get_settings()
    engine = create_engine(settings)
    await init_db(engine)
    sf = create_session_factory(engine)
    async with ScryfallClient(
        settings.scryfall_user_agent,
        settings.scryfall_min_interval_ms,
        settings.scryfall_base_url,
    ) as scryfall:
        async with sf() as session:
            n = await LandCatalogService(session, scryfall).sync_standard_lands()
            print(f"synced {n} lands")
    await engine.dispose()

asyncio.run(main())
PY
