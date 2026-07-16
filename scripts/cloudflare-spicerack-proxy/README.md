# Cloudflare Worker: Spicerack API proxy for ManaCalc

**DEPRECATED (May 2026):** Spicerack.gg shut down. Meta sync now uses
[`scripts/cloudflare-magicgg-proxy/`](../cloudflare-magicgg-proxy/) and `MAGICGG_BASE_URL`.
This Worker is kept only for historical reference.

## Deploy (Wrangler)

```bash
cd scripts/cloudflare-spicerack-proxy
export CLOUDFLARE_API_TOKEN=...   # Workers Edit permission
./deploy.sh
```

Worker name: `manacalc-spicerack`  
Deployed URL: `https://manacalc-spicerack.timurkhazarzhan.workers.dev`

## Deploy (Dashboard, no Wrangler)

1. Cloudflare → Workers → Create → name `manacalc-spicerack`
2. Edit code → paste entire [`worker.js`](worker.js) → Deploy
3. Note the `*.workers.dev` URL

## Wire ManaCalc on the VPS (manual, once)

In `/opt/ManaCalc/.env` (never commit):

```env
SPICERACK_BASE_URL=https://manacalc-spicerack.timurkhazarzhan.workers.dev
SPICERACK_API_KEY=...   # if Spicerack requires a key
```

No trailing slash. Then restart the bot:

```bash
pkill -f 'python -m app.main'
cd /opt/ManaCalc && nohup .venv/bin/python -m app.main >> data/bot.log 2>&1 &
```

## Status check (manual or Cursor)

```bash
./status-check.sh
# or: ./verify.sh "https://manacalc-spicerack.timurkhazarzhan.workers.dev" "$SPICERACK_API_KEY"
```

| Exit | Meaning |
|------|---------|
| 0 | Export OK — `/sync_meta` should work |
| 2 | Worker OK, Spicerack **origin** unreachable — do **not** redeploy Worker |
| 1 | Worker/URL broken or unexpected error |

## Troubleshooting

| health | export | Meaning | Action |
|--------|--------|---------|--------|
| ok | 200 + JSON list | All good | `/sync_meta` |
| ok | 502/522 + `upstream-timeout` | Worker OK; `api.spicerack.gg` down/blocked from CF | Wait; `/adjust` uses staple priors |
| fail / timeout | — | Wrong URL or Worker not deployed | Fix `SPICERACK_BASE_URL` / redeploy |

**Manual vs automated**

- **You (manual):** Cloudflare account/token, first deploy, `.env` secrets, decide to contact Spicerack support.
- **Cursor / scripts:** `status-check.sh` / `verify.sh` verdicts, bot error text, docs — not “fixing” Spicerack origin availability.

## Optional ACL

```bash
npx wrangler@3.114.1 secret put PROXY_TOKEN
```

If set, clients must send `X-ManaCalc-Proxy-Token` (extend the bot later if needed). Default: open proxy, same trust model as exposing only the workers.dev URL.

## Security

- Do not commit `.env` or Cloudflare secrets
- Prefer keeping the workers.dev URL private
