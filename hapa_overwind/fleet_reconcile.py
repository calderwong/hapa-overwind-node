"""Efficient full-fleet reconciliation for Card serving projections."""
from __future__ import annotations
import hashlib,json,subprocess,time
from datetime import datetime,timezone
from typing import Any,Dict,Iterable
from urllib.request import Request,urlopen

from .card_contract import canonical_json
from .card_ledger import CardLedgerError,psql
from .card_redis import REDIS_CLI,DEFAULT_HEAD_TTL_SECONDS,DEFAULT_STREAM_MAXLEN,redis_card_plane_status
from .card_search import ES_URL,ensure_card_index

PREFIX='hapa:card:relay'
SUBSCRIBERS=('redis-card-plane','elasticsearch-card-index','card-feed')

def _literal(value:str)->str: return "'"+value.replace("'","''")+"'"
def _lines(sql:str)->list[str]:
 p=psql(sql)
 if p.returncode: raise CardLedgerError(p.stderr.strip())
 return [line for line in p.stdout.splitlines() if line.strip()]
def _json(sql:str)->Any:
 lines=_lines(sql); return json.loads(lines[-1]) if lines else None
def _resp(parts:Iterable[Any])->bytes:
 values=[str(v).encode() for v in parts]; out=[f'*{len(values)}\r\n'.encode()]
 for value in values: out.extend([f'${len(value)}\r\n'.encode(),value,b'\r\n'])
 return b''.join(out)

def rebuild_redis(prefix:str=PREFIX)->Dict[str,Any]:
 keys=subprocess.run([REDIS_CLI,'--scan','--pattern',f'{prefix}:*'],text=True,capture_output=True,check=True).stdout.splitlines()
 for start in range(0,len(keys),500):
  subprocess.run([REDIS_CLI,'UNLINK',*keys[start:start+500]],text=True,capture_output=True,check=True)
 rows=_lines("""SELECT jsonb_build_object('event_id',o.event_id,'card_id',o.card_id,'ledger_position',o.ledger_position,
    'event_type',o.event_type,'revision',(o.payload->'revision'->>'resulting')::bigint,'event_digest',o.payload->'digests'->>'event',
    'origin_node',o.payload->'origin'->>'node','updated_at',o.payload->>'received_at')::text
    FROM hapa_card_outbox o ORDER BY o.ledger_position;""")
 commands=[]
 for raw in rows:
  item=json.loads(raw); card=item['card_id']; position=int(item['ledger_position']); tomb=item['event_type']=='card.tombstoned'
  packet={'schema':'hapa.card.redis-hot-head.v1','card_id':card,'event_id':item['event_id'],'committed_ledger_position':position,
    'revision':int(item['revision']),'event_digest':item['event_digest'],'event_type':item['event_type'],'origin_node':item['origin_node'],
    'updated_at':item['updated_at'],'tombstoned':tomb}
  head=canonical_json(packet)
  commands.extend([
    _resp(['SET',f'{prefix}:effect:{item["event_id"]}',card,'EX',DEFAULT_HEAD_TTL_SECONDS]),
    _resp(['SET',f'{prefix}:head:{card}',head,'EX',DEFAULT_HEAD_TTL_SECONDS]),
    _resp(['SET',f'{prefix}:version:{card}',position,'EX',DEFAULT_HEAD_TTL_SECONDS]),
    _resp(['ZADD',f'{prefix}:index:ledger',position,card]),_resp(['ZADD',f'{prefix}:index:revision',packet['revision'],card]),
    _resp(['SADD',f'{prefix}:cards:tombstoned' if tomb else f'{prefix}:cards:active',card]),
    _resp(['XADD',f'{prefix}:stream','MAXLEN','~',DEFAULT_STREAM_MAXLEN,'*','event_id',item['event_id'],'card_id',card,'ledger_position',position,'payload',head])])
 proc=subprocess.run([REDIS_CLI,'--pipe'],input=b''.join(commands),capture_output=True,check=False)
 if proc.returncode: raise RuntimeError(proc.stderr.decode(errors='replace'))
 status=redis_card_plane_status(prefix,key_budget=1000000)
 return {'ok':status['ok'] and not status['missing_heads'] and not status['stale_heads'],'events':len(rows),'pipe':proc.stdout.decode().strip(),'status':status}

