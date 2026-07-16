#!/usr/bin/env bash
# Deploy ManaCalc magic.gg proxy Worker.
set -euo pipefail
cd "$(dirname "$0")"
if [[ -z "${CLOUDFLARE_API_TOKEN:-}" ]]; then
  echo "Set CLOUDFLARE_API_TOKEN or deploy via Cloudflare API (see README)."
  exit 1
fi
npx wrangler@3.114.1 deploy
echo "Then: MAGICGG_BASE_URL=https://manacalc-magicgg.<account>.workers.dev"
