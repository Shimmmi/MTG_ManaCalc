#!/usr/bin/env bash
# Status check for magic.gg proxy + meta readiness.
# Usage: ./status-check.sh [BASE_URL]
# Exit: 0 ok, 1 worker broken, 2 origin/proxy error
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
ENV_FILE="${ROOT}/.env"
BASE="${1:-}"
if [[ -z "$BASE" && -f "$ENV_FILE" ]]; then
  BASE=$(grep -E '^MAGICGG_BASE_URL=' "$ENV_FILE" | head -1 | cut -d= -f2- | tr -d '"' | tr -d "'")
fi
BASE="${BASE:?Set MAGICGG_BASE_URL or pass BASE_URL}"
BASE="${BASE%/}"

echo "== health =="
HCODE=$(curl -sS -o /tmp/manacalc_magicgg_health.json -w "%{http_code}" --max-time 20 "${BASE}/health" || echo "000")
echo "HTTP ${HCODE}"
cat /tmp/manacalc_magicgg_health.json 2>/dev/null || true
echo ""
if [[ "$HCODE" != "200" ]]; then
  echo "VERDICT: Worker broken or wrong MAGICGG_BASE_URL."
  exit 1
fi

echo "== decklists index =="
ICODE=$(curl -sS -o /tmp/manacalc_magicgg_index.html -w "%{http_code}" --max-time 60 \
  -A "ManaCalcBot/0.1" "${BASE}/decklists" || echo "000")
echo "HTTP ${ICODE} bytes=$(wc -c </tmp/manacalc_magicgg_index.html 2>/dev/null || echo 0)"
if [[ "$ICODE" != "200" ]]; then
  echo "VERDICT: Cannot fetch /decklists via proxy (HTTP ${ICODE})."
  exit 2
fi
if ! grep -q 'traditional-standard-ranked-decklists' /tmp/manacalc_magicgg_index.html; then
  echo "VERDICT: Index HTML missing ranked Standard links."
  exit 2
fi

echo "== sample ranked page =="
SLUG=$(python3 - <<'PY'
import re
from pathlib import Path
t=Path('/tmp/manacalc_magicgg_index.html').read_text(encoding='utf-8', errors='replace')
m=re.search(r'href="(/decklists/traditional-standard-ranked-decklists-[^"]+)"', t)
print(m.group(1) if m else '')
PY
)
if [[ -z "$SLUG" ]]; then
  echo "VERDICT: No ranked slug parsed."
  exit 2
fi
PCODE=$(curl -sS -o /tmp/manacalc_magicgg_page.html -w "%{http_code}" --max-time 60 \
  -A "ManaCalcBot/0.1" "${BASE}${SLUG}" || echo "000")
echo "HTTP ${PCODE} slug=${SLUG}"
if [[ "$PCODE" != "200" ]] || ! grep -q '<deck-list' /tmp/manacalc_magicgg_page.html; then
  echo "VERDICT: Ranked page missing <deck-list> blocks."
  exit 2
fi

echo "VERDICT: OK — magic.gg proxy ready; /sync_meta should work."
exit 0
