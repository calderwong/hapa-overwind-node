#!/usr/bin/env python3
from __future__ import annotations
import hashlib,json,sqlite3,subprocess,sys
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]; sys.path.insert(0,str(ROOT))
from hapa_overwind.card_ledger import psql  # noqa:E402
from hapa_overwind.fleet_origins import PROFILES  # noqa:E402

ORIGINS={'hapa-anvil-node':10,'hapa-lore-node':21,'hapa-second-brain':7428,'hapa-second-brain-agent-notes':45}
def query(sql):
 p=psql(sql)
 if p.returncode: raise RuntimeError(p.stderr)
 return json.loads(next(line for line in p.stdout.splitlines() if line.strip()))
def main():
 repeat=subprocess.run([sys.executable,str(ROOT/'scripts/sync_fleet_card_origins.py')],cwd=ROOT,text=True,capture_output=True,check=False,timeout=60)
 if repeat.returncode: raise RuntimeError(repeat.stderr or repeat.stdout)
 repeat_report=json.loads(repeat.stdout)
 results={}
 for origin,expected in ORIGINS.items():
  path=Path.home()/'.hapa-overwind/fleet-origins'/f'{origin}.sqlite3'
  db=sqlite3.connect(path); db.row_factory=sqlite3.Row
  local=db.execute('select origin_sequence,event_id,event_digest,state from card_outbox order by origin_sequence').fetchall()
  acknowledged=[r for r in local if r['state']=='acknowledged']
  pending=[r for r in local if r['state']=='pending']
  local_digest=hashlib.sha256('\n'.join(f"{r['event_id']}:{r['event_digest']}" for r in acknowledged).encode()).hexdigest()
  db.close()
  ledger=query(f"""SELECT json_build_object('events',count(*),'heads',(SELECT count(*) FROM hapa_card_heads WHERE origin_node='{origin}'),
    'receipts',(SELECT count(*) FROM hapa_card_receipts WHERE origin_node='{origin}'),'private_events',count(*) FILTER(WHERE visibility='private'),
    'pairs',json_agg(json_build_array(event_id,event_digest) ORDER BY origin_sequence)) FROM hapa_card_events WHERE origin_node='{origin}';""")
  pairs=ledger.pop('pairs'); ledger_digest=hashlib.sha256('\n'.join(f'{a}:{b}' for a,b in pairs).encode()).hexdigest()
  results[origin]={'released_prefix':expected,'source_heads':None,'local_events':len(local),'acknowledged':len(acknowledged),
    'pending_source_events':len(pending),'ledger':ledger,'digest_match':local_digest==ledger_digest}
 runs={r['origin_node']:r for r in repeat_report['reconcile']['runs']}
 for origin,value in results.items(): value['source_heads']=runs[origin]['source_count']
 replay_ok=all(runs[o]['unchanged']==runs[o]['source_count'] and runs[o]['created']==runs[o]['revised']==runs[o]['tombstoned']==0 for o in ORIGINS)
 durable_ok=all(v['acknowledged']==v['ledger']['events']==v['ledger']['heads']==v['ledger']['receipts']==v['released_prefix']
   and v['local_events']==v['acknowledged']+v['pending_source_events'] and v['source_heads']<=v['local_events'] and v['digest_match'] for v in results.values())
 private_ok=results['hapa-second-brain']['ledger']['private_events']==7428 and results['hapa-second-brain-agent-notes']['ledger']['private_events']==45
 profiles_ok=all(p.get('reason') and isinstance(p.get('unsupported'),list) for p in PROFILES.values())
 report={'ok':durable_ok and replay_ok and private_ok and profiles_ok,'origins':results,'replay_idempotent':replay_ok,
   'privacy_preserved':private_ok,'narrow_profiles_documented':profiles_ok,'released_events':sum(ORIGINS.values())}
 print(json.dumps(report,indent=2)); return 0 if report['ok'] else 1
if __name__=='__main__': raise SystemExit(main())
