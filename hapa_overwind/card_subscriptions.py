"""Consistent Card snapshots and cursor-based subscriber deltas."""
from __future__ import annotations
import base64,json
from datetime import datetime,timedelta,timezone
from typing import Any,Dict,Optional
from .card_ledger import CardLedgerError,psql

SCHEMA='hapa.card.subscription.v1'; MAX_BATCH=500; DEFAULT_BACKPRESSURE=5000
class SubscriptionError(ValueError):
 def __init__(self,code:str,message:str,status:int=400,detail:Optional[Dict[str,Any]]=None): super().__init__(message); self.code=code; self.status=status; self.detail=detail or {}
def _lit(v:str)->str: return "'"+v.replace("'","''")+"'"
def _rows(sql:str,database=None)->list[str]:
 p=psql(sql,database=database)
 if p.returncode: raise CardLedgerError(p.stderr.strip())
 return [x for x in p.stdout.splitlines() if x.strip()]
def _json(sql:str,database=None)->Any:
 lines=_rows(sql,database); return json.loads(lines[-1]) if lines else None
def _token(payload:Dict[str,Any])->str: return base64.urlsafe_b64encode(json.dumps(payload,separators=(',',':')).encode()).decode().rstrip('=')
def _decode(token:str)->Dict[str,Any]:
 try: data=json.loads(base64.urlsafe_b64decode(token+'='*(-len(token)%4)))
 except Exception as exc: raise SubscriptionError('invalid_cursor','Cursor is malformed.',400) from exc
 if datetime.fromisoformat(data['expires_at'].replace('Z','+00:00'))<datetime.now(timezone.utc): raise SubscriptionError('cursor_expired','Snapshot cursor expired; restart bootstrap.',410,{'snapshot_required':True})
 return data
def _limit(value:int)->int:
 if value<1: raise SubscriptionError('invalid_limit','limit must be positive')
 return min(value,MAX_BATCH)
def _subscriber(value:str)->str:
 value=str(value or '').strip()
 if not value: raise SubscriptionError('subscriber_required','subscriber_id is required')
 return value
def ensure_schema(database=None)->None:
 sql="""CREATE TABLE IF NOT EXISTS hapa_card_subscription_clients(
  subscriber_id TEXT PRIMARY KEY,active BOOLEAN NOT NULL DEFAULT true,max_batch INTEGER NOT NULL DEFAULT 100,
  backpressure_threshold INTEGER NOT NULL DEFAULT 5000,config JSONB NOT NULL DEFAULT '{}'::jsonb,created_at TIMESTAMPTZ NOT NULL DEFAULT now(),updated_at TIMESTAMPTZ NOT NULL DEFAULT now());"""
 p=psql(sql,database=database)
 if p.returncode: raise CardLedgerError(p.stderr.strip())
def register_subscriber(subscriber_id:str,max_batch:int=100,backpressure_threshold:int=DEFAULT_BACKPRESSURE,config:Optional[Dict[str,Any]]=None,database=None)->Dict[str,Any]:
 ensure_schema(database); subscriber_id=_subscriber(subscriber_id); max_batch=_limit(max_batch)
 return _json(f"""INSERT INTO hapa_card_subscription_clients(subscriber_id,max_batch,backpressure_threshold,config,updated_at)
 VALUES({_lit(subscriber_id)},{max_batch},{max(1,int(backpressure_threshold))},{_lit(json.dumps(config or {}))}::jsonb,now())
 ON CONFLICT(subscriber_id) DO UPDATE SET active=true,max_batch=excluded.max_batch,backpressure_threshold=excluded.backpressure_threshold,config=excluded.config,updated_at=now();
 SELECT jsonb_build_object('ok',true,'schema','{SCHEMA}','subscriber_id',{_lit(subscriber_id)},'max_batch',{max_batch},'backpressure_threshold',{max(1,int(backpressure_threshold))})::text;""",database)
