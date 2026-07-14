"""Versioned Elasticsearch projection and query contract for Universal Hapa Cards."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any, Dict, Mapping, Optional
from urllib.error import HTTPError
from urllib.parse import quote
from urllib.request import Request, urlopen

from .card_ledger import CardLedgerError, psql

ES_URL = "http://127.0.0.1:9200"
DEFAULT_ALIAS = "hapa_cards_current"


def _http(method: str, path: str, body: Optional[Mapping[str, Any]] = None) -> Dict[str, Any]:
    data = None if body is None else json.dumps(body, separators=(",", ":")).encode("utf-8")
    request = Request(ES_URL + path, data=data, method=method, headers={"Content-Type": "application/json"})
    try:
        with urlopen(request, timeout=20) as response:
            raw = response.read().decode("utf-8")
            return json.loads(raw) if raw else {"ok": True}
    except HTTPError as exc:
        raw = exc.read().decode("utf-8")
        raise RuntimeError(f"Elasticsearch {method} {path} failed ({exc.code}): {raw}") from exc


def ensure_card_index(index: str, *, alias: Optional[str] = None) -> Dict[str, Any]:
    template = {
        "index_patterns": ["hapa_cards_v1_*", "hapa_cards_test_*"] ,
        "settings": {"number_of_shards": 1, "number_of_replicas": 0},
        "mappings": {"dynamic": False, "properties": {
            "card_id": {"type": "keyword"}, "title": {"type": "text", "fields": {"exact": {"type": "keyword"}}},
            "summary": {"type": "text"}, "card_type": {"type": "keyword"}, "source": {"type": "keyword"},
            "owner": {"type": "keyword"}, "actor": {"type": "keyword"}, "status": {"type": "keyword"},
            "visibility": {"type": "keyword"}, "tags": {"type": "keyword"}, "updated_at": {"type": "date"},
            "revision": {"type": "long"}, "ledger_position": {"type": "long"}, "event_id": {"type": "keyword"},
            "event_digest": {"type": "keyword"}, "tombstoned": {"type": "boolean"},
            "comment_count": {"type": "integer"}, "parent_ids": {"type": "keyword"}, "child_ids": {"type": "keyword"},
            "ancestor_ids": {"type": "keyword"}, "provenance": {"type": "object", "enabled": True},
        }},
    }
    _http("PUT", "/_template/hapa_cards_v1", template)
    try:
        result = _http("PUT", f"/{quote(index, safe='')}", {})
    except RuntimeError as exc:
        if "resource_already_exists_exception" not in str(exc):
            raise
        result = {"acknowledged": True, "already_exists": True}
    if alias:
        _http("POST", "/_aliases", {"actions": [{"add": {"index": index, "alias": alias}}]})
    return result


def card_document_from_postgres(card_id: str, *, database: Optional[str] = None) -> Dict[str, Any]:
    literal = "'" + card_id.replace("'", "''") + "'"
    sql = f"""
    SELECT jsonb_build_object(
      'schema','hapa.card.elasticsearch-document.v1', 'card_id',h.card_id,
      'title',CASE WHEN coalesce(h.card_json->>'visibility',e.visibility)='private' THEN '[private Card]' ELSE h.title END,
      'summary',CASE WHEN coalesce(h.card_json->>'visibility',e.visibility)='private' THEN '' ELSE h.summary END,
      'card_type',coalesce(h.card_json->>'card_type','unknown'), 'source',h.origin_node,
      'owner',coalesce(h.card_json->>'owner',''), 'actor',coalesce(h.card_json->>'actor',''),
      'status',h.state, 'visibility',coalesce(h.card_json->>'visibility',e.visibility),
      'tags',CASE WHEN coalesce(h.card_json->>'visibility',e.visibility)='private' THEN '[]'::jsonb ELSE coalesce(h.card_json->'tags',h.card_json->'content'->'authoritative'->'tags','[]'::jsonb) END,
      'updated_at',h.updated_at, 'revision',h.revision, 'ledger_position',e.ledger_position,
      'event_id',h.head_event_id, 'event_digest',h.head_event_digest, 'tombstoned',(h.state='tombstoned'),
      'comment_count',(SELECT count(*) FROM hapa_card_comments c WHERE c.card_id=h.card_id),
      'parent_ids',coalesce((SELECT jsonb_agg(r.source_card_id ORDER BY r.source_card_id) FROM hapa_card_relationships r WHERE r.active AND r.relationship_type='parent_of' AND r.target_card_id=h.card_id),'[]'::jsonb),
      'child_ids',coalesce((SELECT jsonb_agg(r.target_card_id ORDER BY r.target_card_id) FROM hapa_card_relationships r WHERE r.active AND r.relationship_type='parent_of' AND r.source_card_id=h.card_id),'[]'::jsonb),
      'ancestor_ids',coalesce((WITH RECURSIVE a(id) AS (
        SELECT r.source_card_id FROM hapa_card_relationships r WHERE r.active AND r.relationship_type='parent_of' AND r.target_card_id=h.card_id
        UNION SELECT r.source_card_id FROM hapa_card_relationships r JOIN a ON r.target_card_id=a.id WHERE r.active AND r.relationship_type='parent_of'
      ) SELECT jsonb_agg(id ORDER BY id) FROM a),'[]'::jsonb),
      'provenance',CASE WHEN coalesce(h.card_json->>'visibility',e.visibility)='private' THEN '{{"redacted":true}}'::jsonb ELSE coalesce(h.card_json->'provenance','{{}}'::jsonb) END
    )::text
    FROM hapa_card_heads h JOIN hapa_card_events e ON e.event_id=h.head_event_id WHERE h.card_id={literal};
    """
    proc = psql(sql, database=database)
    if proc.returncode != 0:
        raise CardLedgerError(proc.stderr.strip())
    raw = next((line.strip() for line in proc.stdout.splitlines() if line.strip()), "")
    if not raw:
        raise CardLedgerError(f"Card head not found: {card_id}")
    return json.loads(raw)


def index_card_from_postgres(item: Mapping[str, Any], *, database: Optional[str] = None) -> str:
    config = item.get("subscriber_config") or {}
    index = str(config.get("index") or DEFAULT_ALIAS)
    ensure_card_index(index)
    document = card_document_from_postgres(str(item["card_id"]), database=database)
    path = f"/{quote(index, safe='')}/_doc/{quote(document['card_id'], safe='')}?version={document['ledger_position']}&version_type=external_gte&refresh=true"
    _http("PUT", path, document)
    return f"elasticsearch:{index}:{document['card_id']}"


def card_documents_from_postgres(*,database:Optional[str]=None)->list[Dict[str,Any]]:
    sql="""SELECT jsonb_build_object('schema','hapa.card.elasticsearch-document.v1','card_id',h.card_id,
    'title',CASE WHEN coalesce(h.card_json->>'visibility',e.visibility)='private' THEN '[private Card]' ELSE h.title END,
    'summary',CASE WHEN coalesce(h.card_json->>'visibility',e.visibility)='private' THEN '' ELSE h.summary END,
    'card_type',coalesce(h.card_json->>'card_type','unknown'),'source',h.origin_node,'owner',coalesce(h.card_json->>'owner',''),'actor',coalesce(h.card_json->>'actor',''),
    'status',h.state,'visibility',coalesce(h.card_json->>'visibility',e.visibility),
    'tags',CASE WHEN coalesce(h.card_json->>'visibility',e.visibility)='private' THEN '[]'::jsonb ELSE coalesce(h.card_json->'tags',h.card_json->'content'->'authoritative'->'tags','[]'::jsonb) END,
    'updated_at',h.updated_at,'revision',h.revision,'ledger_position',e.ledger_position,'event_id',h.head_event_id,'event_digest',h.head_event_digest,'tombstoned',(h.state='tombstoned'),
    'comment_count',(SELECT count(*) FROM hapa_card_comments c WHERE c.card_id=h.card_id),
    'parent_ids',coalesce((SELECT jsonb_agg(r.source_card_id ORDER BY r.source_card_id) FROM hapa_card_relationships r WHERE r.active AND r.relationship_type='parent_of' AND r.target_card_id=h.card_id),'[]'::jsonb),
    'child_ids',coalesce((SELECT jsonb_agg(r.target_card_id ORDER BY r.target_card_id) FROM hapa_card_relationships r WHERE r.active AND r.relationship_type='parent_of' AND r.source_card_id=h.card_id),'[]'::jsonb),
    'ancestor_ids',coalesce((WITH RECURSIVE a(id) AS (SELECT r.source_card_id FROM hapa_card_relationships r WHERE r.active AND r.relationship_type='parent_of' AND r.target_card_id=h.card_id UNION SELECT r.source_card_id FROM hapa_card_relationships r JOIN a ON r.target_card_id=a.id WHERE r.active AND r.relationship_type='parent_of') SELECT jsonb_agg(id ORDER BY id) FROM a),'[]'::jsonb),
    'provenance',CASE WHEN coalesce(h.card_json->>'visibility',e.visibility)='private' THEN '{"redacted":true}'::jsonb ELSE coalesce(h.card_json->'provenance','{}'::jsonb) END)::text
    FROM hapa_card_heads h JOIN hapa_card_events e ON e.event_id=h.head_event_id ORDER BY h.card_id;"""
    proc=psql(sql,database=database)
    if proc.returncode:raise CardLedgerError(proc.stderr.strip())
    return[json.loads(line) for line in proc.stdout.splitlines() if line.strip()]


def _bulk_index(index:str,documents:list[Dict[str,Any]],batch_size:int=1000)->None:
    for start in range(0,len(documents),batch_size):
        lines=[]
        for doc in documents[start:start+batch_size]:
            lines.append(json.dumps({'index':{'_index':index,'_id':doc['card_id']}},separators=(',',':')))
            lines.append(json.dumps(doc,separators=(',',':')))
        request=Request(ES_URL+'/_bulk',data=('\n'.join(lines)+'\n').encode(),method='POST',headers={'Content-Type':'application/x-ndjson'})
        with urlopen(request,timeout=60) as response:result=json.loads(response.read())
        if result.get('errors'):raise RuntimeError('Elasticsearch bulk Card rebuild reported item errors')


def rebuild_card_index(*, database: Optional[str] = None, alias: str = DEFAULT_ALIAS, index: Optional[str] = None) -> Dict[str, Any]:
    index = index or "hapa_cards_v1_" + datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S%f")
    ensure_card_index(index)
    documents=card_documents_from_postgres(database=database)
    _bulk_index(index,documents)
    _http("POST", f"/{quote(index, safe='')}/_refresh")
    try:
        aliases = _http("GET", f"/_alias/{quote(alias, safe='')}")
        old = list(aliases)
    except RuntimeError as exc:
        old = [] if "404" in str(exc) else (_ for _ in ()).throw(exc)
    actions = [{"remove": {"index": old_index, "alias": alias}} for old_index in old]
    actions.append({"add": {"index": index, "alias": alias}})
    _http("POST", "/_aliases", {"actions": actions})
    return {"ok": True, "index": index, "alias": alias, "documents": len(documents), "replaced_indices": old,"bulk_indexed":True}


def search_cards(query: str = "", *, index: str = DEFAULT_ALIAS, size: int = 25, search_after: Optional[list[Any]] = None,
                 filters: Optional[Mapping[str, Any]] = None, parent_id: Optional[str] = None) -> Dict[str, Any]:
    must = [{"multi_match": {"query": query, "fields": ["title^3", "summary", "tags", "card_id"]}}] if query else [{"match_all": {}}]
    clauses = [{"term": {key: value}} for key, value in (filters or {}).items()]
    if parent_id:
        clauses.append({"term": {"ancestor_ids": parent_id}})
    body: Dict[str, Any] = {
        "size": size, "query": {"bool": {"must": must, "filter": clauses}},
        "sort": [{"updated_at": "desc"}, {"card_id": "asc"}],
        "aggs": {"status": {"terms": {"field": "status", "size": 50}}, "source": {"terms": {"field": "source", "size": 100}},
                 "card_type": {"terms": {"field": "card_type", "size": 100}}, "tags": {"terms": {"field": "tags", "size": 100}}},
    }
    if search_after:
        body["search_after"] = search_after
    return _http("POST", f"/{quote(index, safe='')}/_search", body)


def card_index_digest(index: str) -> Dict[str, Any]:
    rows=[];search_after=None
    while True:
        body={"size":5000,"sort":[{"card_id":"asc"}],"_source":["card_id","revision","event_digest","tombstoned"],"query":{"match_all":{}}}
        if search_after is not None:body["search_after"]=search_after
        result=_http("POST",f"/{quote(index,safe='')}/_search",body);hits=result["hits"]["hits"]
        rows.extend(hit["_source"] for hit in hits)
        if len(hits)<5000:break
        search_after=hits[-1]["sort"]
    return {"count": len(rows), "rows": rows}
