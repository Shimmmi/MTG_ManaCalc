# Cloudflare Worker: magic.gg proxy for ManaCalc

Spicerack shut down (May 2026). Meta sync uses **magic.gg** decklists.
The VPS often cannot reach `magic.gg` directly — this Worker forwards requests.

## Deploy

```bash
# Preferred: Cloudflare API (same account as telegram/spicerack workers)
# or: export CLOUDFLARE_API_TOKEN=... && ./deploy.sh
```

Worker: `manacalc-magicgg`  
URL: `https://manacalc-magicgg.timurkhazarzhan.workers.dev`

## Wire bot

```env
MAGICGG_BASE_URL=https://manacalc-magicgg.timurkhazarzhan.workers.dev
META_MAGICGG_RANKED_WEEKS=4
META_MAGICGG_PAPER_PAGES=3
```

Restart bot, then `/sync_meta`.

## Status

```bash
./status-check.sh
```

| Exit | Meaning |
|------|---------|
| 0 | Proxy + index + sample `<deck-list>` OK |
| 1 | Worker/URL broken |
| 2 | Proxy up but magic.gg content missing / error |