def snapshot(subscriber_id:str,limit:int=100,cursor:str='',ttl_seconds:int=900,database=None)->Dict[str,Any]:
 ensure_schema(database); subscriber_id=_subscriber(subscriber_id); limit=_limit(limit)
 if cursor:
  state=_decode(cursor)
  if state.get('subscriber_id')!=subscriber_id or state.get('kind')!='snapshot': raise SubscriptionError('cursor_scope_mismatch','Cursor does not belong to this subscriber/snapshot.',409)
  watermark=int(state['watermark']); after=str(state.get('after') or ''); expires=state['expires_at']
 else:
  watermark=int(_rows('SELECT coalesce(max(ledger_position),0) FROM hapa_card_events;',database)[-1]); after=''
  expires=(datetime.now(timezone.utc)+timedelta(seconds=max(1,ttl_seconds))).isoformat().replace('+00:00','Z')
 sql=f"""SELECT jsonb_build_object('card_id',h.card_id,'revision',h.revision,'event_id',h.head_event_id,'event_digest',h.head_event_digest,
  'state',h.state,'origin_node',h.origin_node,'title',h.title,'summary',h.summary,'card',h.card_json,'watermark',{watermark})::text
  FROM hapa_card_heads h JOIN hapa_card_events e ON e.event_id=h.head_event_id
  WHERE h.card_id>{_lit(after)} AND e.ledger_position<={watermark} ORDER BY h.card_id LIMIT {limit+1};"""
 rows=[json.loads(x) for x in _rows(sql,database)]; more=len(rows)>limit; items=rows[:limit]
 next_cursor=_token({'kind':'snapshot','subscriber_id':subscriber_id,'watermark':watermark,'after':items[-1]['card_id'],'expires_at':expires}) if more and items else None
 return {'ok':True,'schema':SCHEMA,'kind':'snapshot','subscriber_id':subscriber_id,'watermark':watermark,'items':items,'count':len(items),'complete':not more,'next_cursor':next_cursor,'expires_at':expires,'consistency':'postgres_repeatable_watermark'}
def deltas(subscriber_id:str,after:int,limit:int=100,database=None)->Dict[str,Any]:
 ensure_schema(database); subscriber_id=_subscriber(subscriber_id); limit=_limit(limit); head=int(_rows('SELECT coalesce(max(ledger_position),0) FROM hapa_card_events;',database)[-1])
 if after<0: raise SubscriptionError('invalid_cursor','after must be non-negative')
 if after>head: raise SubscriptionError('cursor_ahead','Subscriber cursor is ahead of Overwind.',409,{'head':head,'snapshot_required':True})
 floor=int(_rows('SELECT coalesce(min(ledger_position),1) FROM hapa_card_events;',database)[-1])
 if after and after<floor-1: raise SubscriptionError('missing_range','Requested cursor is older than retained replay range.',410,{'retention_floor':floor,'missing_range':[after+1,floor-1],'snapshot_required':True})
 client=_json(f"SELECT coalesce((SELECT jsonb_build_object('max_batch',max_batch,'backpressure_threshold',backpressure_threshold) FROM hapa_card_subscription_clients WHERE subscriber_id={_lit(subscriber_id)}),'{{\"max_batch\":100,\"backpressure_threshold\":5000}}'::jsonb)::text;",database)
 limit=min(limit,int(client['max_batch'])); lag=head-after
 sql=f"""SELECT jsonb_build_object('cursor',ledger_position,'event_id',event_id,'card_id',card_id,'event_type',event_type,'event',payload)::text
 FROM hapa_card_outbox WHERE ledger_position>{after} ORDER BY ledger_position LIMIT {limit};"""
 items=[json.loads(x) for x in _rows(sql,database)]; next_cursor=int(items[-1]['cursor']) if items else after
 return {'ok':True,'schema':SCHEMA,'kind':'delta','subscriber_id':subscriber_id,'after':after,'head':head,'lag':lag,'items':items,'count':len(items),
  'next_cursor':next_cursor,'has_more':next_cursor<head,'state':'backpressured' if lag>int(client['backpressure_threshold']) else 'streaming',
  'backpressure':{'threshold':int(client['backpressure_threshold']),'max_batch':int(client['max_batch']),'requested_limit':limit},'replay_authority':'postgres'}
