#!/usr/bin/env python3
"""amp-113: freshness SLO + lag telemetry across all mirror edges.

Queries hapa_second_brain_mirror_runs and hapa_agent_memory_mirror_runs,
computes per-edge staleness, and emits a freshness report to:
  - stdout (JSON)
  - Redis key overwind:freshness:v1 (hot, <1ms reads)
  - /Users/calderwong/Desktop/.Overwatch/ecosystem/FRESHNESS_SLO.json

SLOs (defaults, override via env):
  HAPA_SLO_TURN_MIRROR_SECONDS      (default 3600  = 1h)
  HAPA_SLO_AGENT_MEMORY_SECONDS     (default 300   = 5min)
Exit code 0 if all edges within SLO, 1 if any breach.
"""
import json
import os
import subprocess
import sys
import time
from datetime import datetime, timezone

sys.path.insert(0, '/Users/calderwong/Desktop/hapa-overwind-node')
from hapa_overwind import settings  # noqa: E402

SLO_TURN = int(os.environ.get('HAPA_SLO_TURN_MIRROR_SECONDS', '3600'))
SLO_AGENT = int(os.environ.get('HAPA_SLO_AGENT_MEMORY_SECONDS', '300'))
REDIS_CLI = str(settings.OVERWIND_REDIS_CLI) if hasattr(settings, 'OVERWIND_REDIS_CLI') else '/opt/homebrew/bin/redis-cli'
REPORT_PATH = '/Users/calderwong/Desktop/.Overwatch/ecosystem/FRESHNESS_SLO.json'


def q(sql):
    env = dict(os.environ, PGDATESTYLE='ISO, MDY')
    proc = subprocess.run(
        [str(settings.POSTGRES_PSQL), '-h', settings.POSTGRES_HOST, '-d', settings.POSTGRES_DB,
         '-t', '-A', '-F', '|', '-c', sql],
        text=True, capture_output=True, check=False, env=env,
    )
    if proc.returncode != 0:
        return None, proc.stderr.strip()[:200]
    return proc.stdout.strip(), None


def edge(name, table, slo):
    out, err = q(
        f"select status, finished_at::text, source_lag_seconds from {table} "
        "order by finished_at desc nulls last limit 1"
    )
    if err:
        return {'edge': name, 'status': 'query_error', 'error': err, 'within_slo': False}
    if not out:
        return {'edge': name, 'status': 'never_run', 'within_slo': False}
    status, finished_at, lag = (out.split('|') + ['', ''])[:3]
    lag_f = float(lag) if lag else None
    staleness = None
    if finished_at:
        try:
            dt = datetime.fromisoformat(finished_at.replace('Z', '+00:00'))
            if dt.tzinfo is None:
                # Postgres timestamptz rendered without offset by psql; assume local tz.
                dt = dt.astimezone()
            staleness = round((datetime.now(timezone.utc) - dt).total_seconds(), 1)
        except ValueError:
            pass
    # For incremental mirrors, source_lag_seconds is the real freshness signal:
    # staleness of the last run row only measures scheduler idleness, not data age.
    if lag_f is not None and staleness is not None:
        staleness = min(staleness, lag_f)
    if staleness is None and lag_f is not None:
        staleness = lag_f
    within = (staleness is not None and staleness <= slo and status == 'completed')
    return {
        'edge': name, 'status': status, 'last_run_at': finished_at,
        'staleness_seconds': staleness, 'source_lag_seconds': lag_f,
        'slo_seconds': slo, 'within_slo': within,
    }


def main():
    edges = [
        edge('turn-mirror', 'hapa_second_brain_mirror_runs', SLO_TURN),
        edge('agent-memory-mirror', 'hapa_agent_memory_mirror_runs', SLO_AGENT),
    ]
    breaches = [e for e in edges if not e['within_slo']]
    report = {
        'generated_at': datetime.now(timezone.utc).isoformat(timespec='seconds'),
        'ok': not breaches,
        'edges': edges,
        'breaches': [e['edge'] for e in breaches],
    }

    # Hot publish to Redis
    try:
        subprocess.run(
            [REDIS_CLI, 'SET', 'overwind:freshness:v1', json.dumps(report, separators=(',', ':'))],
            capture_output=True, check=False,
        )
    except FileNotFoundError:
        pass

    with open(REPORT_PATH, 'w') as f:
        json.dump(report, f, indent=2)

    print(json.dumps(report, indent=2))
    sys.exit(0 if report['ok'] else 1)


if __name__ == '__main__':
    main()
