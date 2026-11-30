"""Authoritative Card get/list/search with accelerated serving and explicit consistency."""
from __future__ import annotations
import base64,hashlib,json,subprocess
from collections import Counter
from typing import Any,Dict,Mapping,Optional
from urllib.request import Request,urlopen
from .card_contract import canonical_json
from .card_ledger import CardLedgerError,psql
from .card_search import ES_URL,card_document_from_postgres

ALLOWED_SORT={'updated_at','title','revision','ledger_position','card_id','source','card_type','status'}
def _lit(v:str)->str:return "'"+v.replace("'","''")+"'"
def _rows(sql:str)->list[str]:
 p=psql(sql)
 if p.returncode:raise CardLedgerError(p.stderr.strip())
 return [x for x in p.stdout.splitlines() if x.strip()]
def _watermarks()->Dict[str,Any]:
 raw=_rows("SELECT jsonb_build_object('origin',(SELECT coalesce(max(ledger_position),0) FROM hapa_card_events),'origins',(SELECT coalesce(jsonb_object_agg(origin_node,last_origin_sequence),'{}'::jsonb) FROM hapa_card_producer_watermarks),'subscribers',(SELECT coalesce(jsonb_object_agg(subscriber_id,last_ledger_position),'{}'::jsonb) FROM hapa_card_subscriber_checkpoints WHERE stream_name='hapa-card-events'))::text;")[-1]
 return json.loads(raw)
def _cursor(data:Dict[str,Any])->str:return base64.urlsafe_b64encode(json.dumps(data,separators=(',',':')).encode()).decode().rstrip('=')
def _decode(value:str)->Dict[str,Any]:
 try:return json.loads(base64.urlsafe_b64decode(value+'='*(-len(value)%4)))
 except Exception as exc:raise ValueError('invalid search cursor') from exc
def _query_digest(spec:Mapping[str,Any])->str:return hashlib.sha256(canonical_json(spec).encode()).hexdigest()
def _es(path:str,body:Dict[str,Any])->Dict[str,Any]:
 req=Request(ES_URL+path,data=json.dumps(body).encode(),method='POST',headers={'Content-Type':'application/json'})
 with urlopen(req,timeout=20) as r:return json.load(r)
def _es_projection_watermark()->int:
 raw=_es('/hapa_cards_current/_search',{'size':0,'aggs':{'watermark':{'max':{'field':'ledger_position'}}}})
 value=raw.get('aggregations',{}).get('watermark',{}).get('value')
 return int(value or 0)
def _sort(spec:str)->list[tuple[str,str]]:
 result=[]
 for item in (spec or '-updated_at,card_id').split(','):
  item=item.strip(); direction='desc' if item.startswith('-') else 'asc'; field=item.lstrip('+-')
  if field not in ALLOWED_SORT:raise ValueError(f'unsupported sort field: {field}')
  result.append((field,direction))
 if not any(field=='card_id' for field,_ in result):result.append(('card_id','asc'))
 return result
def _filter_clauses(filters:Mapping[str,Any])->list[Dict[str,Any]]:
 clauses=[]; mapping={'ids':'card_id','types':'card_type','sources':'source','owners':'owner','actors':'actor','statuses':'status','tags':'tags'}
 for key,field in mapping.items():
  values=filters.get(key) or []
  if isinstance(values,str):values=[v for v in values.split(',') if v]
  if values:clauses.append({'terms':{field:list(values)}})
 for key,op in [('updated_from','gte'),('updated_to','lte')]:
  if filters.get(key):clauses.append({'range':{'updated_at':{op:filters[key]}}})
 if filters.get('parent_id'):clauses.append({'term':{'parent_ids':filters['parent_id']}})
 if filters.get('ancestor_id'):clauses.append({'term':{'ancestor_ids':filters['ancestor_id']}})
 return clauses
def _authorization_spec(value:Optional[Mapping[str,Any]])->Dict[str,Any]:
 if value is None:return {'read_all':True,'origins':[],'private':True,'organization':True}
 return {
  'read_all':bool(value.get('read_all')),
  'origins':sorted({str(item) for item in (value.get('origins') or []) if str(item)}),
  'private':bool(value.get('private')),
  'organization':bool(value.get('organization')),
 }
def _authorization_filter_clause(authorization:Mapping[str,Any])->Optional[Dict[str,Any]]:
 if authorization.get('read_all'):return None
 origins=list(authorization.get('origins') or [])
 allowed=[{'terms':{'visibility':['public','fleet']}},{'bool':{'must_not':{'exists':{'field':'visibility'}}}}]
 if origins:
  allowed.append({'bool':{'must':[{'term':{'visibility':'node'}},{'terms':{'source':origins}}]}})
  if authorization.get('private'):
   allowed.append({'bool':{'must':[{'term':{'visibility':'private'}},{'terms':{'source':origins}}]}})
 if authorization.get('organization'):allowed.append({'term':{'visibility':'organization'}})
 return {'bool':{'should':allowed,'minimum_should_match':1}}
