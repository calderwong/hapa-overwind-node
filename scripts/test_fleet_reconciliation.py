#!/usr/bin/env python3
from __future__ import annotations
import json,sqlite3,subprocess,sys
from pathlib import Path
from urllib.request import Request,urlopen
ROOT=Path(__file__).resolve().parents[1]; sys.path.insert(0,str(ROOT))
from hapa_overwind.card_ledger import psql  # noqa:E402

EXPECTED={'hapa-anvil-node':10,'hapa-avatar-builder':1512,'hapa-catalog-node':2032,'hapa-dev-proto':1947,
 'hapa-lore-node':21,'hapa-second-brain':7428,'hapa-second-brain-agent-notes':45}
SPOOLS={
 'hapa-catalog-node':(Path.home()/'Library/Application Support/HapaCatalog/data/overwind-card-origin.sqlite3','SELECT event_id,event_digest FROM card_events ORDER BY origin_sequence'),
 'hapa-dev-proto':(Path.home()/'.hapa-overwind/backfill-origins/hapa-dev-proto.sqlite3','SELECT event_id,event_digest,state FROM card_outbox ORDER BY origin_sequence'),
 'hapa-avatar-builder':(Path.home()/'.hapa-overwind/backfill-origins/hapa-avatar-builder-v3.sqlite3','SELECT event_id,event_digest,state FROM card_outbox ORDER BY origin_sequence'),
 'hapa-anvil-node':(Path.home()/'.hapa-overwind/fleet-origins/hapa-anvil-node.sqlite3','SELECT event_id,event_digest,state FROM card_outbox ORDER BY origin_sequence'),
 'hapa-lore-node':(Path.home()/'.hapa-overwind/fleet-origins/hapa-lore-node.sqlite3','SELECT event_id,event_digest,state FROM card_outbox ORDER BY origin_sequence'),
 'hapa-second-brain':(Path.home()/'.hapa-overwind/fleet-origins/hapa-second-brain.sqlite3','SELECT event_id,event_digest,state FROM card_outbox ORDER BY origin_sequence'),
 'hapa-second-brain-agent-notes':(Path.home()/'.hapa-overwind/fleet-origins/hapa-second-brain-agent-notes.sqlite3','SELECT event_id,event_digest,state FROM card_outbox ORDER BY origin_sequence')}
def pg(sql):
 p=psql(sql)
 if p.returncode: raise RuntimeError(p.stderr)
 return [line for line in p.stdout.splitlines() if line.strip()]
def es_rows():
 rows=[]; after=None
 while True:
  body={'size':1000,'sort':[{'card_id':'asc'}],'_source':['card_id','revision','event_digest','tombstoned'],'query':{'match_all':{}}}
  if after: body['search_after']=after
  req=Request('http://127.0.0.1:9200/hapa_cards_current/_search',data=json.dumps(body).encode(),method='POST',headers={'Content-Type':'application/json'})
  with urlopen(req,timeout=60) as response: hits=json.load(response)['hits']['hits']
  if not hits: break
  rows.extend(hit['_source'] for hit in hits); after=hits[-1]['sort']
 return rows
def main():
 pg_rows={}
 for raw in pg("SELECT jsonb_build_object('origin',origin_node,'event_id',event_id,'digest',event_digest)::text FROM hapa_card_events ORDER BY origin_node,origin_sequence;"):
  item=json.loads(raw); pg_rows.setdefault(item['origin'],[]).append((item['event_id'],item['digest']))
 local={}; local_stats={}
 for origin,(path,sql) in SPOOLS.items():
  db=sqlite3.connect(path); rows=db.execute(sql).fetchall(); db.close()
  acknowledged=[(row[0],row[1]) for row in rows if len(row)==2 or row[2]=='acknowledged']
  local[origin]=acknowledged
  local_stats[origin]={'local_events':len(rows),'acknowledged':len(acknowledged),'pending_source_events':len(rows)-len(acknowledged)}
 origin_parity={origin:{'released_prefix':EXPECTED[origin],**local_stats[origin],'ledger':len(pg_rows.get(origin,[])),'digest_chain_match':local[origin]==pg_rows.get(origin,[])} for origin in EXPECTED}
 heads={}
 for raw in pg("SELECT jsonb_build_object('card_id',card_id,'revision',revision,'event_digest',head_event_digest,'tombstoned',(state='tombstoned'))::text FROM hapa_card_heads ORDER BY card_id;"):
  item=json.loads(raw); heads[item['card_id']]=item
 redis_keys=subprocess.run(['/opt/homebrew/bin/redis-cli','--scan','--pattern','hapa:card:relay:head:*'],text=True,capture_output=True,check=True).stdout.splitlines()
 redis={}
 for start in range(0,len(redis_keys),500):
  vals=json.loads(subprocess.run(['/opt/homebrew/bin/redis-cli','--json','MGET',*redis_keys[start:start+500]],text=True,capture_output=True,check=True).stdout)
  for raw in vals:
   if raw:
    item=json.loads(raw); redis[item['card_id']]={'card_id':item['card_id'],'revision':item['revision'],'event_digest':item['event_digest'],'tombstoned':item['tombstoned']}
 elastic={item['card_id']:item for item in es_rows()}
 summary=json.loads(pg("""SELECT jsonb_build_object('events',(SELECT count(*) FROM hapa_card_events),'heads',(SELECT count(*) FROM hapa_card_heads),
  'receipts',(SELECT count(*) FROM hapa_card_receipts),'feed',(SELECT count(*) FROM hapa_card_feed_events WHERE subscriber_id='card-feed'),
  'unresolved_conflicts',(SELECT count(*) FROM hapa_card_conflicts WHERE status='quarantined'),
  'dead_letters',(SELECT count(*) FROM hapa_card_dead_letters WHERE resolved_at IS NULL),
  'pending_deliveries',(SELECT count(*) FROM hapa_card_outbox_deliveries WHERE delivered_at IS NULL),
  'checkpoints',(SELECT jsonb_object_agg(subscriber_id,last_ledger_position) FROM hapa_card_subscriber_checkpoints WHERE stream_name='hapa-card-events'))::text;""")[-1])
 compact=lambda item:{'card_id':item['card_id'],'revision':item['revision'],'event_digest':item['event_digest'],'tombstoned':item['tombstoned']}
 redis_match=len(redis)==len(heads) and all(redis.get(k)==compact(v) for k,v in heads.items())
 es_match=len(elastic)==len(heads) and all(elastic.get(k)==compact(v) for k,v in heads.items())
 origins_ok=all(v['acknowledged']==v['ledger']==v['released_prefix'] and v['digest_chain_match'] for v in origin_parity.values())
 counts_ok=summary['events']==summary['heads']==summary['receipts']==summary['feed']==sum(EXPECTED.values()) and all(v==summary['events'] for v in summary['checkpoints'].values())
 report={'ok':origins_ok and counts_ok and redis_match and es_match and summary['unresolved_conflicts']==summary['dead_letters']==summary['pending_deliveries']==0,
  'origin_parity':origin_parity,'summary':summary,'redis':{'heads':len(redis),'matches_postgres':redis_match},
  'elasticsearch':{'heads':len(elastic),'matches_postgres':es_match},
  'retired_populations':{'dev_proto_hell_week_projection':{'observed':1909,'active':0,'status':'retired_rebuildable_duplicate'}},
  'total_source_heads':sum(EXPECTED.values())}
 print(json.dumps(report,indent=2)); return 0 if report['ok'] else 1
if __name__=='__main__': raise SystemExit(main())
