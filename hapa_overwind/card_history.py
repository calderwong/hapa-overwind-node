"""Stable immutable Card history, temporal reconstruction, and comment projections."""
from __future__ import annotations
import base64,hashlib,json
from typing import Any,Dict,Optional
from .card_ledger import CardLedgerError,psql

def _lit(v:str)->str:return "'"+v.replace("'","''")+"'"
def _rows(sql:str,database:Optional[str]=None)->list[str]:
 p=psql(sql,database=database)
 if p.returncode:raise CardLedgerError(p.stderr.strip())
 return [x for x in p.stdout.splitlines() if x.strip()]
def _token(data:Dict[str,Any])->str:return base64.urlsafe_b64encode(json.dumps(data,separators=(',',':')).encode()).decode().rstrip('=')
def _untoken(value:str)->Dict[str,Any]:
 try:return json.loads(base64.urlsafe_b64decode(value+'='*(-len(value)%4)))
 except Exception as exc:raise ValueError('invalid history cursor') from exc
def _boundary(card_id:str,event_id:str='',at:str='',database:Optional[str]=None)->int:
 where=f"card_id={_lit(card_id)}"
 if event_id:where+=f" AND ledger_position<=(SELECT ledger_position FROM hapa_card_events WHERE event_id={_lit(event_id)} AND card_id={_lit(card_id)})"
 if at:where+=f" AND occurred_at<={_lit(at)}::timestamptz"
 raw=_rows(f"SELECT coalesce(max(ledger_position),0) FROM hapa_card_events WHERE {where};",database)
 value=int(raw[-1] or 0)
 if not value:raise CardLedgerError(f'Card history not found at requested boundary: {card_id}')
 return value
def _event_rows(card_id:str,watermark:int,database:Optional[str]=None)->list[Dict[str,Any]]:
 sql=f"SELECT jsonb_build_object('ledger_position',ledger_position,'event_id',event_id,'event_type',event_type,'revision',resulting_revision,'event_digest',event_digest,'actor',jsonb_build_object('id',actor_id,'type',actor_type),'origin',jsonb_build_object('node',origin_node,'sequence',origin_sequence),'causation_id',causation_id,'occurred_at',occurred_at,'visibility',visibility,'payload',payload)::text FROM hapa_card_events WHERE card_id={_lit(card_id)} AND ledger_position<={watermark} ORDER BY ledger_position;"
 return [json.loads(x) for x in _rows(sql,database)]
def _history_digest(events:list[Dict[str,Any]])->str:return 'sha256:'+hashlib.sha256(''.join(e['event_digest'] for e in events).encode()).hexdigest()
def _project_comments(events:list[Dict[str,Any]])->list[Dict[str,Any]]:
 comments:Dict[str,Dict[str,Any]]={}
 for e in events:
  p=e['payload'];typ=e['event_type'];cid=p.get('comment_id')
  if not cid or not typ.startswith('card.comment.'):continue
  if typ=='card.comment.appended':comments[cid]={'comment_id':cid,'body':p['body'],'reply_to_comment_id':p.get('reply_to_comment_id'),'actor':e['actor'],'created_at':e['occurred_at'],'created_event_id':e['event_id'],'current_event_id':e['event_id'],'redaction_state':'visible','reactions':{},'initial_ledger_position':e['ledger_position']}
  elif cid in comments:
   c=comments[cid]
   if typ=='card.comment.superseded':c['body']=p['body'];c['current_event_id']=e['event_id'];c['supersedes_event_id']=p['supersedes_event_id']
   elif typ=='card.comment.moderated':c['redaction_state']=p['action'];c['moderation_reason']=p['reason'];c['current_event_id']=e['event_id']
   elif typ=='card.comment.reaction.appended':
    actors=set(c['reactions'].get(p['reaction'],[])); actors.add(e['actor']['id']) if p['operation']=='add' else actors.discard(e['actor']['id']); c['reactions'][p['reaction']]=sorted(actors);c['current_event_id']=e['event_id']
 result=[]
 for c in comments.values():
  out=dict(c);out['reaction_counts']={k:len(v) for k,v in out.pop('reactions').items()}
  if out['redaction_state'] in {'hide','redact'}:out['body']=None
  result.append(out)
 return sorted(result,key=lambda x:(x['initial_ledger_position'],x['comment_id']))
def history(card_id:str,limit:int=100,cursor:str='',event_id:str='',at:str='',database:Optional[str]=None)->Dict[str,Any]:
 state=_untoken(cursor) if cursor else {}
 if state and state.get('card_id')!=card_id:raise ValueError('history cursor Card mismatch')
 watermark=int(state.get('watermark') or _boundary(card_id,event_id,at,database));after=int(state.get('after') or 0);events=_event_rows(card_id,watermark,database);visible=[e for e in events if e['ledger_position']>after];limit=max(1,min(int(limit),500));page=visible[:limit];more=len(visible)>limit
 return {'ok':True,'schema':'hapa.card.history-response.v1','card_id':card_id,'items':page,'count':len(page),'history_length':len(events),'history_digest':_history_digest(events),'as_of_watermark':watermark,'next_cursor':_token({'card_id':card_id,'watermark':watermark,'after':page[-1]['ledger_position']}) if more else None,'consistency_state':'authoritative','serving_backend':'postgres'}
def comments(card_id:str,limit:int=100,cursor:str='',event_id:str='',at:str='',database:Optional[str]=None)->Dict[str,Any]:
 state=_untoken(cursor) if cursor else {}
 if state and state.get('card_id')!=card_id:raise ValueError('comments cursor Card mismatch')
 watermark=int(state.get('watermark') or _boundary(card_id,event_id,at,database));after=str(state.get('after') or '');events=_event_rows(card_id,watermark,database);items=_project_comments(events);start=next((i+1 for i,x in enumerate(items) if x['comment_id']==after),0) if after else 0;limit=max(1,min(int(limit),500));page=items[start:start+limit];more=start+limit<len(items)
 return {'ok':True,'schema':'hapa.card.comments-response.v1','card_id':card_id,'items':page,'count':len(page),'total':len(items),'as_of_watermark':watermark,'history_length':len(events),'history_digest':_history_digest(events),'next_cursor':_token({'card_id':card_id,'watermark':watermark,'after':page[-1]['comment_id']}) if more else None,'consistency_state':'authoritative','serving_backend':'postgres'}
def as_of(card_id:str,event_id:str='',at:str='',database:Optional[str]=None)->Dict[str,Any]:
 watermark=_boundary(card_id,event_id,at,database);events=_event_rows(card_id,watermark,database);card=None;state='active'
 for e in events:
  typ=e['event_type'];p=e['payload']
  if typ in {'card.created','card.revised'}:card=p['card']
  elif typ=='card.merged' and isinstance(p.get('resolution',{}).get('card'),dict):card=p['resolution']['card']
  if typ=='card.tombstoned':state='tombstoned'
  elif typ=='card.restored':state='active'
  elif typ=='card.superseded':state='superseded'
  elif typ=='card.quarantined':state='quarantined'
 if card is None:raise CardLedgerError('Card content unavailable at boundary')
 return {'ok':True,'schema':'hapa.card.temporal-response.v1','card_id':card_id,'revision':events[-1]['revision'],'state':state,'card':card,'comments':_project_comments(events),'as_of_watermark':watermark,'as_of_event_id':events[-1]['event_id'],'as_of_time':events[-1]['occurred_at'],'history_length':len(events),'history_digest':_history_digest(events),'consistency_state':'authoritative','serving_backend':'postgres'}
