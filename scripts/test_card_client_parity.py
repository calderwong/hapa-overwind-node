#!/usr/bin/env python3
from __future__ import annotations
import json,os,socket,subprocess,sys,tempfile,time
from pathlib import Path
from urllib.parse import quote
from urllib.request import Request,urlopen
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from hapa_overwind.card_client import HapaCardClient  # noqa:E402
from hapa_overwind.agent_tools import TOOL_DEFINITIONS,call_tool  # noqa:E402
from hapa_overwind.card_contract import normalize_card  # noqa:E402
from hapa_overwind.card_ledger import apply_card_ledger_schema,psql  # noqa:E402
from hapa_overwind import settings  # noqa:E402
PG=settings.POSTGRES_PSQL.parent;TOKEN='parity-test';ORIGIN='parity-origin';AT='2026-07-11T04:00:00Z'
def dbcmd(n,d):return subprocess.run([str(PG/n),'-h',settings.POSTGRES_HOST,d],text=True,capture_output=True,check=False)
def port():
 with socket.socket() as s:s.bind(('127.0.0.1',0));return s.getsockname()[1]
def compact_get(x):return {'card_id':x['card_id'],'revision':x['revision'],'event_id':x['card']['event_id'],'ledger_position':x['card']['ledger_position'],'consistency_state':x['consistency_state'],'serving_backend':x['serving_backend']}
def compact_lineage(x):return {'card_id':x['card_id'],'as_of_watermark':x['as_of_watermark'],'consistency_state':x['consistency_state'],'serving_backend':x['serving_backend'],'event_ids':[e['event_id'] for e in x['causal_event_lineage']],'parents':x['parents'],'children':x['children']}
def main():
 db=f'hapa_overwind_parity_test_{os.getpid()}';assert dbcmd('createdb',db).returncode==0;srv=None
 try:
  apply_card_ledger_schema(database=db);p=port();url=f'http://127.0.0.1:{p}';env={**os.environ,'HAPA_OVERWIND_POSTGRES_DB':db,'HAPA_OVERWIND_TOKEN':TOKEN,'HAPA_OVERWIND_URL':url,'HAPA_OVERWIND_ORIGIN_NODE':ORIGIN,'PYTHONPATH':str(ROOT)};srv=subprocess.Popen([sys.executable,'-m','hapa_overwind','serve','--host','127.0.0.1','--port',str(p)],cwd=ROOT,env=env,stdout=subprocess.DEVNULL,stderr=subprocess.PIPE,text=True)
  for _ in range(50):
   try:
    with urlopen(f'{url}/health',timeout=1):break
   except Exception:time.sleep(.1)
  card=normalize_card(origin_node=ORIGIN,origin_local_id='golden',authoritative={'title':'Golden'},card_type='fixture',title='Golden',summary='',owner='test',actor='test',truth_state='origin-acknowledged',visibility='fleet',revision=1,origin_created_at=AT,origin_updated_at=AT,acknowledged_at=AT,source_schema='fixture.v1',source_ref='fixture://parity/golden');cid=card['card_id'];body={'origin_node':ORIGIN,'origin_sequence':1,'expected_revision':0,'idempotency_key':'golden-create','actor':{'id':'parity','type':'system'},'occurred_at':AT,'card':card};sdk=HapaCardClient(url,TOKEN,ORIGIN);ack=sdk.mutate('create',body)
  req=lambda path:json.load(urlopen(Request(url+path,headers={'Authorization':f'Bearer {TOKEN}'}),timeout=10));api_get=req('/v1/cards/'+quote(cid,safe=''));api_lineage=req('/v1/cards/'+quote(cid,safe='')+'/lineage')
  sdk_get=sdk.get(cid);sdk_lineage=sdk.lineage(cid);agent_get=call_tool('hapa_card_get',{'card_id':cid},sdk);agent_lineage=call_tool('hapa_card_lineage',{'card_id':cid},sdk)
  cli_get=json.loads(subprocess.run([sys.executable,'-m','hapa_overwind','card-get',cid,'--base-url',url,'--token',TOKEN],cwd=ROOT,env=env,text=True,capture_output=True,check=True).stdout);cli_lineage=json.loads(subprocess.run([sys.executable,'-m','hapa_overwind','card-lineage',cid,'--base-url',url,'--token',TOKEN],cwd=ROOT,env=env,text=True,capture_output=True,check=True).stdout)
  node_code="const C=require('./admin_panel/hapa-card-console.js');(async()=>{const c=new C.Client({baseUrl:process.env.HAPA_OVERWIND_URL,token:process.env.HAPA_OVERWIND_TOKEN});let denied=false;try{await c.mutate('tombstone',process.env.CARD_ID,{},false)}catch(e){denied=true}console.log(JSON.stringify({get:await c.get(process.env.CARD_ID),lineage:await c.lineage(process.env.CARD_ID),denied}))})().catch(e=>{console.error(e);process.exit(1)})"
  ui=json.loads(subprocess.run(['node','-e',node_code],cwd=ROOT,env={**env,'CARD_ID':cid},text=True,capture_output=True,check=True).stdout)
  mcp=subprocess.Popen([sys.executable,'-m','hapa_overwind','card-mcp-serve'],cwd=ROOT,env=env,text=True,stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE)
  calls=[{'jsonrpc':'2.0','id':1,'method':'initialize','params':{}},{'jsonrpc':'2.0','id':2,'method':'tools/list','params':{}},{'jsonrpc':'2.0','id':3,'method':'tools/call','params':{'name':'hapa_card_get','arguments':{'card_id':cid}}},{'jsonrpc':'2.0','id':4,'method':'tools/call','params':{'name':'hapa_card_lineage','arguments':{'card_id':cid}}}]
  out,_=mcp.communicate('\n'.join(json.dumps(x) for x in calls)+'\n',timeout=10);responses=[json.loads(x) for x in out.splitlines()];mcp_get=json.loads(responses[2]['result']['content'][0]['text']);mcp_lineage=json.loads(responses[3]['result']['content'][0]['text'])
  with tempfile.TemporaryDirectory() as td:
   path=Path(td)/'tombstone.json';path.write_text(json.dumps({'origin_node':ORIGIN,'origin_sequence':2,'expected_revision':1,'idempotency_key':'denied','actor':{'id':'parity','type':'system'},'reason':'test'}));denied_cli=subprocess.run([sys.executable,'-m','hapa_overwind','card-mutate','tombstone','--card-id',cid,'--input',str(path),'--base-url',url,'--token',TOKEN,'--origin-node',ORIGIN],cwd=ROOT,env=env,text=True,capture_output=True)
  denied_sdk=denied_agent=False
  try:sdk.mutate('tombstone',{},cid)
  except ValueError:denied_sdk=True
  try:call_tool('hapa_card_mutate',{'operation':'tombstone','card_id':cid,'body':{}},sdk)
  except ValueError:denied_agent=True
  gets=[compact_get(x) for x in [api_get,sdk_get,cli_get,ui['get'],agent_get,mcp_get]];lineages=[compact_lineage(x) for x in [api_lineage,sdk_lineage,cli_lineage,ui['lineage'],agent_lineage,mcp_lineage]];event_count=int(next(x.strip() for x in psql('SELECT count(*) FROM hapa_card_events;',database=db).stdout.splitlines() if x.strip()));dashboard=urlopen(f'{url}/dashboard').read().decode()
  checks={'create_ack':ack['revision']==1 and ack['overwind_watermark']==1 and bool(ack['event_id']),'get_parity':len({json.dumps(x,sort_keys=True) for x in gets})==1,'lineage_parity':len({json.dumps(x,sort_keys=True) for x in lineages})==1,'mcp_tool_catalog':len(responses[1]['result']['tools'])==len(TOOL_DEFINITIONS)>=8,'destructive_confirmation':denied_sdk and denied_agent and ui['denied'] and denied_cli.returncode!=0 and event_count==1,'dashboard_console':'Universal Hapa Card Console' in dashboard and 'HapaCardConsole' in dashboard,'scriptable_metadata':all(x['card_id']==cid and x['revision']==1 and x['event_id']==ack['event_id'] and x['consistency_state']=='authoritative_fallback' for x in gets)}
  report={'ok':all(checks.values()),'checks':checks,'surfaces':['api','cli','browser_ui','python_sdk','agent_tool','mcp'],'golden_get':gets[0],'golden_lineage':lineages[0],'tool_count':len(TOOL_DEFINITIONS),'database_disposition':'dropped_after_test'};print(json.dumps(report,indent=2));return 0 if report['ok'] else 1
 finally:
  if srv:
   srv.terminate()
   try:srv.wait(timeout=5)
   except subprocess.TimeoutExpired:srv.kill()
  dbcmd('dropdb',db)
if __name__=='__main__':raise SystemExit(main())
