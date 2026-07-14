#!/usr/bin/env python3
"""Verify the live .hapaCatalog append-only origin and its durable ledger acknowledgement."""
from __future__ import annotations
import hashlib, json, os, sqlite3, subprocess
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from hapa_overwind.card_ledger import psql  # noqa: E402
CATALOG = Path('/Users/calderwong/Desktop/hapa-catalog-node')
SOURCE_DB = Path.home() / 'Library/Application Support/HapaCatalog/data/hapa-catalog.db'
ORIGIN_DB = Path.home() / 'Library/Application Support/HapaCatalog/data/overwind-card-origin.sqlite3'

def psql_json(sql: str):
    proc = psql(sql)
    if proc.returncode != 0:
        raise RuntimeError(proc.stderr or proc.stdout)
    return json.loads(next(line for line in proc.stdout.splitlines() if line.strip()))

def main() -> int:
    if not SOURCE_DB.exists() or not ORIGIN_DB.exists():
        raise RuntimeError('live .hapaCatalog source or Overwind origin database is missing')
    repeat = subprocess.run([
        'node', 'scripts/sync-overwind-card-origin.mjs'
    ], cwd=CATALOG, env={**os.environ, 'NODE_NO_WARNINGS':'1'}, text=True, capture_output=True, check=False, timeout=60)
    if repeat.returncode != 0:
        raise RuntimeError(f'repeat reconciliation failed: {repeat.stderr or repeat.stdout}')
    repeat_report = json.loads(repeat.stdout)
    con = sqlite3.connect(ORIGIN_DB); con.row_factory = sqlite3.Row
    scalar = lambda sql: con.execute(sql).fetchone()[0]
    local_pairs = con.execute('SELECT origin_sequence,event_id,event_digest FROM card_events ORDER BY origin_sequence').fetchall()
    local_digest = hashlib.sha256('\n'.join(f"{r['event_id']}:{r['event_digest']}" for r in local_pairs).encode()).hexdigest()
    ledger = psql_json("""SELECT json_build_object(
      'events',count(*),'heads',(SELECT count(*) FROM hapa_card_heads WHERE origin_node='hapa-catalog-node'),
      'max_sequence',max(origin_sequence),'pairs',json_agg(json_build_array(event_id,event_digest) ORDER BY origin_sequence),
      'receipts',(SELECT count(*) FROM hapa_card_receipts WHERE origin_node='hapa-catalog-node'))
      FROM hapa_card_events WHERE origin_node='hapa-catalog-node';""")
    ledger_pairs = ledger.pop('pairs')
    ledger['digest'] = hashlib.sha256('\n'.join(f'{event_id}:{digest}' for event_id,digest in ledger_pairs).encode()).hexdigest()
    report = {
      'ok': True,
      'products': scalar("SELECT count(*) FROM card_heads WHERE card_kind='catalog_commerce_product'"),
      'governance_cards': scalar("SELECT count(*) FROM card_heads WHERE card_kind LIKE 'catalog_governance_%'"),
      'events': scalar('SELECT count(*) FROM card_events'),
      'acknowledged': scalar("SELECT count(*) FROM card_outbox WHERE state='acknowledged' AND overwind_cursor IS NOT NULL"),
      'pending': scalar("SELECT count(*) FROM card_outbox WHERE state='pending'"),
      'quarantined': scalar('SELECT count(*) FROM reconciliation_quarantine WHERE resolved_at IS NULL'),
      'revision_facets': scalar('SELECT count(*) FROM card_revision_facets'),
      'relationship_history': scalar('SELECT count(*) FROM relationship_history'),
      'source_snapshot_history': scalar('SELECT count(*) FROM source_snapshot_history'),
      'repeat_created': repeat_report['reconcile']['created'],
      'repeat_revised': repeat_report['reconcile']['revised'],
      'repeat_unchanged': repeat_report['reconcile']['unchanged'],
      'repeat_replicated': repeat_report['health']['replicated'],
      'qualified_identity_collision_free': scalar('SELECT count(*) FROM card_heads') == scalar('SELECT count(DISTINCT card_id) FROM card_heads'),
      'ledger': ledger,
      'ledger_digest_matches_origin': ledger['digest'] == local_digest,
    }
    con.close()
    expected = report['products'] == 2021 and report['governance_cards'] == 11 and report['events'] == 2032
    durable = report['acknowledged'] == 2032 and report['pending'] == 0 and ledger['events'] == ledger['heads'] == ledger['receipts'] == ledger['max_sequence'] == 2032
    immutable = report['revision_facets'] == 2032 and report['relationship_history'] > 0 and report['source_snapshot_history'] > 0
    idempotent = report['repeat_created'] == report['repeat_revised'] == 0 and report['repeat_unchanged'] == 2032 and report['repeat_replicated']
    report['ok'] = expected and durable and immutable and idempotent and report['quarantined'] == 0 and report['qualified_identity_collision_free'] and report['ledger_digest_matches_origin']
    print(json.dumps(report, indent=2))
    return 0 if report['ok'] else 1

if __name__ == '__main__': raise SystemExit(main())
