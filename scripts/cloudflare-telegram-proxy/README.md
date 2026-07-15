# Cloudflare Worker: Telegram Bot API proxy for ManaCalc

Needed when the VPS cannot reach `api.telegram.org`. Aiogram calls this Worker; the Worker forwards to the official Bot API.

## Deploy (Wrangler)

```bash
cd scripts/cloudflare-telegram-proxy
export CLOUDFLARE_API_TOKEN=...   # Workers Edit permission
./deploy.sh
npx wrangler@3.114.1 secret put ALLOWED_TOKENS
# paste BOT_TOKEN (same as .env, no "bot" prefix)
```

Worker name: `manacalc-telegram-api`  
URL shape: `https://manacalc-telegram-api.<account>.workers.dev`

## Deploy (Dashboard, no Wrangler)

1. Cloudflare → Workers → Create → name `manacalc-telegram-api`
2. Edit code → paste entire [`worker.js`](worker.js) → Deploy
3. Settings → Variables → **Encrypt** `ALLOWED_TOKENS` = your `BOT_TOKEN`
4. Note the `*.workers.dev` URL

## Verify

```bash
./verify.sh "https://manacalc-telegram-api.<account>.workers.dev" "$BOT_TOKEN"
```

Expect `/health` → `status: ok` and `getMe` → `"ok": true`.

## Wire ManaCalc on the VPS

In `/opt/ManaCalc/.env` (never commit):

```env
TELEGRAM_API_BASE_URL=https://manacalc-telegram-api.<account>.workers.dev
TELEGRAM_BOT_PROXY=
```

No trailing slash. Then:

```bash
source .venv/bin/activate
python -m app.main
```

## Security

- Only tokens listed in `ALLOWED_TOKENS` are proxied
- Do not commit `.env` or Cloudflare secrets
- Do not reuse the waifu-bot Worker allowlist for this bot
