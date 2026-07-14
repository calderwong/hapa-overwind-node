#!/usr/bin/env python3
"""Disposable-DB acceptance test for ledger-only Card mutations."""
from __future__ import annotations
import json,os,socket,subprocess,sys,time
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request,urlopen
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from hapa_overwind import settings  # noqa:E402
from hapa_overwind.card_contract import normalize_card  # noqa:E402
from hapa_overwind.card_ledger import apply_card_ledger_schema,psql  # noqa:E402
PG=settings.POSTGRES_PSQL.parent; TOKEN='mutation-test'; STAMP='2026-07-11T00:00:00Z'
def dbcmd(name,db):return subprocess.run([str(PG/name),'-h',settings.POSTGRES_HOST,db],text=True,capture_output=True,check=False)
def free_port():
 with socket.socket() as s:s.bind(('127.0.0.1',0));return s.getsockname()[1]
def http(port,path,body,origin='mutation-origin',method='POST'):
 req=Request(f'http://127.0.0.1:{port}{path}',data=json.dumps(body).encode(),method=method,headers={'Authorization':f'Bearer {TOKEN}','X-Hapa-Origin-Node':origin,'Content-Type':'application/json'})
 try:
  with urlopen(req,timeout=10) as r:return r.status,json.load(r)
 except HTTPError as e:
  raw=e.read()
  try:payload=json.loads(raw)
  except Exception:payload={'raw_response':raw.decode(errors='replace')}
  return e.code,payload
def card(revision,title):
 return normalize_card(origin_node='mutation-origin',origin_local_id='fixture-1',authoritative={'title':title},card_type='fixture',title=title,summary='',owner='test',actor='test',truth_state='origin-acknowledged',visibility='fleet',revision=revision,origin_created_at=STAMP,origin_updated_at=STAMP,acknowledged_at=STAMP,source_schema='fixture.v1',source_ref='fixture://mutation/1')
def request(seq,rev,key,**extra):return {'origin_node':'mutation-origin','origin_sequence':seq,'expected_revision':rev,'idempotency_key':key,'actor':{'id':'mutation-test','type':'system'},**extra}
def scalar(db,sql):return next(x.strip() for x in psql(sql,database=db).stdout.splitlines() if x.strip())
def main():
 db=f'hapa_overwind_mutation_test_{os.getpid()}';assert dbcmd('createdb',db).returncode==0;server=None
 try:
  apply_card_ledger_schema(database=db);port=free_port();env={**os.environ,'HAPA_OVERWIND_POSTGRES_DB':db,'HAPA_OVERWIND_TOKEN':TOKEN,'PYTHONPATH':str(ROOT)}
  server=subprocess.Popen([sys.executable,'-m','hapa_overwind','serve','--host','127.0.0.1','--port',str(port)],cwd=ROOT,env=env,stdout=subprocess.DEVNULL,stderr=subprocess.PIPE,text=True)
  for _ in range(50):
   try:
    with urlopen(f'http://127.0.0.1:{port}/health',timeout=1):break
   except Exception:time.sleep(.1)
  c1=card(1,'Created');cid=c1['card_id']; create_body=request(1,0,'create-1',card=c1)
  create_status,create=http(port,'/v1/cards',create_body); retry_status,retry=http(port,'/v1/cards',create_body)
  conflict_body={**create_body,'card':card(1,'Different')}; idem_status,idem=http(port,'/v1/cards',conflict_body)
  stale_status,stale=http(port,f'/v1/cards/{cid}/revisions',request(2,0,'stale',card=card(2,'Stale')))
  unauthorized_status,unauthorized=http(port,f'/v1/cards/{cid}/revisions',request(2,1,'unauth',card=card(2,'No')),origin='other-origin')
  revise_status,revise=http(port,f'/v1/cards/{cid}/revisions',request(2,1,'revise-1',card=card(2,'Revised')))
  tomb_status,tomb=http(port,f'/v1/cards/{cid}/tombstone',request(3,2,'tomb-1',reason='retired'))
  restore_status,restore=http(port,f'/v1/cards/{cid}/restore',request(4,3,'restore-1',reason='returned'))
  delete_status,delete=http(port,f'/v1/cards/{cid}',{},method='DELETE')
  events=int(scalar(db,'SELECT count(*) FROM hapa_card_events;'));history=scalar(db,"SELECT string_agg(event_type,',' ORDER BY ledger_position) FROM hapa_card_events;")
  idempotency=int(scalar(db,'SELECT count(*) FROM hapa_card_mutation_idempotency;'));receipts=int(scalar(db,'SELECT count(*) FROM hapa_card_receipts;'))
  checks={'create_ack':create_status==201 and create.get('revision')==1 and create.get('overwind_watermark')==1,'same_retry':retry_status==200 and retry.get('outcome')=='idempotent_duplicate' and retry.get('event_id')==create.get('event_id'),'different_content_conflict':idem_status==409 and idem.get('error')=='idempotency_conflict','stale_revision':stale_status==409 and stale.get('error')=='revision_conflict','unauthorized_origin':unauthorized_status==403 and unauthorized.get('error')=='origin_identity_mismatch','revise_ack':revise_status==201 and revise.get('revision')==2,'tombstone_ack':tomb_status==201 and tomb.get('revision')==3,'restore_ack':restore_status==201 and restore.get('revision')==4,'no_delete_route':delete_status in {404,501},'append_only_trace':events==receipts==idempotency==4 and history=='card.created,card.revised,card.tombstoned,card.restored'}
  report={'ok':all(checks.values()),'checks':checks,'statuses':{'create':create_status,'retry':retry_status,'idempotency_conflict':idem_status,'stale':stale_status,'unauthorized':unauthorized_status,'revise':revise_status,'tombstone':tomb_status,'restore':restore_status,'delete':delete_status},'durable':{'events':events,'receipts':receipts,'idempotency_records':idempotency,'history':history},'ack_fields':{k:create.get(k) for k in ('event_id','revision','overwind_watermark','receipt_id','event_digest')}}
  print(json.dumps(report,indent=2));return 0 if report['ok'] else 1
 finally:
  if server:
   server.terminate()
   try:server.wait(timeout=5)
   except subprocess.TimeoutExpired:server.kill()
  dbcmd('dropdb',db)
if __name__=='__main__':raise SystemExit(main())
