#!/usr/bin/env python3
from __future__ import annotations
import json,os,socket,subprocess,sys,time
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import quote,urlencode
from urllib.request import Request,urlopen
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from hapa_overwind import settings  # noqa:E402
from hapa_overwind.card_contract import normalize_card  # noqa:E402
from hapa_overwind.card_ledger import apply_card_ledger_schema,psql,rebuild_card_projections  # noqa:E402
PG=settings.POSTGRES_PSQL.parent;TOKEN='comments-history-test';ORIGIN='comments-origin'
def dbcmd(n,d):return subprocess.run([str(PG/n),'-h',settings.POSTGRES_HOST,d],text=True,capture_output=True,check=False)
def port():
 with socket.socket() as s:s.bind(('127.0.0.1',0));return s.getsockname()[1]
def http(p,path,body=None):
 req=Request(f'http://127.0.0.1:{p}{path}',data=json.dumps(body).encode() if body is not None else None,method='POST' if body is not None else 'GET',headers={'Authorization':f'Bearer {TOKEN}','X-Hapa-Origin-Node':ORIGIN,'Content-Type':'application/json'})
 try:
  with urlopen(req,timeout=10) as r:return r.status,json.load(r)
 except HTTPError as e:return e.code,json.loads(e.read())
def base(seq,rev,key,at,**kw):return {'origin_node':ORIGIN,'origin_sequence':seq,'expected_revision':rev,'idempotency_key':key,'actor':{'id':'commenter','type':'human'},'occurred_at':at,**kw}
def main():
 db=f'hapa_overwind_comments_test_{os.getpid()}';assert dbcmd('createdb',db).returncode==0;srv=None
 try:
  apply_card_ledger_schema(database=db);p=port();env={**os.environ,'HAPA_OVERWIND_POSTGRES_DB':db,'HAPA_OVERWIND_TOKEN':TOKEN,'PYTHONPATH':str(ROOT)};srv=subprocess.Popen([sys.executable,'-m','hapa_overwind','serve','--host','127.0.0.1','--port',str(p)],cwd=ROOT,env=env,stdout=subprocess.DEVNULL,stderr=subprocess.PIPE,text=True)
  for _ in range(50):
   try:
    with urlopen(f'http://127.0.0.1:{p}/health',timeout=1):break
   except Exception:time.sleep(.1)
  c=normalize_card(origin_node=ORIGIN,origin_local_id='card-1',authoritative={'title':'Temporal'},card_type='fixture',title='Temporal',summary='',owner='test',actor='test',truth_state='origin-acknowledged',visibility='fleet',revision=1,origin_created_at='2026-07-11T01:00:00Z',origin_updated_at='2026-07-11T01:00:00Z',acknowledged_at='2026-07-11T01:00:00Z',source_schema='fixture.v1',source_ref='fixture://comments/1');cid=c['card_id'];q=quote(cid,safe='')
  _,created=http(p,'/v1/cards',base(1,0,'create','2026-07-11T01:00:00Z',card=c))
  _,root=http(p,f'/v1/cards/{q}/comments',base(2,1,'root','2026-07-11T01:01:00Z',operation='append',comment_id='root',body='Original'))
  _,reply=http(p,f'/v1/cards/{q}/comments',base(3,2,'reply','2026-07-11T01:02:00Z',operation='append',comment_id='reply',body='Reply',reply_to_comment_id='root'))
  _,edited=http(p,f'/v1/cards/{q}/comments',base(4,3,'edit','2026-07-11T01:03:00Z',operation='edit',comment_id='root',body='Edited',supersedes_event_id=root['event_id']))
  stale_status,stale=http(p,f'/v1/cards/{q}/comments',base(5,4,'stale-edit','2026-07-11T01:04:00Z',operation='edit',comment_id='root',body='Bad',supersedes_event_id=root['event_id']))
  _,reacted=http(p,f'/v1/cards/{q}/comments',base(5,4,'react','2026-07-11T01:05:00Z',operation='react',reaction_operation='add',comment_id='root',reaction='heart'))
  _,redacted=http(p,f'/v1/cards/{q}/comments',base(6,5,'redact','2026-07-11T01:06:00Z',operation='moderate',comment_id='root',action='redact',reason='policy'))
  _,restored=http(p,f'/v1/cards/{q}/comments',base(7,6,'restore-comment','2026-07-11T01:07:00Z',operation='moderate',comment_id='root',action='restore',reason='appeal'))
  _,current=http(p,f'/v1/cards/{q}/comments'); _,as_edit=http(p,f'/v1/cards/{q}/as-of?'+urlencode({'event_id':edited['event_id']}));_,as_redact=http(p,f'/v1/cards/{q}/as-of?'+urlencode({'event_id':redacted['event_id']}))
  _,h1=http(p,f'/v1/cards/{q}/history?limit=3');_,h2=http(p,f'/v1/cards/{q}/history?'+urlencode({'limit':3,'cursor':h1['next_cursor']}));_,h3=http(p,f'/v1/cards/{q}/history?'+urlencode({'limit':3,'cursor':h2['next_cursor']}));before=(h1['history_length'],h1['history_digest'])
  imm=psql(f"UPDATE hapa_card_comment_events SET payload='{{}}'::jsonb WHERE event_id='{root['event_id']}';",database=db)
  rebuild_card_projections(database=db);_,after=http(p,f'/v1/cards/{q}/history');after_pair=(after['history_length'],after['history_digest']);_,after_comments=http(p,f'/v1/cards/{q}/comments')
  current_root=next(x for x in current['items'] if x['comment_id']=='root');edit_root=next(x for x in as_edit['comments'] if x['comment_id']=='root');redact_root=next(x for x in as_redact['comments'] if x['comment_id']=='root')
  checks={'append_reply_edit_react_moderate_restore':all(x.get('revision')==i for x,i in [(created,1),(root,2),(reply,3),(edited,4),(reacted,5),(redacted,6),(restored,7)]),'stale_supersession':stale_status==409 and stale.get('error')=='comment_supersession_conflict','current_projection':current['total']==2 and current_root['body']=='Edited' and current_root['redaction_state']=='restore' and current_root['reaction_counts']['heart']==1,'as_of_edit':edit_root['body']=='Edited' and edit_root['redaction_state']=='visible','as_of_redaction':redact_root['body'] is None and redact_root['redaction_state']=='redact','stable_history_paging':len(h1['items']+h2['items']+h3['items'])==7 and len({x['event_id'] for x in h1['items']+h2['items']+h3['items']})==7,'immutable_trigger':imm.returncode!=0 and 'append-only' in imm.stderr,'rebuild_digest_and_length':before==after_pair==(7,before[1]),'rebuild_comment_parity':after_comments['items']==current['items']}
  report={'ok':all(checks.values()),'checks':checks,'history_length':before[0],'history_digest':before[1],'paged_event_ids':[x['event_id'] for x in h1['items']+h2['items']+h3['items']],'as_of':{'edit_watermark':as_edit['as_of_watermark'],'redaction_watermark':as_redact['as_of_watermark']},'database_disposition':'dropped_after_test'};print(json.dumps(report,indent=2));return 0 if report['ok'] else 1
 finally:
  if srv:
   srv.terminate()
   try:srv.wait(timeout=5)
   except subprocess.TimeoutExpired:srv.kill()
  dbcmd('dropdb',db)
if __name__=='__main__':raise SystemExit(main())
