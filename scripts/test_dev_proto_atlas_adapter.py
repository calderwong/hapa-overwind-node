#!/usr/bin/env python3
"""Cross-runtime Dev Proto/Atlas event validation and Postgres replay proof."""
from __future__ import annotations
import json, os, shutil, subprocess, sys
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]; sys.path.insert(0,str(ROOT))
from hapa_overwind import settings  # noqa:E402
from hapa_overwind.card_events import validate_card_event  # noqa:E402
from hapa_overwind.card_ledger import append_card_event, apply_card_ledger_schema, psql  # noqa:E402

DEV=Path('/Users/calderwong/Desktop/hapa-dev-proto')
NODE=shutil.which('node'); PG_BIN=settings.POSTGRES_PSQL.parent
def dbcmd(name,db): return subprocess.run([str(PG_BIN/name),'-h',settings.POSTGRES_HOST,db],text=True,capture_output=True)
def scalar(sql,db):
 p=psql(sql,database=db); assert p.returncode==0,p.stderr; return next((x.strip() for x in p.stdout.splitlines() if x.strip()),'')
def main():
 if not NODE: raise AssertionError('Node.js is required for the Dev Proto adapter fixture')
 env=dict(os.environ); env.pop('ELECTRON_RUN_AS_NODE',None)
 proc=subprocess.run([NODE,str(DEV/'scripts/dev-proto-overwind-fixtures.mjs')],cwd=DEV,env=env,text=True,capture_output=True)
 if proc.returncode: raise AssertionError(proc.stderr)
 packet=json.loads(proc.stdout.strip().splitlines()[-1]); events=packet['events']; db=f'hapa_overwind_dev_proto_test_{os.getpid()}'
 assert dbcmd('createdb',db).returncode==0
 try:
  apply_card_ledger_schema(database=db)
  for event in events: validate_card_event(event); append_card_event(event,database=db)
  before=scalar("SELECT md5(string_agg(event_json::text,'|' ORDER BY ledger_position)) FROM hapa_card_events;",db)
  replay=psql('SELECT hapa_rebuild_card_projections()::text;',database=db); assert replay.returncode==0,replay.stderr
  after=scalar("SELECT md5(string_agg(event_json::text,'|' ORDER BY ledger_position)) FROM hapa_card_events;",db)
  created=events[0]['payload']['card']; native=created['provenance']['native']
  report={'ok':True,'events':len(events),'event_types':[e['event_type'] for e in events],
   'dev_proto_card_id':created['card_id'],'masterCardId':native['masterCardId'],'stableKey':native['stableKey'],
   'stableKeyDigest':native['stableKeyDigest'],'core_key_absent_supported':native['coreKey'] is None,
   'production_lineage_preserved':native['productionLineage']=={'runId':'run-roundtrip','promptId':'prompt-roundtrip'},
   'atlas_source_schema':events[-1]['payload']['card']['provenance']['source_schema'],
   'ledger_events':int(scalar('SELECT count(*) FROM hapa_card_events;',db)),
   'receipts':int(scalar('SELECT count(*) FROM hapa_card_receipts;',db)),
   'outbox':int(scalar('SELECT count(*) FROM hapa_card_outbox;',db)),
   'replay_identical':before==after,'source_head':packet['health']['sourceHead'],'pending_before_ack':packet['health']['pending']}
  print(json.dumps(report,indent=2)); return 0
 finally: dbcmd('dropdb',db)
if __name__=='__main__': raise SystemExit(main())
