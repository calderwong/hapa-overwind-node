"""Audited Card anti-entropy status, replay proof, and checkpoint repair."""
from __future__ import annotations
import hashlib,json,re
from typing import Any,Dict,Mapping,Optional
from .card_contract import canonical_json
from .card_ledger import CardLedgerError,psql

class CardAdminError(RuntimeError):
 def __init__(self,code:str,message:str,status:int=400):super().__init__(message);self.code=code;self.status=status
def _lit(v:str)->str:return "'"+v.replace("'","''")+"'"
def _rows(sql:str,database:Optional[str]=None)->list[str]:
 p=psql(sql,database=database)
 if p.returncode:raise CardAdminError('admin_database_error',p.stderr.strip(),500)
 return [x for x in p.stdout.splitlines() if x.strip()]
def _digest(rows:list[Mapping[str,Any]])->str:return 'sha256:'+hashlib.sha256(''.join(str(x['event_digest']) for x in rows).encode()).hexdigest()
def sync_status(database:Optional[str]=None)->Dict[str,Any]:
 head=int(_rows('SELECT coalesce(max(ledger_position),0) FROM hapa_card_events;',database)[-1]);ledger_rows=[json.loads(x) for x in _rows("SELECT jsonb_build_object('event_digest',event_digest)::text FROM hapa_card_events ORDER BY ledger_position;",database)];ledger_digest=_digest(ledger_rows)
 origins=[json.loads(x) for x in _rows("SELECT jsonb_build_object('origin_node',w.origin_node,'origin_sequence',w.last_origin_sequence,'ledger_position',w.last_ledger_position,'event_id',w.last_event_id,'event_digest',e.event_digest)::text FROM hapa_card_producer_watermarks w JOIN hapa_card_events e ON e.event_id=w.last_event_id ORDER BY w.origin_node;",database)]
 subscribers=[json.loads(x) for x in _rows(f"""WITH subscribers AS (
   SELECT subscriber_id,subscriber_kind kind FROM hapa_card_subscribers WHERE active
   UNION SELECT subscriber_id,'snapshot-delta-client' kind FROM hapa_card_subscription_clients WHERE active
 ) SELECT jsonb_build_object('subscriber_id',s.subscriber_id,'kind',s.kind,'cursor',coalesce(c.last_ledger_position,0),'head',{head},'lag',{head}-coalesce(c.last_ledger_position,0),'oldest_pending_cursor',CASE WHEN coalesce(c.last_ledger_position,0)<{head} THEN coalesce(c.last_ledger_position,0)+1 END,'state',CASE WHEN coalesce(c.last_ledger_position,0)={head} THEN 'current' WHEN coalesce(c.last_ledger_position,0)=0 THEN 'bootstrap_required' ELSE 'lagging' END)::text FROM subscribers s LEFT JOIN hapa_card_subscriber_checkpoints c ON c.subscriber_id=s.subscriber_id AND c.stream_name='hapa-card-events' ORDER BY s.subscriber_id;""",database)]
 for subscriber in subscribers:
  subscriber['prefix_digest']=_digest([json.loads(x) for x in _rows(f"SELECT jsonb_build_object('event_digest',event_digest)::text FROM hapa_card_events WHERE ledger_position<={int(subscriber['cursor'])} ORDER BY ledger_position;",database)])
 conflicts=[json.loads(x) for x in _rows("SELECT jsonb_build_object('conflict_id',conflict_id,'origin_node',origin_node,'origin_sequence',origin_sequence,'card_id',card_id,'event_id',event_id,'reason_code',reason_code,'diagnostics',diagnostics,'status',status,'recorded_at',recorded_at)::text FROM hapa_card_conflicts WHERE status='quarantined' ORDER BY conflict_id;",database)]
 dead=[json.loads(x) for x in _rows("SELECT jsonb_build_object('dead_letter_id',dead_letter_id,'subscriber_id',subscriber_id,'event_id',event_id,'reason_code',reason_code,'attempts',attempts,'recorded_at',recorded_at)::text FROM hapa_card_dead_letters WHERE resolved_at IS NULL ORDER BY dead_letter_id;",database)]
 pending=[json.loads(x) for x in _rows("SELECT jsonb_build_object('subscriber_id',subscriber_id,'outbox_id',outbox_id,'event_id',event_id,'status',status,'attempts',attempts,'available_at',available_at,'last_error',last_error)::text FROM hapa_card_outbox_deliveries WHERE delivered_at IS NULL ORDER BY available_at,outbox_id LIMIT 100;",database)]
 missing=[]
 for item in conflicts:
  if item['reason_code']!='origin_sequence_gap':continue
  match=re.search(r'expected (\d+), received (\d+)',str((item.get('diagnostics') or {}).get('error') or ''))
  expected=int(match.group(1)) if match else next((o['origin_sequence']+1 for o in origins if o['origin_node']==item.get('origin_node')),1)
  attempted=int(match.group(2)) if match else int(item.get('origin_sequence') or expected)
  missing.append({'origin_node':item.get('origin_node'),'range':[expected,attempted-1],'expected_sequence':expected,'attempted_sequence':attempted,'conflict_id':item['conflict_id']})
 return {'ok':not conflicts and not dead and not pending and all(x['lag']==0 for x in subscribers),'schema':'hapa.card.admin-sync-status.v1','ledger':{'head':head,'event_count':len(ledger_rows),'digest':ledger_digest},'origins':origins,'subscribers':subscribers,'oldest_pending':pending[0] if pending else None,'pending':pending,'missing_ranges':missing,'conflicts':conflicts,'dead_letters':dead,'drift':[{'subscriber_id':x['subscriber_id'],'cursor':x['cursor'],'head':head,'lag':x['lag'],'prefix_digest':x['prefix_digest']} for x in subscribers if x['lag'] or (x['cursor']==head and x['prefix_digest']!=ledger_digest)],'admin_action_count':int(_rows('SELECT count(*) FROM hapa_card_admin_actions;',database)[-1]),'consistency_state':'authoritative','serving_backend':'postgres'}