def _authorization_allows(doc:Mapping[str,Any],authorization:Mapping[str,Any])->bool:
 if authorization.get('read_all'):return True
 visibility=str(doc.get('visibility') or 'fleet');source=str(doc.get('source') or '');origins=set(authorization.get('origins') or [])
 if visibility in {'public','fleet'}:return True
 if visibility=='node':return source in origins
 if visibility=='private':return bool(authorization.get('private')) and source in origins
 if visibility=='organization':return bool(authorization.get('organization'))
 return False
def _pg_documents()->list[Dict[str,Any]]:
 sql="""SELECT jsonb_build_object('card_id',h.card_id,'title',CASE WHEN coalesce(h.card_json->>'visibility',e.visibility)='private' THEN '[private Card]' ELSE h.title END,'summary',CASE WHEN coalesce(h.card_json->>'visibility',e.visibility)='private' THEN '' ELSE h.summary END,'card_type',coalesce(h.card_json->>'card_type','unknown'),
 'source',h.origin_node,'owner',coalesce(h.card_json->>'owner',''),'actor',coalesce(h.card_json->>'actor',''),'status',h.state,
 'visibility',coalesce(h.card_json->>'visibility',e.visibility),'tags',CASE WHEN coalesce(h.card_json->>'visibility',e.visibility)='private' THEN '[]'::jsonb ELSE coalesce(h.card_json->'tags',h.card_json->'content'->'authoritative'->'tags','[]'::jsonb) END,
 'updated_at',h.updated_at,'revision',h.revision,'ledger_position',e.ledger_position,'event_id',h.head_event_id,'event_digest',h.head_event_digest,
 'tombstoned',(h.state='tombstoned'),
 'parent_ids',coalesce((SELECT jsonb_agg(r.source_card_id ORDER BY r.source_card_id) FROM hapa_card_relationships r WHERE r.active AND r.relationship_type='parent_of' AND r.target_card_id=h.card_id),'[]'::jsonb),
 'ancestor_ids',coalesce((WITH RECURSIVE a(id) AS (
   SELECT r.source_card_id FROM hapa_card_relationships r WHERE r.active AND r.relationship_type='parent_of' AND r.target_card_id=h.card_id
   UNION SELECT r.source_card_id FROM hapa_card_relationships r JOIN a ON r.target_card_id=a.id WHERE r.active AND r.relationship_type='parent_of'
 ) SELECT jsonb_agg(id ORDER BY id) FROM a),'[]'::jsonb),
 'provenance',CASE WHEN coalesce(h.card_json->>'visibility',e.visibility)='private' THEN '{"redacted":true}'::jsonb ELSE coalesce(h.card_json->'provenance','{}'::jsonb) END)::text
 FROM hapa_card_heads h JOIN hapa_card_events e ON e.event_id=h.head_event_id ORDER BY h.card_id;"""
 return [json.loads(x) for x in _rows(sql)]
def _matches(doc:Dict[str,Any],q:str,filters:Mapping[str,Any],watermark:int,authorization:Mapping[str,Any])->bool:
 if int(doc['ledger_position'])>watermark:return False
 if not _authorization_allows(doc,authorization):return False
 if q and q.lower() not in ' '.join(str(doc.get(k,'')) for k in ('title','summary','card_id')).lower():return False
 pairs={'ids':'card_id','types':'card_type','sources':'source','owners':'owner','actors':'actor','statuses':'status'}
 for key,field in pairs.items():
  vals=filters.get(key) or []
  if isinstance(vals,str):vals=vals.split(',')
  if vals and doc.get(field) not in vals:return False
 tags=filters.get('tags') or []
 if isinstance(tags,str):tags=tags.split(',')
 if tags and not set(tags).intersection(doc.get('tags') or []):return False
 if filters.get('parent_id') and filters['parent_id'] not in (doc.get('parent_ids') or []):return False
 if filters.get('ancestor_id') and filters['ancestor_id'] not in (doc.get('ancestor_ids') or []):return False
 if filters.get('updated_from') and doc['updated_at']<filters['updated_from']:return False
 if filters.get('updated_to') and doc['updated_at']>filters['updated_to']:return False
 return True
def _pg_search(q,filters,sorts,limit,after,watermark,authorization)->Dict[str,Any]:
 docs=[d for d in _pg_documents() if _matches(d,q,filters,watermark,authorization)]
 for field,direction in reversed(sorts):docs.sort(key=lambda d:(d.get(field) is None,d.get(field)),reverse=direction=='desc')
 total=len(docs); facets={field:dict(Counter(str(d.get(field,'')) for d in docs)) for field in ('status','source','card_type')}
 if after:
  marker=tuple(after)
  for i,d in enumerate(docs):
   if tuple(d.get(field) for field,_ in sorts)==marker:docs=docs[i+1:];break
 page=docs[:limit]; return {'items':page,'total':total,'facets':facets,'sort_values':[page[-1].get(f) for f,_ in sorts] if page else None,'has_more':len(docs)>limit}
