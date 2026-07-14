#!/usr/bin/env python3
from __future__ import annotations
import json,os,socket,subprocess,sys,time
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import quote,urlencode
from urllib.request import Request,urlopen
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from hapa_overwind import settings  # noqa:E402
from hapa_overwind.card_contract import canonical_global_id,normalize_card  # noqa:E402
from hapa_overwind.card_ledger import apply_card_ledger_schema,psql,rebuild_card_projections  # noqa:E402
PG=settings.POSTGRES_PSQL.parent;TOKEN='lineage-test';ORIGIN='lineage-origin';AT='2026-07-11T02:00:00Z'
def dbcmd(n,d):return subprocess.run([str(PG/n),'-h',settings.POSTGRES_HOST,d],text=True,capture_output=True,check=False)
def port():
 with socket.socket() as s:s.bind(('127.0.0.1',0));return s.getsockname()[1]
def http(p,path,body=None):
 req=Request(f'http://127.0.0.1:{p}{path}',data=json.dumps(body).encode() if body is not None else None,method='POST' if body is not None else 'GET',headers={'Authorization':f'Bearer {TOKEN}','X-Hapa-Origin-Node':ORIGIN,'Content-Type':'application/json'})
 try:
  with urlopen(req,timeout=10) as r:return r.status,json.load(r)
 except HTTPError as e:return e.code,json.loads(e.read())
def base(seq,rev,key,**kw):return {'origin_node':ORIGIN,'origin_sequence':seq,'expected_revision':rev,'idempotency_key':key,'actor':{'id':'lineage-agent','type':'agent'},'occurred_at':AT,**kw}
def envelope(local):return normalize_card(origin_node=ORIGIN,origin_local_id=local,authoritative={'name':local},card_type='fixture',title=local,summary='',owner='test',actor='test',truth_state='origin-acknowledged',visibility='fleet',revision=1,origin_created_at=AT,origin_updated_at=AT,acknowledged_at=AT,source_schema='fixture.v1',source_ref=f'fixture://lineage/{local}')
def relation(p,source,seq,rev,rid,target,op='add',typ='parent_of'):
 return http(p,f'/v1/cards/{quote(source,safe="")}/relationships',base(seq,rev,f'{rid}:{op}:{seq}',operation=op,relationship_id=rid,relationship_type=typ,target_card_id=target))
def main():
 db=f'hapa_overwind_lineage_test_{os.getpid()}';assert dbcmd('createdb',db).returncode==0;srv=None
 try:
  apply_card_ledger_schema(database=db);p=port();env={**os.environ,'HAPA_OVERWIND_POSTGRES_DB':db,'HAPA_OVERWIND_TOKEN':TOKEN,'PYTHONPATH':str(ROOT)};srv=subprocess.Popen([sys.executable,'-m','hapa_overwind','serve','--host','127.0.0.1','--port',str(p)],cwd=ROOT,env=env,stdout=subprocess.DEVNULL,stderr=subprocess.PIPE,text=True)
  for _ in range(50):
   try:
    with urlopen(f'http://127.0.0.1:{p}/health',timeout=1):break
   except Exception:time.sleep(.1)
  ids={n:canonical_global_id(ORIGIN,n) for n in ['root','parent','child','leaf']}
  for seq,n in enumerate(['root','parent','child','leaf'],1):assert http(p,'/v1/cards',base(seq,0,f'create-{n}',card=envelope(n)))[0]==201
  _,r1=relation(p,ids['root'],5,1,'root-parent',ids['parent']);_,r2=relation(p,ids['parent'],6,1,'parent-child',ids['child']);_,r3=relation(p,ids['child'],7,1,'child-leaf',ids['leaf'])
  _,graph=http(p,f'/v1/cards/{quote(ids["child"],safe="")}/lineage')
  dangling_status,dangling=relation(p,ids['root'],8,2,'dangling',canonical_global_id(ORIGIN,'missing'))
  cycle_status,cycle=relation(p,ids['leaf'],8,1,'leaf-root',ids['root'])
  _,tomb=relation(p,ids['parent'],8,2,'parent-child',ids['child'],op='tombstone')
  _,derived=relation(p,ids['leaf'],9,1,'leaf-derived-child',ids['child'],typ='derived_from')
  _,current=http(p,f'/v1/cards/{quote(ids["child"],safe="")}/lineage?include_inactive=true');_,historical=http(p,f'/v1/cards/{quote(ids["child"],safe="")}/lineage?'+urlencode({'event_id':r2['event_id'],'include_inactive':'true'}));_,leaf=http(p,f'/v1/cards/{quote(ids["leaf"],safe="")}/lineage?include_inactive=true')
  before=json.dumps(current,sort_keys=True);imm=psql(f"DELETE FROM hapa_card_relationship_events WHERE event_id='{r2['event_id']}';",database=db);rebuild_card_projections(database=db);_,rebuilt=http(p,f'/v1/cards/{quote(ids["child"],safe="")}/lineage?include_inactive=true')
  inactive=next(e for e in current['relationships'] if e['relationship_id']=='parent-child')
  checks={'durable_relationship_acks':all(x.get('revision') and x.get('overwind_watermark') for x in [r1,r2,r3,tomb,derived]),'multi_generation':graph['parents']==[ids['parent']] and graph['children']==[ids['leaf']] and graph['ancestors']==[ids['parent'],ids['root']] and graph['descendants']==[ids['leaf']] and graph['roots']==[ids['root']],'dangling_rejected':dangling_status==409 and dangling.get('error')=='relationship_dangling_reference','cycle_rejected':cycle_status==409 and cycle.get('error')=='relationship_cycle','tombstone_historical':inactive['active'] is False and historical['parents']==[ids['parent']] and next(e for e in historical['relationships'] if e['relationship_id']=='parent-child')['active'] is True,'derived_lineage':any(e['relationship_type']=='derived_from' and e['target_card_id']==ids['child'] for e in leaf['relationships']),'causal_lineage':len(current['causal_event_lineage'])==2 and all('actor' in e and 'event_digest' in e for e in current['causal_event_lineage']),'immutable_edge_events':imm.returncode!=0 and 'append-only' in imm.stderr,'rebuild_parity':rebuilt==current}
  report={'ok':all(checks.values()),'checks':checks,'graph':{k:graph[k] for k in ['parents','children','ancestors','descendants','roots']},'current_tombstoned_edge':inactive,'historical_watermark':historical['as_of_watermark'],'database_disposition':'dropped_after_test'};print(json.dumps(report,indent=2));return 0 if report['ok'] else 1
 finally:
  if srv:
   srv.terminate()
   try:srv.wait(timeout=5)
   except subprocess.TimeoutExpired:srv.kill()
  dbcmd('dropdb',db)
if __name__=='__main__':raise SystemExit(main())
