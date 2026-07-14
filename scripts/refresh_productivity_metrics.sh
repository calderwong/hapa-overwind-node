#!/usr/bin/env bash
set -euo pipefail

cd /Users/calderwong/Desktop/hapa-overwind-node
report_tmp="$(mktemp -t hapa-overwind-metrics-refresh.XXXXXX)"
trap 'rm -f "$report_tmp"' EXIT

set +e
python3 -m hapa_overwind metrics-refresh "$@" >"$report_tmp"
refresh_status=$?
set -e

cat "$report_tmp"
node scripts/publish_metrics_board_telemetry.mjs "$report_tmp" "$refresh_status" || \
  printf '%s\n' 'warning: metrics board telemetry publication failed' >&2
exit "$refresh_status"
