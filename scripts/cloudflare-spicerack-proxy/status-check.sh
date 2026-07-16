#!/usr/bin/env bash
# One-shot Spicerack proxy status for humans and Cursor agents.
# Usage:
#   ./status-check.sh [BASE_URL] [API_KEY]
# If BASE_URL omitted, reads SPICERACK_BASE_URL from /opt/ManaCalc/.env
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
ENV_FILE="${ROOT}/.env"

BASE="${1:-}"
API_KEY="${2:-}"

if [[ -z "$BASE" && -f "$ENV_FILE" ]]; then
  BASE=$(grep -E '^SPICERACK_BASE_URL=' "$ENV_FILE" | head -1 | cut -d= -f2- | tr -d '"' | tr -d "'")
fi
if [[ -z "$API_KEY" && -f "$ENV_FILE" ]]; then
  API_KEY=$(grep -E '^SPICERACK_API_KEY=' "$ENV_FILE" | head -1 | cut -d= -f2- | tr -d '"' | tr -d "'" || true)
fi

BASE="${BASE:?Set SPICERACK_BASE_URL or pass BASE_URL as arg}"
BASE="${BASE%/}"

cd "$(dirname "$0")"
exec ./verify.sh "$BASE" "$API_KEY"