def _record(actor:str,operation:str,scope:str,key:str,request:Mapping[str,Any],result:Mapping[str,Any],database:Optional[str],prefix_sql:str='')->Dict[str,Any]:
 if not actor or not key:raise CardAdminError('admin_identity_required','actor_id and idempotency_key are required',422)
 digest='sha256:'+hashlib.sha256(canonical_json(dict(request)).encode()).hexdigest();raw_request=json.dumps(dict(request),sort_keys=True,separators=(',',':'));raw_result=json.dumps(dict(result),sort_keys=True,separators=(',',':'))
 sql=f"BEGIN;{prefix_sql} SELECT hapa_record_card_admin_action({_lit(actor)},{_lit(operation)},{_lit(scope)},{_lit(key)},{_lit(digest)},{_lit(raw_request)}::jsonb,{_lit(raw_result)}::jsonb)::text;COMMIT;"
 p=psql(sql,database=database)
 if p.returncode:
  if 'admin idempotency key content conflict' in p.stderr:raise CardAdminError('admin_idempotency_conflict','admin idempotency key used with different content',409)
  raise CardAdminError('admin_repair_failed',p.stderr.strip(),409)
 lines=[x for x in p.stdout.splitlines() if x.strip() and x.strip() not in {'BEGIN','COMMIT'}];return json.loads(lines[-1])
