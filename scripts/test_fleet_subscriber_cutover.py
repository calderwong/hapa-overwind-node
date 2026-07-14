#!/usr/bin/env python3
from __future__ import annotations
import hashlib,json,sqlite3,sys
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from hapa_overwind.card_ledger import psql  # noqa:E402
from hapa_overwind.fleet_subscribers import FLEET_SUBSCRIBERS,FleetSubscriberProjection  # noqa:E402

def canonical_digest(lines):return 'sha256:'+hashlib.sha256('\n'.join(sorted(lines)).encode()).hexdigest()
def main():
 pg=psql("SELECT card_id||'|'||revision||'|'||head_event_digest FROM hapa_card_heads;")
 assert pg.returncode==0,pg.stderr
 expected=canonical_digest([x for x in pg.stdout.splitlines() if x])
 reports=[]
 for sid in FLEET_SUBSCRIBERS:
  p=FleetSubscriberProjection(sid)
  try:
   status=p.status();lines=[f"{r['card_id']}|{r['revision']}|{r['event_digest']}" for r in p.db.execute('SELECT card_id,revision,event_digest FROM card_heads')]
   status['canonical_head_digest']=canonical_digest(lines);status['parity']=status['canonical_head_digest']==expected and status['current_cards']==12995 and status['event_history']==12995 and status['lag']==0
   reports.append(status)
  finally:p.close()
 lance_db=Path('/Users/calderwong/Desktop/hapa-lance-node/data/datasets/hapa-card-plane-state.sqlite3')
 conn=sqlite3.connect(lance_db);row=conn.execute("SELECT ledger_position,event_id FROM subscriber_state WHERE subscriber_id='hapa-lance-node'").fetchone();events=conn.execute('SELECT count(*) FROM consumed_events').fetchone()[0];conn.close()
 report={'ok':all(x['parity'] for x in reports) and row and row[0]==12995 and events==12995,'schema':'hapa.card.fleet-subscriber-cutover-test.v1','overwind_head_digest':expected,'reports':reports,'lance':{'cursor':row[0] if row else 0,'event_history':events,'lag':12995-(row[0] if row else 0)},'promise_scope_exceptions':[{'consumer':'legacy avatar-builder NDJSON subscribers','status':'retired'},{'consumer':'generic app-local JSON bootstrap caches','status':'unsupported_as_truth'},{'consumer':'unknown or unregistered agents','status':'outside_promise_scope'}]}
 print(json.dumps(report,indent=2));return 0 if report['ok'] else 1
if __name__=='__main__':raise SystemExit(main())
