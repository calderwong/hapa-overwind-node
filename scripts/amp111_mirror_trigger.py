#!/usr/bin/env python3
"""amp-111: write-triggered mirror trigger for the SB agent-memory edge.

Watches the SB SQLite origin (WAL/DB mtime). When a write lands, runs the
amp-110 mirror and records the run in hapa_agent_memory_mirror_runs so
freshness telemetry (amp-113) can track this edge. Replaces the 4.5-day
batch lag with sub-minute propagation.

Usage:
  python3 amp111_mirror_trigger.py            # watch loop (foreground)
  python3 amp111_mirror_trigger.py --once     # single check + mirror if dirty
"""
import argparse
import json
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, '/Users/calderwong/Desktop/hapa-overwind-node')
from hapa_overwind import settings  # noqa: E402

SB_DB = Path('/Users/calderwong/Documents/Codex/2026-05-25/can-you-grab-my-1-amazon/hapa_second_brain/hapa_second_brain.db')
MIRROR_SCRIPT = Path('/Users/calderwong/Desktop/hapa-overwind-node/scripts/amp110_mirror_agent_memory.py')
POLL_SECONDS = 20


def now_iso():
    return datetime.now(timezone.utc).isoformat(timespec='seconds')


def source_stamp():
    """Max mtime across db + wal — any write bumps one of them."""
    stamps = []
    for suffix in ('', '-wal', '-shm'):
        p = Path(str(SB_DB) + suffix)
        if p.exists():
            stamps.append(p.stat().st_mtime)
    return max(stamps) if stamps else 0.0


def record_run(run_id, status, started_at, finished_at, duration, counts, error=''):
    counts_json = json.dumps(counts, separators=(',', ':'))
    err_json = json.dumps({'error': error[:500]} if error else {}, separators=(',', ':'))
    lag = round(time.time() - source_stamp(), 1)
    sql = (
        "INSERT INTO hapa_agent_memory_mirror_runs "
        "(run_id, db_path, source_hash, status, started_at, finished_at, duration_seconds, "
        "latest_source_at, source_lag_seconds, counts_json, error_json) "
        f"VALUES ('{run_id}', '{SB_DB}', '', '{status}', '{started_at}', '{finished_at}', "
        f"{duration}, '{datetime.fromtimestamp(source_stamp(), timezone.utc).isoformat(timespec='seconds')}', "
        f"{lag}, '{counts_json}', '{err_json}') "
        "ON CONFLICT (run_id) DO UPDATE SET status=EXCLUDED.status, finished_at=EXCLUDED.finished_at, "
        "duration_seconds=EXCLUDED.duration_seconds, source_lag_seconds=EXCLUDED.source_lag_seconds, "
        "counts_json=EXCLUDED.counts_json, error_json=EXCLUDED.error_json;"
    )
    proc = subprocess.run(
        [str(settings.POSTGRES_PSQL), '-h', settings.POSTGRES_HOST, '-d', settings.POSTGRES_DB,
         '-v', 'ON_ERROR_STOP=1', '-q', '-c', sql],
        text=True, capture_output=True, check=False,
    )
    return proc.returncode == 0, proc.stderr[:200]


def run_mirror(stamp):
    started = now_iso()
    t0 = time.time()
    proc = subprocess.run([sys.executable, str(MIRROR_SCRIPT)], text=True, capture_output=True, check=False)
    duration = round(time.time() - t0, 2)
    finished = now_iso()
    run_id = f"ammm-{int(stamp)}"
    if proc.returncode == 0:
        try:
            counts = json.loads(proc.stdout).get('counts', {})
        except json.JSONDecodeError:
            counts = {}
        ok, err = record_run(run_id, 'completed', started, finished, duration, counts)
        return {'ok': ok, 'run_id': run_id, 'counts': counts, 'duration': duration, 'stderr': err}
    ok, err = record_run(run_id, 'failed', started, finished, duration, {}, error=proc.stderr)
    return {'ok': False, 'run_id': run_id, 'error': proc.stderr[:300]}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--once', action='store_true', help='single dirty-check then exit')
    args = ap.parse_args()

    state_file = Path.home() / '.hermes' / 'profiles' / 'conviction' / 'state' / 'amp111_last_stamp.txt'
    state_file.parent.mkdir(parents=True, exist_ok=True)

    def last_stamp():
        try:
            return float(state_file.read_text().strip())
        except (FileNotFoundError, ValueError):
            return 0.0

    while True:
        stamp = source_stamp()
        if stamp > last_stamp():
            result = run_mirror(stamp)
            print(json.dumps({'event': 'mirror', 'trigger_stamp': stamp, **result}, default=str), flush=True)
            if result['ok']:
                state_file.write_text(str(stamp))
        if args.once:
            if stamp <= last_stamp():
                print(json.dumps({'event': 'clean', 'stamp': stamp}), flush=True)
            return
        time.sleep(POLL_SECONDS)


if __name__ == '__main__':
    main()