def _es(method:str,path:str,body:bytes|None=None,content_type='application/json')->Any:
 req=Request(ES_URL+path,data=body,method=method,headers={'Content-Type':content_type})
 with urlopen(req,timeout=120) as response:
  raw=response.read(); return json.loads(raw) if raw else {'ok':True}

def _documents()->list[Dict[str,Any]]:
 sql="""SELECT jsonb_build_object('schema','hapa.card.elasticsearch-document.v1','card_id',h.card_id,'title',h.title,'summary',h.summary,
   'card_type',coalesce(h.card_json->>'card_type','unknown'),'source',h.origin_node,'owner',coalesce(h.card_json->>'owner',''),
   'actor',coalesce(h.card_json->>'actor',''),'status',h.state,'visibility',coalesce(h.card_json->>'visibility',e.visibility),
   'tags',coalesce(h.card_json->'tags',h.card_json->'content'->'authoritative'->'tags','[]'::jsonb),'updated_at',h.updated_at,
   'revision',h.revision,'ledger_position',e.ledger_position,'event_id',h.head_event_id,'event_digest',h.head_event_digest,
   'tombstoned',(h.state='tombstoned'),'comment_count',(SELECT count(*) FROM hapa_card_comments c WHERE c.card_id=h.card_id),
   'parent_ids',coalesce((SELECT jsonb_agg(r.source_card_id ORDER BY r.source_card_id) FROM hapa_card_relationships r WHERE r.active AND r.relationship_type='parent_of' AND r.target_card_id=h.card_id),'[]'::jsonb),
   'child_ids',coalesce((SELECT jsonb_agg(r.target_card_id ORDER BY r.target_card_id) FROM hapa_card_relationships r WHERE r.active AND r.relationship_type='parent_of' AND r.source_card_id=h.card_id),'[]'::jsonb),
   'ancestor_ids','[]'::jsonb,'provenance',coalesce(h.card_json->'provenance','{}'::jsonb))::text
   FROM hapa_card_heads h JOIN hapa_card_events e ON e.event_id=h.head_event_id ORDER BY h.card_id;"""
 return [json.loads(line) for line in _lines(sql)]

def rebuild_elasticsearch()->Dict[str,Any]:
 index='hapa_cards_v1_reconcile_'+datetime.now(timezone.utc).strftime('%Y%m%d%H%M%S')
 ensure_card_index(index); docs=_documents(); errors=[]
 for start in range(0,len(docs),500):
  body=[]
  for doc in docs[start:start+500]:
   body.append(json.dumps({'index':{'_index':index,'_id':doc['card_id']}})); body.append(json.dumps(doc,separators=(',',':')))
  result=_es('POST','/_bulk?refresh=false',('\n'.join(body)+'\n').encode(),'application/x-ndjson')
  if result.get('errors'):
   errors.extend(item for item in result.get('items',[]) if item.get('index',{}).get('error'))
 _es('POST',f'/{index}/_refresh')
 try: aliases=_es('GET','/_alias/hapa_cards_current'); old=list(aliases)
 except Exception: old=[]
 actions=[{'remove':{'index':name,'alias':'hapa_cards_current'}} for name in old]+[{'add':{'index':index,'alias':'hapa_cards_current'}}]
 _es('POST','/_aliases',json.dumps({'actions':actions}).encode())
 count=_es('GET',f'/{index}/_count')['count']
 return {'ok':not errors and count==len(docs),'index':index,'alias':'hapa_cards_current','documents':count,'expected':len(docs),'errors':errors[:20],'replaced_indices':old}