def repair(body:Mapping[str,Any],database:Optional[str]=None)->Dict[str,Any]:
 operation=str(body.get('operation') or '');actor=str(body.get('actor_id') or '');key=str(body.get('idempotency_key') or '');subscriber=str(body.get('subscriber_id') or '');start=int(body.get('start') or 0);end=int(body.get('end') or 0)
 if operation not in {'replay_range','acknowledge_subscriber','attest_origin_range','resolve_conflict','requeue_dead_letter'}:raise CardAdminError('unsupported_admin_operation',operation,400)
 if operation=='resolve_conflict':
  conflict_id=int(body.get('conflict_id') or 0);resolution=str(body.get('resolution_event_id') or '')
  if conflict_id<1 or not resolution:raise CardAdminError('conflict_resolution_required','conflict_id and resolution_event_id are required',422)
  found=_rows(f"SELECT count(*) FROM hapa_card_conflicts c WHERE c.conflict_id={conflict_id} AND c.status='quarantined' AND EXISTS(SELECT 1 FROM hapa_card_events e WHERE e.event_id={_lit(resolution)});",database)
  if int(found[-1])!=1:raise CardAdminError('conflict_resolution_invalid','open conflict or resolution event not found',409)
  result={'ok':True,'schema':'hapa.card.admin-repair.v1','operation':operation,'scope':f'conflict:{conflict_id}','conflict_id':conflict_id,'resolution_event_id':resolution,'ledger_mutated':False}
  prefix=f"UPDATE hapa_card_conflicts SET status='resolved',resolved_by_event_id={_lit(resolution)} WHERE conflict_id={conflict_id} AND status='quarantined';"
  return _record(actor,operation,result['scope'],key,body,result,database,prefix)
 if operation=='requeue_dead_letter':
  dead_id=int(body.get('dead_letter_id') or 0)
  found=[json.loads(x) for x in _rows(f"SELECT jsonb_build_object('subscriber_id',subscriber_id,'event_id',event_id)::text FROM hapa_card_dead_letters WHERE dead_letter_id={dead_id} AND resolved_at IS NULL;",database)]
  if not found:raise CardAdminError('dead_letter_not_found','open dead letter not found',404)
  item=found[0];result={'ok':True,'schema':'hapa.card.admin-repair.v1','operation':operation,'scope':f'dead-letter:{dead_id}','dead_letter_id':dead_id,'event_id':item['event_id'],'ledger_mutated':False}
  prefix=f"UPDATE hapa_card_outbox_deliveries SET status='retry',available_at=now(),leased_by=NULL,lease_expires_at=NULL,last_error=NULL,updated_at=now() WHERE subscriber_id={_lit(item['subscriber_id'])} AND event_id={_lit(item['event_id'])};UPDATE hapa_card_dead_letters SET resolved_at=now() WHERE dead_letter_id={dead_id} AND resolved_at IS NULL;"
  return _record(actor,operation,result['scope'],key,body,result,database,prefix)
 if start<1 or end<start or end-start+1>500:raise CardAdminError('invalid_repair_range','range must contain 1..500 events',422)
 if operation=='attest_origin_range':where=f"origin_node={_lit(str(body.get('origin_node') or ''))} AND origin_sequence BETWEEN {start} AND {end}"
 else:where=f"ledger_position BETWEEN {start} AND {end}"
 rows=[json.loads(x) for x in _rows(f"SELECT jsonb_build_object('cursor',ledger_position,'event_id',event_id,'event_digest',event_digest,'card_id',card_id,'origin_node',origin_node,'origin_sequence',origin_sequence)::text FROM hapa_card_events WHERE {where} ORDER BY ledger_position;",database)]
 if len(rows)!=end-start+1:raise CardAdminError('repair_range_incomplete','requested range is not complete in the immutable ledger',409)
 range_digest=_digest(rows);result={'ok':True,'schema':'hapa.card.admin-repair.v1','operation':operation,'scope':subscriber or str(body.get('origin_node') or ''),'range':[start,end],'range_digest':range_digest,'events':rows if operation=='replay_range' else [],'event_count':len(rows),'ledger_mutated':False}
 prefix=''
 if operation=='acknowledge_subscriber':
  if not subscriber:raise CardAdminError('subscriber_required','subscriber_id is required',422)
  supplied=str(body.get('range_digest') or '')
  if supplied!=range_digest:raise CardAdminError('repair_digest_mismatch','supplied replay digest does not match ledger range',409)
  last=rows[-1];state=json.dumps({'repair':True,'range':[start,end],'range_digest':range_digest,'actor_id':actor},separators=(',',':'))
  prefix=f"INSERT INTO hapa_card_subscriber_checkpoints(subscriber_id,stream_name,last_ledger_position,last_event_id,state,updated_at) VALUES({_lit(subscriber)},'hapa-card-events',{end},{_lit(last['event_id'])},{_lit(state)}::jsonb,now()) ON CONFLICT(subscriber_id,stream_name) DO UPDATE SET last_ledger_position=GREATEST(hapa_card_subscriber_checkpoints.last_ledger_position,excluded.last_ledger_position),last_event_id=CASE WHEN excluded.last_ledger_position>=hapa_card_subscriber_checkpoints.last_ledger_position THEN excluded.last_event_id ELSE hapa_card_subscriber_checkpoints.last_event_id END,state=excluded.state,updated_at=now();"
 return _record(actor,operation,result['scope'],key,body,result,database,prefix)
