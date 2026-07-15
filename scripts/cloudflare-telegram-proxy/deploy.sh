#!/usr/bin/env bash
# Deploy ManaCalc Telegram API proxy Worker.
# Requires: CLOUDFLARE_API_TOKEN (Workers Edit) or prior `npx wrangler login`.
set -euo pipefail

cd "$(dirname "$0")"

if [[ -z "${CLOUDFLARE_API_TOKEN:-}" ]]; then
  if ! npx wrangler whoami &>/dev/null; then
    echo "CLOUDFLARE_API_TOKEN is not set and wrangler is not logged in."
    echo ""
    echo "Option A — API token:"
    echo "  export CLOUDFLARE_API_TOKEN=..."
    echo "  ./deploy.sh"
    echo ""
    echo "Option B — interactive login:"
    echo "  npx wrangler login"
    echo "  ./deploy.sh"
    echo ""
    echo "Option C — Cloudflare Dashboard:"
    echo "  1. Workers → Create → name manacalc-telegram-api"
    echo "  2. Edit code → paste entire worker.js"
    echo "  3. Settings → Variables → Encrypt ALLOWED_TOKENS = your BOT_TOKEN"
    echo "  4. Deploy"
    echo "  5. ./verify.sh https://manacalc-telegram-api.<account>.workers.dev \"\$BOT_TOKEN\""
    exit 1
  fi
fi

npx wrangler@3.114.1 deploy
echo ""
echo "Set secret (once), value = BOT_TOKEN without 'bot' prefix:"
echo "  npx wrangler@3.114.1 secret put ALLOWED_TOKENS"
echo ""
echo "Then verify:"
echo "  ./verify.sh https://manacalc-telegram-api.<account>.workers.dev \"\$BOT_TOKEN\""
