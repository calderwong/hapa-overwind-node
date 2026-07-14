#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
SOURCE="$ROOT/launchd/ai.hapa.overwind.plist"
TARGET="$HOME/Library/LaunchAgents/ai.hapa.overwind.plist"
RUNTIME_ROOT="$HOME/Library/Application Support/HapaOverwind/runtime"
DOMAIN="gui/$(id -u)"

mkdir -p "$(dirname "$TARGET")"
mkdir -p "$RUNTIME_ROOT"
ditto "$ROOT/hapa_overwind" "$RUNTIME_ROOT/hapa_overwind"
mkdir -p "$RUNTIME_ROOT/scripts"
install -m 0700 "$ROOT/scripts/backup_card_ledger.py" "$RUNTIME_ROOT/scripts/backup_card_ledger.py"
install -m 0644 "$SOURCE" "$TARGET"
launchctl bootout "$DOMAIN/ai.hapa.overwind" >/dev/null 2>&1 || true
launchctl bootstrap "$DOMAIN" "$TARGET"
launchctl kickstart -k "$DOMAIN/ai.hapa.overwind"
printf '%s\n' "Installed ai.hapa.overwind from $TARGET using runtime $RUNTIME_ROOT"
