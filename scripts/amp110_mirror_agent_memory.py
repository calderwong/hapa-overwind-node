#!/usr/bin/env python3
"""amp-110: mirror SB agent-memory surfaces into Overwind Postgres.

Reads the SB SQLite origin read-only, upserts into hapa_agent_profiles /
hapa_agent_runs / hapa_information_actors / hapa_actor_memory_states /
hapa_calder_twin_memory_events using the same COPY+staging upsert pattern
as the existing content mirror. Idempotent; safe to re-run.
"""
import csv
import io
import json
import sqlite3
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, '/Users/calderwong/Desktop/hapa-overwind-node')
from hapa_overwind import settings  # noqa: E402

SB_DB = Path('/Users/calderwong/Documents/Codex/2026-05-25/can-you-grab-my-1-amazon/hapa_second_brain/hapa_second_brain.db')


def sb_rows(sql: str):
    con = sqlite3.connect(f'file:{SB_DB}?mode=ro', uri=True)
    con.row_factory = sqlite3.Row
    try:
        cur = con.execute(sql)
        cols = [d[0] for d in cur.description]
        for row in cur.fetchall():
            yield {c: row[c] for c in cols}
    finally:
        con.close()


def csv_rows(cols, rows):
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator='\n', quoting=csv.QUOTE_ALL)
    writer.writerow(cols)
    writer.writerows(rows)
    return buf.getvalue()


def copy_upsert(table, cols, rows):
    staged = f"{table}_amp110_stage"
    col_sql = ", ".join(cols)
    update_sql = ", ".join(f"{c}=EXCLUDED.{c}" for c in cols if c != cols[0])
    script = (
        "BEGIN;\n"
        f"CREATE TEMP TABLE {staged} (LIKE {table} INCLUDING DEFAULTS);\n"
        f"COPY {staged} ({col_sql}) FROM STDIN WITH (FORMAT csv, HEADER true);\n"
        f"INSERT INTO {table} ({col_sql})\n"
        f"SELECT {col_sql} FROM {staged}\n"
        f"ON CONFLICT ({cols[0]}) DO UPDATE SET {update_sql};\n"
        "COMMIT;\n"
    )
    proc = subprocess.run(
        [str(settings.POSTGRES_PSQL), '-h', settings.POSTGRES_HOST, '-d', settings.POSTGRES_DB,
         '-v', 'ON_ERROR_STOP=1', '-q',
         '-c', "BEGIN;",
         '-c', f"CREATE TEMP TABLE {staged} (LIKE {table} INCLUDING DEFAULTS);",
         '-c', f"COPY {staged} ({col_sql}) FROM STDIN WITH (FORMAT csv, HEADER true);",
         '-c', f"INSERT INTO {table} ({col_sql})\nSELECT {col_sql} FROM {staged}\nON CONFLICT ({cols[0]}) DO UPDATE SET {update_sql};",
         '-c', "COMMIT;"],
        input=csv_rows(cols, rows),
        text=True, capture_output=True, check=False,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"{table}: {proc.stderr.strip()[:400]}")
    return len(rows)


def norm(v):
    return '' if v is None else v


def main():
    t0 = time.time()
    counts = {}

    cols = ['agent_id', 'label', 'label_norm', 'agent_kind', 'status', 'owner_actor_id',
            'actor_id', 'primary_harness_id', 'provider', 'model_profile', 'description',
            'role_summary', 'memory_policy_json', 'capabilities_json', 'skill_refs_json',
            'config_refs_json', 'profile_links_json', 'evidence_json', 'score',
            'local_skill_count', 'master_skill_count', 'harness_count', 'created_at', 'updated_at']
    rows = [tuple(norm(r[c]) for c in cols) for r in sb_rows('select * from agent_profiles')]
    counts['hapa_agent_profiles'] = copy_upsert('hapa_agent_profiles', cols, rows)

    cols = ['run_id', 'agent_name', 'task', 'status', 'started_at', 'finished_at', 'metadata_json']
    rows = [tuple(norm(r[c]) for c in cols) for r in sb_rows('select * from agent_runs')]
    counts['hapa_agent_runs'] = copy_upsert('hapa_agent_runs', cols, rows)

    cols = ['actor_id', 'display_name', 'display_norm', 'actor_type', 'owner_actor_id',
            'aliases_json', 'description', 'metadata_json', 'created_at', 'updated_at']
    rows = [tuple(norm(r[c]) for c in cols) for r in sb_rows('select * from information_actors')]
    counts['hapa_information_actors'] = copy_upsert('hapa_information_actors', cols, rows)

    cols = ['memory_id', 'actor_id', 'target_type', 'target_id', 'encountered_at',
            'last_seen_at', 'memory_state', 'residency', 'consumed_via', 'run_id',
            'confidence', 'notes', 'metadata_json', 'created_at', 'updated_at']
    rows = [tuple(norm(r[c]) for c in cols) for r in sb_rows('select * from actor_memory_states')]
    counts['hapa_actor_memory_states'] = copy_upsert('hapa_actor_memory_states', cols, rows)

    cols = ['event_id', 'partition_id', 'agent_id', 'thread_id', 'message_id', 'event_type',
            'memory_type', 'title', 'body_md', 'tags_json', 'source_refs_json', 'confidence',
            'truth_status', 'privacy', 'created_at']
    rows = [tuple(norm(r[c]) for c in cols) for r in sb_rows('select * from calder_twin_memory_events')]
    counts['hapa_calder_twin_memory_events'] = copy_upsert('hapa_calder_twin_memory_events', cols, rows)

    print(json.dumps({'ok': True, 'counts': counts, 'seconds': round(time.time() - t0, 1)}, indent=2))


if __name__ == '__main__':
    main()