def acknowledge(subscriber_id:str,cursor:int,event_id:str,database=None)->Dict[str,Any]:
 ensure_schema(database); subscriber_id=_subscriber(subscriber_id)
 row=_json(f"SELECT coalesce((SELECT jsonb_build_object('event_id',event_id,'head',(SELECT max(ledger_position) FROM hapa_card_events)) FROM hapa_card_events WHERE ledger_position={int(cursor)}),'null'::jsonb)::text;",database)
 if not row or row['event_id']!=event_id: raise SubscriptionError('ack_mismatch','Cursor/event acknowledgement does not match the ledger.',409)
 return _json(f"""INSERT INTO hapa_card_subscriber_checkpoints(subscriber_id,stream_name,last_ledger_position,last_event_id,state,updated_at)
 VALUES({_lit(subscriber_id)},'hapa-card-events',{int(cursor)},{_lit(event_id)},'{{"acknowledged":true}}'::jsonb,now())
 ON CONFLICT(subscriber_id,stream_name) DO UPDATE SET last_ledger_position=GREATEST(hapa_card_subscriber_checkpoints.last_ledger_position,excluded.last_ledger_position),
 last_event_id=CASE WHEN excluded.last_ledger_position>=hapa_card_subscriber_checkpoints.last_ledger_position THEN excluded.last_event_id ELSE hapa_card_subscriber_checkpoints.last_event_id END,state=excluded.state,updated_at=now();
 SELECT jsonb_build_object('ok',true,'schema','{SCHEMA}','subscriber_id',{_lit(subscriber_id)},'acknowledged_cursor',(SELECT last_ledger_position FROM hapa_card_subscriber_checkpoints WHERE subscriber_id={_lit(subscriber_id)} AND stream_name='hapa-card-events'),'head',{int(row['head'])})::text;""",database)
def subscription_status(subscriber_id:str,database=None)->Dict[str,Any]:
 ensure_schema(database); subscriber_id=_subscriber(subscriber_id)
 return _json(f"""WITH state AS (SELECT coalesce((SELECT last_ledger_position FROM hapa_card_subscriber_checkpoints WHERE subscriber_id={_lit(subscriber_id)} AND stream_name='hapa-card-events'),0) cursor,
  coalesce((SELECT max(ledger_position) FROM hapa_card_events),0) head)
 SELECT jsonb_build_object('ok',true,'schema','{SCHEMA}','subscriber_id',{_lit(subscriber_id)},'cursor',cursor,'head',head,'lag',head-cursor,
  'state',CASE WHEN cursor=0 THEN 'bootstrap_required' WHEN cursor=head THEN 'current' ELSE 'lagging' END,
  'oldest_pending_cursor',CASE WHEN cursor<head THEN cursor+1 ELSE null END,'missing_ranges','[]'::jsonb,'replay_authority','postgres')::text FROM state;""",database)
def repair_range(subscriber_id:str,start:int,end:int,database=None)->Dict[str,Any]:
 subscriber_id=_subscriber(subscriber_id)
 if start<1 or end<start or end-start+1>MAX_BATCH: raise SubscriptionError('invalid_repair_range',f'repair range must contain 1..{MAX_BATCH} events')
 head=int(_rows('SELECT coalesce(max(ledger_position),0) FROM hapa_card_events;',database)[-1])
 if end>head: raise SubscriptionError('repair_range_ahead','Repair range exceeds ledger head.',409,{'head':head})
 items=[json.loads(x) for x in _rows(f"SELECT jsonb_build_object('cursor',ledger_position,'event_id',event_id,'card_id',card_id,'event_type',event_type,'event',payload)::text FROM hapa_card_outbox WHERE ledger_position BETWEEN {start} AND {end} ORDER BY ledger_position;",database)]
 missing=sorted(set(range(start,end+1))-set(int(x['cursor']) for x in items))
 return {'ok':not missing,'schema':SCHEMA,'kind':'repair','subscriber_id':subscriber_id,'range':[start,end],'items':items,'missing':missing,'state':'complete' if not missing else 'degraded','replay_authority':'postgres'}
