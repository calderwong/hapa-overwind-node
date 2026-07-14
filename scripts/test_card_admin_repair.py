#!/usr/bin/env python3
from __future__ import annotations
import json,os,socket,subprocess,sys,time
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request,urlopen
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from hapa_overwind import settings  # noqa:E402
from hapa_overwind.card_contract import normalize_card  # noqa:E402
from hapa_overwind.card_events import make_card_event  # noqa:E402
from hapa_overwind.card_ingress import append_ingress_event  # noqa:E402
from hapa_overwind.card_ledger import apply_card_ledger_schema,psql  # noqa:E402
PG=settings.POSTGRES_PSQL.parent;TOKEN='admin-test';ORIGIN='admin-gap-origin';AT='2026-07-11T03:00:00Z'
def dbcmd(n,d):return subprocess.run([str(PG/n),'-h',settings.POSTGRES_HOST,d],text=True,capture_output=True,check=False)
def port():
 with socket.socket() as s:s.bind(('127.0.0.1',0));return s.getsockname()[1]
def http(p,path,body=None,admin=True):
 headers={'Authorization':f'Bearer {TOKEN}','Content-Type':'application/json'}
 if admin:headers['X-Hapa-Admin']='true'
 req=Request(f'http://127.0.0.1:{p}{path}',data=json.dumps(body).encode() if body is not None else None,method='POST' if body is not None else 'GET',headers=headers)
 try:
  with urlopen(req,timeout=10) as r:return r.status,json.load(r)
 except HTTPError as e:return e.code,json.loads(e.read())
def event(seq):
 c=normalize_card(origin_node=ORIGIN,origin_local_id=f'card-{seq}',authoritative={'seq':seq},card_type='fixture',title=f'Card {seq}',summary='',owner='test',actor='test',truth_state='origin-acknowledged',visibility='fleet',revision=1,origin_created_at=AT,origin_updated_at=AT,acknowledged_at=AT,source_schema='fixture.v1',source_ref=f'fixture://admin/{seq}')
 return make_card_event(event_type='card.created',card_id=c['card_id'],origin_node=ORIGIN,origin_sequence=seq,lamport=seq,actor_id='producer',actor_type='service',expected_revision=0,previous_event_digest=None,payload={'card':c},occurred_at=AT,received_at=AT,correlation_id=f'admin-{seq}')
