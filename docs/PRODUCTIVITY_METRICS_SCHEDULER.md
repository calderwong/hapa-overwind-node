# Productivity Metrics Refresh Scheduler

Status: schedulable bridge, 2026-06-30.

## Command

The bridge command refreshes direct source adapters into Overwind/Postgres,
records watermarks/freshness rows, relays committed metric outbox events to
Redis, and writes scheduler telemetry under
`~/.hapa-overwind/metrics-refresh-runs/`.

```bash
cd /Users/calderwong/Desktop/hapa-overwind-node
python3 -m hapa_overwind metrics-refresh
```

Convenience wrapper:

```bash
/Users/calderwong/Desktop/hapa-overwind-node/scripts/refresh_productivity_metrics.sh
```

Useful options:

```bash
python3 -m hapa_overwind metrics-refresh --skip-build
python3 -m hapa_overwind metrics-refresh --dashboard-root /path/to/hapa-productivity-metrics-dashboard
```

## Launchd Template

Do not install this without operator approval. To run daily at 03:15 local time,
create `~/Library/LaunchAgents/com.hapa.overwind.productivity-metrics-refresh.plist`
from this template and load it with `launchctl bootstrap gui/$UID ...`.

```xml
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN"
  "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key>
  <string>com.hapa.overwind.productivity-metrics-refresh</string>
  <key>ProgramArguments</key>
  <array>
    <string>/Users/calderwong/Desktop/hapa-overwind-node/scripts/refresh_productivity_metrics.sh</string>
  </array>
  <key>StartCalendarInterval</key>
  <dict>
    <key>Hour</key>
    <integer>3</integer>
    <key>Minute</key>
    <integer>15</integer>
  </dict>
  <key>StandardOutPath</key>
  <string>/Users/calderwong/.hapa-overwind/metrics-refresh-runs/launchd.stdout.log</string>
  <key>StandardErrorPath</key>
  <string>/Users/calderwong/.hapa-overwind/metrics-refresh-runs/launchd.stderr.log</string>
</dict>
</plist>
```

## Evidence

Each run writes:

- `~/.hapa-overwind/metrics-refresh-runs/<run_id>.json`
- `~/.hapa-overwind/metrics-refresh-runs/latest.json`
- Postgres `hapa_metric_watermarks`
- Postgres `hapa_metric_freshness`
- Postgres `hapa_metric_reconciliation_runs`
- Postgres `hapa_metric_file_roots` and `hapa_metric_file_index`
- Postgres `hapa_metric_exports`
- Redis `hapa:metrics:latest:<metric_id>` hot packets with 900-second TTLs
- Redis `hapa:metrics:stream` capped near 10,000 events with a seven-day TTL
- Redis `hapa:metrics:refresh` notifications and `hapa:metrics:deadletter`

## Real-Time Target

The scheduler is the bridge, not the end state. All 34 dashboard metrics have
direct Overwind owners, including durable Hapa Turn reconciliation and the
Postgres file index, and each successful refresh now publishes bounded Redis
packets after Postgres commit. The next step is replacing full-replacement reads
with append logs, filesystem events, or CDC-style change sets so the same relay
can run at source-event latency. Postgres remains the durable ledger throughout.
