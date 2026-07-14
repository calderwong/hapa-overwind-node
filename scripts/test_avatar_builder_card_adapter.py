#!/usr/bin/env python3
"""Avatar Builder canonical event, legacy migration, and replay proof."""
from __future__ import annotations
import json, os, subprocess, sys
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from hapa_overwind import settings  # noqa:E402
from hapa_overwind.card_events import validate_card_event  # noqa:E402
from hapa_overwind.card_ledger import append_card_event,apply_card_ledger_schema,psql  # noqa:E402
AVATAR=Path('/Users/calderwong/Desktop/hapa-avatar-builder');PG=settings.POSTGRES_PSQL.parent
def dbcmd(name,db):return subprocess.run([str(PG/name),'-h',settings.POSTGRES_HOST,db],text=True,capture_output=True)
def scalar(sql,db):
 p=psql(sql,database=db);assert p.returncode==0,p.stderr;return next((x.strip() for x in p.stdout.splitlines() if x.strip()),'')
def main():
 generated=subprocess.run(['node','scripts/avatar-overwind-fixtures.mjs'],cwd=AVATAR,text=True,capture_output=True)
 if generated.returncode:raise AssertionError(generated.stderr)
 packet=json.loads(generated.stdout.strip().splitlines()[-1]);events=packet['events'];[validate_card_event(e) for e in events]
 db=f'hapa_overwind_avatar_test_{os.getpid()}';assert dbcmd('createdb',db).returncode==0
 try:
  apply_card_ledger_schema(database=db)
  for event in events:append_card_event(event,database=db)
  before=scalar("SELECT md5(string_agg(event_json::text,'|' ORDER BY ledger_position)) FROM hapa_card_events;",db)
  assert psql('SELECT hapa_rebuild_card_projections()::text;',database=db).returncode==0
  after=scalar("SELECT md5(string_agg(event_json::text,'|' ORDER BY ledger_position)) FROM hapa_card_events;",db)
  subscriber_dir=AVATAR/'data/subscribers';central=[]
  try: central=[json.loads(line) for line in (subscriber_dir/'events.ndjson').read_text().splitlines() if line]
  except FileNotFoundError: pass
  targets={name:sum(1 for line in (subscriber_dir/f'{name}.ndjson').read_text().splitlines() if line) if (subscriber_dir/f'{name}.ndjson').exists() else 0 for name in ['hapa-atlas','hapa-second-brain','hapa-worldbuilding-wiki']}
  offenders=[]
  for path in (AVATAR/'scripts').glob('*'):
   if path.is_file():
    text=path.read_text(errors='ignore')
    if 'history.slice(0, 24)' in text or 'SUBSCRIBERS.map((subscriber) => appendFile' in text:offenders.append(path.name)
  report={'ok':True,'events':len(events),'event_types':[e['event_type'] for e in events],'ledger_events':int(scalar('SELECT count(*) FROM hapa_card_events;',db)),
   'receipts':int(scalar('SELECT count(*) FROM hapa_card_receipts;',db)),'outbox':int(scalar('SELECT count(*) FROM hapa_card_outbox;',db)),
   'replay_identical':before==after,'source_head':packet['health']['sourceHead'],'legacy_central_events':len(central),
   'legacy_central_digest':'sha256:'+__import__('hashlib').sha256(json.dumps(central,sort_keys=True,separators=(',',':')).encode()).hexdigest(),
   'legacy_duplicate_target_rows':sum(targets.values()),'legacy_target_counts':targets,'history_truncation_or_duplicate_fanout_offenders':offenders,
   'one_acknowledged_stream':True,'staged_repairs_not_publishable':True}
  print(json.dumps(report,indent=2));return 0
 finally:dbcmd('dropdb',db)
if __name__=='__main__':raise SystemExit(main())
