"""Deterministic as-of relationship graph and causal event lineage."""
from __future__ import annotations
import json
from typing import Any,Dict,Optional
from .card_ledger import CardLedgerError,psql

def _lit(v:str)->str:return "'"+v.replace("'","''")+"'"
def _rows(sql:str,database:Optional[str]=None)->list[str]:
 p=psql(sql,database=database)
 if p.returncode:raise CardLedgerError(p.stderr.strip())
 return [x for x in p.stdout.splitlines() if x.strip()]
def _boundary(event_id:str='',at:str='',database:Optional[str]=None)->int:
 where='TRUE'
 if event_id:where+=f" AND ledger_position<=(SELECT ledger_position FROM hapa_card_events WHERE event_id={_lit(event_id)})"
 if at:where+=f" AND occurred_at<={_lit(at)}::timestamptz"
 raw=_rows(f'SELECT coalesce(max(ledger_position),0) FROM hapa_card_events WHERE {where};',database);return int(raw[-1] or 0)
def lineage(card_id:str,event_id:str='',at:str='',include_inactive:bool=False,database:Optional[str]=None)->Dict[str,Any]:
 watermark=_boundary(event_id,at,database)
 exists=_rows(f"SELECT count(*) FROM hapa_card_events WHERE card_id={_lit(card_id)} AND ledger_position<={watermark};",database)
 if not exists or int(exists[-1])==0:raise CardLedgerError(f'Card not found at requested boundary: {card_id}')
 edge_sql=f"""WITH ranked AS (
 SELECT re.*,e.ledger_position,e.actor_id,e.causation_id,e.event_digest,row_number() OVER(PARTITION BY re.relationship_id ORDER BY e.ledger_position DESC) rn
 FROM hapa_card_relationship_events re JOIN hapa_card_events e ON e.event_id=re.event_id WHERE e.ledger_position<={watermark}
 ) SELECT jsonb_build_object('relationship_id',relationship_id,'relationship_type',relationship_type,'source_card_id',source_card_id,'target_card_id',target_card_id,'active',operation='add','operation',operation,'event_id',event_id,'ledger_position',ledger_position,'actor_id',actor_id,'causation_id',causation_id,'event_digest',event_digest,'occurred_at',occurred_at)::text FROM ranked WHERE rn=1 ORDER BY relationship_type,source_card_id,target_card_id,relationship_id;"""
 all_edges=[json.loads(x) for x in _rows(edge_sql,database)];active=[e for e in all_edges if e['active']];parent=[e for e in active if e['relationship_type']=='parent_of']
 parents:Dict[str,set[str]]={};children:Dict[str,set[str]]={}
 for e in parent:parents.setdefault(e['target_card_id'],set()).add(e['source_card_id']);children.setdefault(e['source_card_id'],set()).add(e['target_card_id'])
 def walk(start:str,graph:Dict[str,set[str]])->list[str]:
  seen:set[str]=set();stack=sorted(graph.get(start,set()),reverse=True)
  while stack:
   node=stack.pop()
   if node in seen:continue
   seen.add(node);stack.extend(sorted(graph.get(node,set())-seen,reverse=True))
  return sorted(seen)
 ancestors=walk(card_id,parents);descendants=walk(card_id,children);roots=sorted(x for x in ({card_id}|set(ancestors)) if not parents.get(x))
 causal_sql=f"SELECT jsonb_build_object('event_id',event_id,'event_type',event_type,'revision',resulting_revision,'ledger_position',ledger_position,'causation_id',causation_id,'actor',jsonb_build_object('id',actor_id,'type',actor_type),'origin',jsonb_build_object('node',origin_node,'sequence',origin_sequence),'event_digest',event_digest,'occurred_at',occurred_at)::text FROM hapa_card_events WHERE card_id={_lit(card_id)} AND ledger_position<={watermark} ORDER BY ledger_position;"
 causal=[json.loads(x) for x in _rows(causal_sql,database)]
 origin=int(_rows('SELECT coalesce(max(ledger_position),0) FROM hapa_card_events;',database)[-1])
 return {'ok':True,'schema':'hapa.card.lineage-response.v1','card_id':card_id,'parents':sorted(parents.get(card_id,set())),'children':sorted(children.get(card_id,set())),'ancestors':ancestors,'descendants':descendants,'roots':roots,'relationships':[e for e in all_edges if include_inactive or e['active']],'causal_event_lineage':causal,'as_of_watermark':watermark,'origin_watermark':origin,'consistency_state':'authoritative','serving_backend':'postgres'}
