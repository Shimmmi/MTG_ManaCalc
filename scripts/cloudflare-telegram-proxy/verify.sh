#!/usr/bin/env bash
# Usage: ./verify.sh <TELEGRAM_API_BASE_URL> <BOT_TOKEN>
set -euo pipefail

BASE="${1:-}"
TOKEN="${2:-}"

if [[ -z "$BASE" || -z "$TOKEN" ]]; then
  echo "Usage: $0 <TELEGRAM_API_BASE_URL> <BOT_TOKEN>"
  exit 1
fi

BASE="${BASE%/}"

echo "== health =="
health="$(curl -sS --connect-timeout 15 --max-time 30 "$BASE/health")"
echo "$health"
echo "$health" | grep -q '"status":"ok"' || echo "$health" | grep -q '"status": "ok"'

echo ""
echo "== getMe =="
# Do not echo full URL with token
resp="$(curl -sS --connect-timeout 15 --max-time 30 "$BASE/bot${TOKEN}/getMe")"
echo "$resp" | head -c 400
echo ""
echo "$resp" | grep -q '"ok":true\|"ok": true'

echo ""
echo "OK: proxy reaches Telegram Bot API"