def rebuild_feed_and_checkpoints(es_index:str)->Dict[str,Any]:
 sql=f"""
  INSERT INTO hapa_card_feed_events(subscriber_id,event_id,outbox_id,ledger_position,card_id,event_type,event_json,created_at)
  SELECT 'card-feed',event_id,outbox_id,ledger_position,card_id,event_type,payload,(payload->>'received_at')::timestamptz FROM hapa_card_outbox
  ON CONFLICT(subscriber_id,event_id) DO NOTHING;
  UPDATE hapa_card_subscribers SET config=jsonb_build_object('index',{_literal(es_index)}),updated_at=now() WHERE subscriber_id='elasticsearch-card-index';
  INSERT INTO hapa_card_delivery_effects(subscriber_id,event_id,outbox_id,effect_digest,effect_ref)
  SELECT d.subscriber_id,o.event_id,o.outbox_id,o.payload->'digests'->>'event',
    CASE d.subscriber_id WHEN 'redis-card-plane' THEN 'redis:{PREFIX}:head:'||o.card_id WHEN 'elasticsearch-card-index' THEN 'elasticsearch:{es_index}:'||o.card_id ELSE 'feed:card-feed:'||o.event_id END
  FROM hapa_card_outbox_deliveries d JOIN hapa_card_outbox o USING(outbox_id)
  ON CONFLICT(subscriber_id,event_id) DO NOTHING;
  UPDATE hapa_card_outbox_deliveries SET status='delivered',delivered_at=coalesce(delivered_at,now()),last_error=NULL,leased_by=NULL,lease_expires_at=NULL,updated_at=now();
  INSERT INTO hapa_card_subscriber_checkpoints(subscriber_id,stream_name,last_ledger_position,last_event_id,state,updated_at)
  SELECT s.subscriber_id,'hapa-card-events',max(o.ledger_position),(array_agg(o.event_id ORDER BY o.ledger_position DESC))[1],jsonb_build_object('reconciled',true),now()
  FROM hapa_card_subscribers s CROSS JOIN hapa_card_outbox o WHERE s.active GROUP BY s.subscriber_id
  ON CONFLICT(subscriber_id,stream_name) DO UPDATE SET last_ledger_position=excluded.last_ledger_position,last_event_id=excluded.last_event_id,state=excluded.state,updated_at=excluded.updated_at;
  UPDATE hapa_card_outbox o SET status='delivered',delivered_at=now(),last_error=NULL WHERE NOT EXISTS(
    SELECT 1 FROM hapa_card_outbox_deliveries d WHERE d.outbox_id=o.outbox_id AND d.delivered_at IS NULL);
  SELECT jsonb_build_object('events',(SELECT count(*) FROM hapa_card_events),'heads',(SELECT count(*) FROM hapa_card_heads),
    'receipts',(SELECT count(*) FROM hapa_card_receipts),'outbox',(SELECT count(*) FROM hapa_card_outbox),
    'feed',(SELECT count(*) FROM hapa_card_feed_events WHERE subscriber_id='card-feed'),
    'pending_deliveries',(SELECT count(*) FROM hapa_card_outbox_deliveries WHERE delivered_at IS NULL),
    'checkpoints',(SELECT jsonb_object_agg(subscriber_id,last_ledger_position) FROM hapa_card_subscriber_checkpoints WHERE stream_name='hapa-card-events'))::text;
  """
 return _json(sql)

def reconcile_serving()->Dict[str,Any]:
 redis=rebuild_redis(); elasticsearch=rebuild_elasticsearch(); postgres=rebuild_feed_and_checkpoints(elasticsearch['index'])
 ok=redis['ok'] and elasticsearch['ok'] and postgres['events']==postgres['heads']==postgres['receipts']==postgres['outbox']==postgres['feed'] and postgres['pending_deliveries']==0 and all(v==postgres['events'] for v in postgres['checkpoints'].values())
 return {'ok':ok,'schema':'hapa.card.fleet-serving-reconciliation.v1','postgres':postgres,'redis':redis,'elasticsearch':elasticsearch,'reconciled_at':datetime.now(timezone.utc).isoformat()}