def search_cards_authoritative(q:str='',filters:Optional[Mapping[str,Any]]=None,sort:str='-updated_at,card_id',limit:int=25,cursor:str='',force_backend:str='',authorization:Optional[Mapping[str,Any]]=None)->Dict[str,Any]:
 filters=dict(filters or {});authorization_spec=_authorization_spec(authorization);limit=max(1,min(int(limit),200));sorts=_sort(sort);spec={'q':q,'filters':filters,'sort':sort,'authorization':authorization_spec};digest=_query_digest(spec);state=_decode(cursor) if cursor else {}
 if state and state.get('query_digest')!=digest:raise ValueError('cursor query mismatch')
 watermarks=_watermarks(); wm=int(state.get('watermark') or watermarks['origin']); after=state.get('after'); backend='elasticsearch'; degraded=None; es_watermark=None
 try:
  if force_backend=='postgres':raise RuntimeError('forced_postgres_fallback')
  es_watermark=_es_projection_watermark()
  if es_watermark < int(watermarks['origin']):raise RuntimeError(f'elasticsearch_projection_stale:{es_watermark}<{watermarks["origin"]}')
  clauses=_filter_clauses(filters)+[{'range':{'ledger_position':{'lte':wm}}}];authorization_clause=_authorization_filter_clause(authorization_spec)
  if authorization_clause:clauses.append(authorization_clause)
  must=[{'multi_match':{'query':q,'fields':['title^3','summary','tags','card_id']}}] if q else [{'match_all':{}}]
  es_sort=[{('title.exact' if f=='title' else f):{'order':d,'unmapped_type':'keyword' if f in {'title','card_id','source','card_type','status'} else 'long' if f in {'revision','ledger_position'} else 'date'}} for f,d in sorts]
  body={'size':limit+1,'query':{'bool':{'must':must,'filter':clauses}},'sort':es_sort,'track_total_hits':True,
   'aggs':{'status':{'terms':{'field':'status','size':100}},'source':{'terms':{'field':'source','size':200}},'card_type':{'terms':{'field':'card_type','size':200}},'tags':{'terms':{'field':'tags','size':500}}}}
  if after:body['search_after']=after
  raw=_es('/hapa_cards_current/_search',body); all_hits=raw['hits']['hits']; hits=all_hits[:limit]; items=[h['_source'] for h in hits]
  result={'items':items,'total':raw['hits']['total']['value'],'facets':{k:{b['key']:b['doc_count'] for b in v['buckets']} for k,v in raw['aggregations'].items()},'sort_values':hits[-1]['sort'] if hits else None,'has_more':len(all_hits)>limit}
 except Exception as exc:
  backend='postgres';detail=str(exc);reason='elasticsearch_projection_stale' if detail.startswith('elasticsearch_projection_stale:') else 'elasticsearch_unavailable_or_bypassed';degraded={'reason':reason,'detail':detail};result=_pg_search(q,filters,sorts,limit,after,wm,authorization_spec)
 next_cursor=_cursor({'query_digest':digest,'watermark':wm,'after':result['sort_values']}) if result['has_more'] and result['sort_values'] else None
 projections=dict(watermarks['subscribers']); projections['elasticsearch_observed']=es_watermark
 return {'ok':True,'schema':'hapa.card.read-response.v1','items':result['items'],'count':len(result['items']),'total':result['total'],'facets':result['facets'],
  'next_cursor':next_cursor,'as_of_watermark':wm,'origin_watermark':watermarks['origin'],'projection_watermarks':projections,
  'consistency_state':'authoritative_fallback' if backend=='postgres' else 'accelerated_current','serving_backend':backend,'degraded':degraded}
def get_card(card_id:str,redis_prefix='hapa:card:relay')->Dict[str,Any]:
 backend='redis+postgres';degraded=None
 try:
  proc=subprocess.run(['/opt/homebrew/bin/redis-cli','GET',f'{redis_prefix}:head:{card_id}'],text=True,capture_output=True,check=True)
  if not proc.stdout.strip():raise KeyError('redis_miss')
  hot=json.loads(proc.stdout); doc=card_document_from_postgres(card_id)
  if hot['event_digest']!=doc['event_digest']:raise ValueError('redis_stale')
 except Exception as exc:
  backend='postgres';degraded={'reason':'redis_miss_or_stale','detail':str(exc)};doc=card_document_from_postgres(card_id)
 envelope=json.loads(_rows(f"SELECT card_json::text FROM hapa_card_heads WHERE card_id={_lit(card_id)};")[-1])
 wm=_watermarks()
 return {'ok':True,'schema':'hapa.card.read-response.v1','card':doc,'envelope':envelope,'card_id':doc['card_id'],'revision':doc['revision'],'as_of_time':doc['updated_at'],
  'origin_watermark':wm['origin'],'projection_watermarks':wm['subscribers'],'consistency_state':'authoritative_fallback' if backend=='postgres' else 'accelerated_current','serving_backend':backend,'degraded':degraded}
