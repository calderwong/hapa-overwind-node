#!/usr/bin/env python3
from __future__ import annotations
import json,os,socket,subprocess,sys,time
from datetime import datetime,timedelta,timezone
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request,urlopen
ROOT=Path(__file__).resolve().parents[1]; sys.path.insert(0,str(ROOT))
from hapa_overwind import settings  # noqa:E402
from hapa_overwind.card_contract import normalize_card  # noqa:E402
from hapa_overwind.card_events import make_card_event  # noqa:E402
from hapa_overwind.card_ledger import append_card_event,apply_card_ledger_schema  # noqa:E402
from hapa_overwind.card_subscriptions import SubscriptionError,_token,acknowledge,deltas,register_subscriber,repair_range,snapshot,subscription_status  # noqa:E402
PG=settings.POSTGRES_PSQL.parent
def dbcmd(name,db): return subprocess.run([str(PG/name),'-h',settings.POSTGRES_HOST,db],text=True,capture_output=True,check=False)
def free_port():
 with socket.socket() as s: s.bind(('127.0.0.1',0)); return s.getsockname()[1]
def http(port,path,method='GET',body=None,token='sub-test'):
 data=None if body is None else json.dumps(body).encode(); req=Request(f'http://127.0.0.1:{port}{path}',data=data,method=method,headers={'Authorization':f'Bearer {token}','Content-Type':'application/json'})
 try:
  with urlopen(req,timeout=10) as r: return r.status,json.load(r)
 except HTTPError as e: return e.code,json.loads(e.read())
def main():
 db=f'hapa_overwind_subscription_test_{os.getpid()}'; created=dbcmd('createdb',db)
 if created.returncode: raise RuntimeError(created.stderr)
 server=None
 try:
  apply_card_ledger_schema(database=db); previous=None
  for seq in range(1,4):
   card=normalize_card(origin_node='subscription-fixture',origin_local_id=f'card-{seq}',authoritative={'id':seq,'title':f'Card {seq}'},card_type='fixture',title=f'Card {seq}',owner='fixture',actor='fixture',truth_state='origin-acknowledged',visibility='fleet',revision=1,origin_created_at='2026-07-11T00:00:00Z',origin_updated_at='2026-07-11T00:00:00Z',acknowledged_at='2026-07-11T00:00:00Z',source_schema='fixture.v1',source_ref=f'fixture://{seq}')
   event=make_card_event(event_type='card.created',card_id=card['card_id'],origin_node='subscription-fixture',origin_sequence=seq,lamport=seq,actor_id='fixture',actor_type='system',expected_revision=0,previous_event_digest=None,payload={'card':card},occurred_at='2026-07-11T00:00:00Z',received_at='2026-07-11T00:00:00Z',correlation_id=f'fixture-{seq}')
   append_card_event(event,database=db); previous=event
  register_subscriber('test-sub',max_batch=2,backpressure_threshold=1,database=db)
  first=snapshot('test-sub',limit=2,database=db); second=snapshot('test-sub',limit=2,cursor=first['next_cursor'],database=db)
  zero=deltas('test-sub',after=0,limit=1,database=db); resumed=deltas('test-sub',after=zero['next_cursor'],limit=10,database=db)
  last=resumed['items'][-1]; ack=acknowledge('test-sub',last['cursor'],last['event_id'],database=db); status=subscription_status('test-sub',database=db); repair=repair_range('test-sub',1,3,database=db)
  expired=_token({'kind':'snapshot','subscriber_id':'test-sub','watermark':3,'after':'','expires_at':(datetime.now(timezone.utc)-timedelta(seconds=1)).isoformat()})
  try: snapshot('test-sub',cursor=expired,database=db); expired_code=None
  except SubscriptionError as e: expired_code=e.code
  port=free_port(); env={**os.environ,'HAPA_OVERWIND_POSTGRES_DB':db,'HAPA_OVERWIND_TOKEN':'sub-test','PYTHONPATH':str(ROOT)}
  server=subprocess.Popen([sys.executable,'-m','hapa_overwind','serve','--host','127.0.0.1','--port',str(port)],cwd=ROOT,env=env,stdout=subprocess.DEVNULL,stderr=subprocess.PIPE,text=True)
  for _ in range(50):
   try:
    if http(port,'/health',token='')[0]==200: break
   except Exception: time.sleep(.1)
  unauthorized=http(port,'/v1/cards/subscriptions/status?subscriber_id=http-sub',token='bad')[0]
  reg_status,reg=http(port,'/v1/cards/subscriptions/register','POST',{'subscriber_id':'http-sub','max_batch':2,'backpressure_threshold':1})
  snap_status,snap=http(port,'/v1/cards/subscriptions/snapshot?'+urlencode({'subscriber_id':'http-sub','limit':2}))
  delta_status,delta=http(port,'/v1/cards/subscriptions/deltas?'+urlencode({'subscriber_id':'http-sub','after':0,'limit':2}))
  end=delta['items'][-1]; ack_status,http_ack=http(port,'/v1/cards/subscriptions/ack','POST',{'subscriber_id':'http-sub','cursor':end['cursor'],'event_id':end['event_id']})
  repair_status,http_repair=http(port,'/v1/cards/subscriptions/repair?'+urlencode({'subscriber_id':'http-sub','start':1,'end':3}))
  report={'ok':True,'snapshot_watermark':first['watermark'],'snapshot_union':len(first['items'])+len(second['items']),'snapshot_complete':second['complete'],
   'disconnect_resume_cursors':[x['cursor'] for x in zero['items']+resumed['items']],'duplicate_logical_effects':len({x['event_id'] for x in zero['items']+resumed['items']})!=3,
   'backpressure_state':zero['state'],'acknowledged_cursor':ack['acknowledged_cursor'],'status_state':status['state'],'repair_count':len(repair['items']),'expired_cursor_code':expired_code,
   'http':{'unauthorized':unauthorized,'register':reg_status,'snapshot':snap_status,'delta':delta_status,'ack':ack_status,'repair':repair_status,'repair_count':len(http_repair['items'])}}
  report['ok']=report['snapshot_watermark']==3 and report['snapshot_union']==3 and report['snapshot_complete'] and report['disconnect_resume_cursors']==[1,2,3] and not report['duplicate_logical_effects'] and report['backpressure_state']=='backpressured' and report['acknowledged_cursor']==3 and report['status_state']=='current' and report['repair_count']==3 and report['expired_cursor_code']=='cursor_expired' and list(report['http'].values())[:6]==[401,200,200,200,200,200] and report['http']['repair_count']==3
  print(json.dumps(report,indent=2)); return 0 if report['ok'] else 1
 finally:
  if server:
   server.terminate()
   try: server.wait(timeout=5)
   except subprocess.TimeoutExpired: server.kill()
  dbcmd('dropdb',db)
if __name__=='__main__': raise SystemExit(main())