def main():
 db=f'hapa_overwind_admin_test_{os.getpid()}';assert dbcmd('createdb',db).returncode==0;srv=None
 try:
  apply_card_ledger_schema(database=db);e1,e2,e3=event(1),event(2),event(3);assert append_ingress_event(e1,authenticated_origins=[ORIGIN],database=db)['ok'];gap=append_ingress_event(e3,authenticated_origins=[ORIGIN],database=db);assert not gap['ok'];assert append_ingress_event(e2,authenticated_origins=[ORIGIN],database=db)['ok'];accepted3=append_ingress_event(e3,authenticated_origins=[ORIGIN],database=db);assert accepted3['ok']
  psql("UPDATE hapa_card_outbox_deliveries SET status='delivered',delivered_at=now();UPDATE hapa_card_outbox SET status='delivered',delivered_at=now();INSERT INTO hapa_card_subscriber_checkpoints(subscriber_id,stream_name,last_ledger_position,last_event_id,state) SELECT subscriber_id,'hapa-card-events',3,'"+e3['event_id']+"','{}'::jsonb FROM hapa_card_subscribers ON CONFLICT(subscriber_id,stream_name) DO UPDATE SET last_ledger_position=3,last_event_id=excluded.last_event_id;INSERT INTO hapa_card_subscribers(subscriber_id,subscriber_kind,config) VALUES('stale-fixture','feed','{}') ON CONFLICT DO NOTHING;INSERT INTO hapa_card_subscriber_checkpoints(subscriber_id,stream_name,last_ledger_position,last_event_id,state) VALUES('stale-fixture','hapa-card-events',1,'"+e1['event_id']+"','{}') ON CONFLICT(subscriber_id,stream_name) DO UPDATE SET last_ledger_position=1,last_event_id=excluded.last_event_id;",database=db)
  p=port();env={**os.environ,'HAPA_OVERWIND_POSTGRES_DB':db,'HAPA_OVERWIND_TOKEN':TOKEN,'PYTHONPATH':str(ROOT)};srv=subprocess.Popen([sys.executable,'-m','hapa_overwind','serve','--host','127.0.0.1','--port',str(p)],cwd=ROOT,env=env,stdout=subprocess.DEVNULL,stderr=subprocess.PIPE,text=True)
  for _ in range(50):
   try:
    with urlopen(f'http://127.0.0.1:{p}/health',timeout=1):break
   except Exception:time.sleep(.1)
  denied_status,_=http(p,'/v1/admin/cards/sync',admin=False);_,initial=http(p,'/v1/admin/cards/sync');common={'actor_id':'admin-agent','idempotency_key':'replay-2-3','operation':'replay_range','start':2,'end':3};_,replay=http(p,'/v1/admin/cards/repair',common);_,duplicate=http(p,'/v1/admin/cards/repair',common);changed_status,changed=http(p,'/v1/admin/cards/repair',{**common,'start':1,'end':1})
  _,ack=http(p,'/v1/admin/cards/repair',{'actor_id':'admin-agent','idempotency_key':'ack-stale','operation':'acknowledge_subscriber','subscriber_id':'stale-fixture','start':2,'end':3,'range_digest':replay['range_digest']})
  _,resolved=http(p,'/v1/admin/cards/repair',{'actor_id':'admin-agent','idempotency_key':'resolve-gap','operation':'resolve_conflict','conflict_id':gap['conflict_id'],'resolution_event_id':e3['event_id']});_,final=http(p,'/v1/admin/cards/sync')
  imm=psql("DELETE FROM hapa_card_admin_actions WHERE action_id=1;",database=db);stale_initial=next(x for x in initial['subscribers'] if x['subscriber_id']=='stale-fixture');stale_final=next(x for x in final['subscribers'] if x['subscriber_id']=='stale-fixture')
  checks={'admin_auth':denied_status==403,'gap_detected':initial['missing_ranges']==[{'origin_node':ORIGIN,'range':[2,2],'expected_sequence':2,'attempted_sequence':3,'conflict_id':gap['conflict_id']}],'stale_detected':stale_initial['cursor']==1 and stale_initial['lag']==2 and any(x['subscriber_id']=='stale-fixture' for x in initial['drift']),'replay_digest':replay['event_count']==2 and replay['range_digest'].startswith('sha256:'),'repair_idempotent':duplicate['outcome']=='idempotent_duplicate' and duplicate['action_id']==replay['action_id'],'changed_key_conflict':changed_status==409 and changed['error']=='admin_idempotency_conflict','subscriber_reconciled':ack['ok'] and stale_final['cursor']==3 and stale_final['lag']==0 and stale_final['prefix_digest']==final['ledger']['digest'],'conflict_resolved':resolved['ok'] and final['conflicts']==[] and final['missing_ranges']==[],'final_reconciliation':final['ok'] and final['drift']==[] and final['ledger']['event_count']==3,'audit_append_only':imm.returncode!=0 and 'append-only' in imm.stderr and final['admin_action_count']==3}
  report={'ok':all(checks.values()),'checks':checks,'initial':{'missing_ranges':initial['missing_ranges'],'drift':initial['drift'],'conflicts':initial['conflicts']},'replay':{'range':replay['range'],'range_digest':replay['range_digest'],'event_count':replay['event_count'],'action_id':replay['action_id']},'final':{'ok':final['ok'],'ledger':final['ledger'],'drift':final['drift'],'admin_action_count':final['admin_action_count']},'database_disposition':'dropped_after_test'};print(json.dumps(report,indent=2));return 0 if report['ok'] else 1
 finally:
  if srv:
   srv.terminate()
   try:srv.wait(timeout=5)
   except subprocess.TimeoutExpired:srv.kill()
  dbcmd('dropdb',db)
if __name__=='__main__':raise SystemExit(main())
