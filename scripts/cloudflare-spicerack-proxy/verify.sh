#!/usr/bin/env bash
# Verify Spicerack proxy Worker.
# Usage: ./verify.sh https://manacalc-spicerack.<account>.workers.dev [API_KEY]
set -euo pipefail

BASE="${1:?usage: ./verify.sh https://worker.workers.dev [API_KEY]}"
BASE="${BASE%/}"
API_KEY="${2:-}"
BODY=/tmp/manacalc_spicerack_verify.json

echo "== health =="
HEALTH_CODE=$(curl -sS -o /tmp/manacalc_spicerack_health.json -w "%{http_code}" --max-time 20 "${BASE}/health" || echo "000")
echo "HTTP ${HEALTH_CODE}"
cat /tmp/manacalc_spicerack_health.json 2>/dev/null || true
echo ""

if [[ "$HEALTH_CODE" != "200" ]]; then
  echo "VERDICT: Worker broken or wrong URL (health HTTP ${HEALTH_CODE})."
  echo "Fix SPICERACK_BASE_URL / redeploy worker. See README.md"
  exit 1
fi

echo "== export-decklists (7d, may be large) =="
HDR=(-H "Accept: application/json" -H "User-Agent: ManaCalcVerify/0.1")
if [[ -n "$API_KEY" ]]; then
  HDR+=(-H "X-API-Key: ${API_KEY}")
fi
CODE=$(curl -sS -o "$BODY" -w "%{http_code}" --max-time 90 \
  "${HDR[@]}" \
  "${BASE}/api/export-decklists/?event_format=STANDARD&num_days=7&decklist_as_text=true" || echo "000")
echo "HTTP ${CODE}"

python3 - "$CODE" "$BODY" <<'PY'
import json
import sys
from pathlib import Path

code = sys.argv[1]
path = Path(sys.argv[2])
raw = path.read_text(encoding="utf-8", errors="replace") if path.exists() else ""
preview = raw[:500]

try:
    data = json.loads(raw) if raw.strip() else None
except Exception as e:
    print("body not json:", e, preview[:200])
    data = None

if isinstance(data, list):
    print(f"ok: list len={len(data)}")
elif isinstance(data, dict):
    print("body keys:", list(data.keys())[:12])
    if data.get("error"):
        print("error:", data.get("error"))
        print("detail:", data.get("detail"))

origin_markers = (
    "upstream-timeout",
    "Failed to reach api.spicerack.gg",
    "could not reach api.spicerack.gg",
)
blob = (preview + " " + str(data)).lower()
is_origin_down = code in {"502", "522", "523", "524"} and any(
    m.lower() in blob for m in origin_markers
)

if code == "200" and isinstance(data, list):
    print("VERDICT: OK, sync_meta should work.")
    sys.exit(0)
if code == "200" and isinstance(data, dict) and not data.get("error"):
    print("VERDICT: OK (dict payload), sync_meta may work.")
    sys.exit(0)
if is_origin_down or (
    code in {"502", "522", "523", "524"}
    and ("spicerack" in blob or "upstream" in blob or "timeout" in blob)
):
    print(
        "VERDICT: Worker OK; Spicerack origin unreachable from Cloudflare.\n"
        "Do NOT redeploy worker. Retry later. /adjust uses staple priors."
    )
    sys.exit(2)
print(f"VERDICT: Unexpected export HTTP {code}. Check API key / Worker logs.")
sys.exit(1)
PY
