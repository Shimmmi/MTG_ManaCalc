#!/usr/bin/env bash
# Deploy ManaCalc Spicerack API proxy Worker.
# Requires: CLOUDFLARE_API_TOKEN (Workers Edit) or prior `npx wrangler login`.
set -euo pipefail

cd "$(dirname "$0")"

if [[ -z "${CLOUDFLARE_API_TOKEN:-}" ]]; then
  if ! npx wrangler@3.114.1 whoami &>/dev/null; then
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
    echo "  1. Workers → Create → name manacalc-spicerack"
    echo "  2. Edit code → paste entire worker.js"
    echo "  3. Deploy"
    echo "  4. ./verify.sh https://manacalc-spicerack.<account>.workers.dev"
    exit 1
  fi
fi

npx wrangler@3.114.1 deploy
echo ""
echo "Optional shared secret (once):"
echo "  npx wrangler@3.114.1 secret put PROXY_TOKEN"
echo ""
echo "Then verify and set on VPS:"
echo "  ./verify.sh https://manacalc-spicerack.<account>.workers.dev"
echo "  SPICERACK_BASE_URL=https://manacalc-spicerack.<account>.workers.dev"
