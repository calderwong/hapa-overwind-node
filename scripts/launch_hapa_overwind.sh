#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"
PORT="${HAPA_OVERWIND_PORT:-8788}"
HOST="${HAPA_OVERWIND_HOST:-127.0.0.1}"
TOKEN_FILE="${HAPA_OVERWIND_TOKEN_FILE:-$HOME/.hapa-overwind/.node_token}"
if [[ -z "${HAPA_OVERWIND_TOKEN:-}" ]]; then
  mkdir -p "$(dirname "$TOKEN_FILE")"
  if [[ ! -s "$TOKEN_FILE" ]]; then
    umask 077
    python3 -c 'import secrets; print(secrets.token_urlsafe(32))' > "$TOKEN_FILE"
  fi
  chmod 600 "$TOKEN_FILE"
  export HAPA_OVERWIND_TOKEN="$(<"$TOKEN_FILE")"
fi
export HAPA_OVERWIND_TOKEN_FILE="$TOKEN_FILE"
if [[ "${1:-}" == "--doctor" ]]; then
  python3 -m hapa_overwind health
  python3 -m hapa_overwind readiness
  python3 -m hapa_overwind capabilities
  exit 0
fi
exec python3 -m hapa_overwind serve --host "$HOST" --port "$PORT"
