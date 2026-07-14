from __future__ import annotations

import json
from typing import Any, Dict, List
from urllib.request import Request, urlopen

from .native import CONTENT_CANDIDATE_TYPES, CONTENT_INDEX, ES_URL, TURN_ENTITY_TYPES
from .storage import search as projection_search


def _post_json(path: str, payload: Dict[str, Any]) -> Dict[str, Any]:
    body = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    req = Request(f"{ES_URL}{path}", data=body, method="POST")
    req.add_header("Content-Type", "application/json")
    with urlopen(req, timeout=10) as response:
        return json.loads(response.read().decode("utf-8"))


def _post_ndjson(path: str, lines: List[str]) -> Dict[str, Any]:
    body = ("\n".join(lines) + "\n").encode("utf-8")
    req = Request(f"{ES_URL}{path}", data=body, method="POST")
    req.add_header("Content-Type", "application/x-ndjson")
    with urlopen(req, timeout=30) as response:
        return json.loads(response.read().decode("utf-8"))


def _total_value(total: Any) -> int:
    if isinstance(total, dict):
        return int(total.get("value") or 0)
    try:
        return int(total or 0)
    except (TypeError, ValueError):
        return 0


def _lineage_es_query(query: str, type_set: List[str]) -> Dict[str, Any]:
    if query.strip():
        return {
            "bool": {
                "must": [
                    {
                        "multi_match": {
                            "query": query,
                            "fields": ["title^3", "summary^2", "search_text"],
                            "type": "best_fields",
                        }
                    }
                ],
                "filter": [{"terms": {"entity_type": type_set}}],
            }
        }
    return {"bool": {"must": [{"match_all": {}}], "filter": [{"terms": {"entity_type": type_set}}]}}


def _lineage_source_fields() -> List[str]:
    return [
        "id",
        "entity_type",
        "source_id",
        "source_local_id",
        "thread_id",
        "platform",
        "turn_type",
        "model_slug",
        "title",
        "summary",
        "hapa_relevance_score",
        "learning_link_count",
        "updated_at",
    ]


def _lineage_search_body(query: str, type_set: List[str], limit: int) -> Dict[str, Any]:
    return {
        "size": max(1, min(limit, 100)),
        "track_total_hits": True,
        "query": _lineage_es_query(query, type_set),
        "_source": _lineage_source_fields(),
        "sort": [{"_score": "desc"}, {"updated_at": "desc"}],
    }


def _lineage_hit(hit: Dict[str, Any]) -> Dict[str, Any]:
    source = hit.get("_source", {})
    return {
        "id": source.get("id") or hit.get("_id"),
        "type": source.get("entity_type"),
        "title": source.get("title"),
        "summary": source.get("summary"),
        "score": hit.get("_score"),
        "source_id": source.get("source_id"),
        "source_local_id": source.get("source_local_id"),
        "thread_id": source.get("thread_id"),
        "platform": source.get("platform"),
        "turn_type": source.get("turn_type"),
        "model_slug": source.get("model_slug"),
        "hapa_relevance_score": source.get("hapa_relevance_score"),
        "learning_link_count": source.get("learning_link_count"),
        "updated_at": source.get("updated_at"),
    }


def lineage_candidates(query: str, *, types: List[str] | None = None, limit: int = 20) -> Dict[str, Any]:
    type_set = [t for t in (types or []) if t] or sorted(TURN_ENTITY_TYPES)
    payload = _lineage_search_body(query, type_set, limit)
    try:
        result = _post_json("/hapa_turns_v1/_search", payload)
        hits = [_lineage_hit(hit) for hit in result.get("hits", {}).get("hits", [])]
        return {
            "ok": True,
            "query": query,
            "types": type_set,
            "retrieval_backend": "elasticsearch",
            "index": "hapa_turns_v1",
            "hits": hits,
            "total": _total_value(result.get("hits", {}).get("total")),
        }
    except Exception as exc:  # noqa: BLE001
        fallback = projection_search(query, types=type_set, limit=limit)
        return {
            "ok": fallback.get("ok", False),
            "query": query,
            "types": type_set,
            "retrieval_backend": "dev-json-projection",
            "fallback_reason": str(exc),
            "hits": fallback.get("hits", []),
            "total": fallback.get("total", 0),
        }


def _normalize_batch_requests(
    requests: List[Dict[str, Any]],
    *,
    default_types: List[str] | None = None,
    default_limit: int = 5,
) -> List[Dict[str, Any]]:
    normalized = []
    fallback_types = [t for t in (default_types or []) if t] or sorted(TURN_ENTITY_TYPES)
    for index, request in enumerate(requests or []):
        query = str(request.get("q") or request.get("query") or "").strip()
        type_set = [str(t).strip() for t in (request.get("types") or []) if str(t).strip()] or fallback_types
        try:
            limit = int(request.get("limit") or default_limit)
        except (TypeError, ValueError):
            limit = default_limit
        normalized.append(
            {
                "id": str(request.get("id") or request.get("turn_id") or f"request-{index + 1}"),
                "query": query,
                "types": type_set,
                "limit": max(1, min(limit, 25)),
            }
        )
    return normalized


def lineage_candidates_batch(
    requests: List[Dict[str, Any]],
    *,
    default_types: List[str] | None = None,
    default_limit: int = 5,
) -> Dict[str, Any]:
    normalized = _normalize_batch_requests(requests, default_types=default_types, default_limit=default_limit)
    if not normalized:
        return {
            "ok": True,
            "retrieval_backend": "elasticsearch_msearch",
            "index": "hapa_turns_v1",
            "requests": [],
            "request_count": 0,
            "hit_count": 0,
        }
    lines: List[str] = []
    for request in normalized:
        lines.append(json.dumps({"index": "hapa_turns_v1"}, separators=(",", ":")))
        lines.append(json.dumps(_lineage_search_body(request["query"], request["types"], request["limit"]), separators=(",", ":")))
    try:
        result = _post_ndjson("/_msearch", lines)
        responses = result.get("responses", [])
        results = []
        hit_count = 0
        errors = 0
        for request, response in zip(normalized, responses):
            if response.get("error"):
                errors += 1
                results.append({**request, "ok": False, "error": response.get("error"), "hits": [], "total": 0})
                continue
            hits = [_lineage_hit(hit) for hit in response.get("hits", {}).get("hits", [])]
            hit_count += len(hits)
            results.append({**request, "ok": True, "hits": hits, "total": _total_value(response.get("hits", {}).get("total"))})
        return {
            "ok": errors == 0,
            "retrieval_backend": "elasticsearch_msearch",
            "index": "hapa_turns_v1",
            "requests": results,
            "request_count": len(results),
            "hit_count": hit_count,
            "errors": errors,
        }
    except Exception as exc:  # noqa: BLE001
        results = []
        hit_count = 0
        for request in normalized:
            fallback = lineage_candidates(request["query"], types=request["types"], limit=request["limit"])
            hits = fallback.get("hits", [])
            hit_count += len(hits)
            results.append({**request, "ok": bool(fallback.get("ok")), "hits": hits, "total": fallback.get("total", 0)})
        return {
            "ok": all(result.get("ok") for result in results),
            "retrieval_backend": "per-query-fallback",
            "fallback_reason": str(exc),
            "index": "hapa_turns_v1",
            "requests": results,
            "request_count": len(results),
            "hit_count": hit_count,
        }


def _content_es_query(
    query: str,
    type_set: List[str],
    source_systems: List[str] | None = None,
    terms: List[str] | None = None,
) -> Dict[str, Any]:
    filters: List[Dict[str, Any]] = [{"terms": {"entity_type": type_set}}]
    if source_systems:
        filters.append({"terms": {"source_system": source_systems}})
    should: List[Dict[str, Any]] = []
    for term in [str(t).strip() for t in (terms or []) if str(t).strip()][:32]:
        should.append({"term": {"semantic_terms_exact": {"value": term, "boost": 8.0 if " " in term else 4.0}}})
    if query.strip():
        should.append(
            {
                "multi_match": {
                    "query": query,
                    "fields": ["title^4", "summary^2", "semantic_terms^5", "search_text", "creator_display"],
                    "type": "best_fields",
                    "boost": 1.0,
                }
            }
        )
        return {
            "bool": {
                "should": should,
                "minimum_should_match": 1,
                "filter": filters,
            }
        }
    if should:
        return {"bool": {"should": should, "minimum_should_match": 1, "filter": filters}}
    return {"bool": {"must": [{"match_all": {}}], "filter": filters}}


def _content_source_fields() -> List[str]:
    return [
        "id",
        "entity_type",
        "source_id",
        "source_local_id",
        "item_id",
        "article_id",
        "source_system",
        "medium",
        "kind",
        "article_type",
        "title",
        "summary",
        "semantic_terms",
        "semantic_terms_exact",
        "creator_display",
        "canonical_url",
        "personal_relevance",
        "exposure_count",
        "updated_at",
    ]


def _content_search_body(
    query: str,
    type_set: List[str],
    limit: int,
    source_systems: List[str] | None = None,
    terms: List[str] | None = None,
) -> Dict[str, Any]:
    return {
        "size": max(1, min(limit, 100)),
        "track_total_hits": True,
        "query": _content_es_query(query, type_set, source_systems, terms),
        "_source": _content_source_fields(),
        "sort": [{"_score": "desc"}, {"personal_relevance": "desc"}, {"updated_at": "desc"}],
    }


def _content_hit(hit: Dict[str, Any]) -> Dict[str, Any]:
    source = hit.get("_source", {})
    return {
        "id": source.get("id") or hit.get("_id"),
        "type": source.get("entity_type"),
        "title": source.get("title"),
        "summary": source.get("summary"),
        "semantic_terms": source.get("semantic_terms"),
        "semantic_terms_exact": source.get("semantic_terms_exact") or [],
        "score": hit.get("_score"),
        "source_id": source.get("source_id"),
        "source_local_id": source.get("source_local_id"),
        "item_id": source.get("item_id"),
        "article_id": source.get("article_id"),
        "source_system": source.get("source_system"),
        "medium": source.get("medium"),
        "kind": source.get("kind"),
        "article_type": source.get("article_type"),
        "creator_display": source.get("creator_display"),
        "canonical_url": source.get("canonical_url"),
        "personal_relevance": source.get("personal_relevance"),
        "exposure_count": source.get("exposure_count"),
        "updated_at": source.get("updated_at"),
    }


def content_candidates(
    query: str,
    *,
    types: List[str] | None = None,
    source_systems: List[str] | None = None,
    terms: List[str] | None = None,
    limit: int = 20,
) -> Dict[str, Any]:
    type_set = [t for t in (types or []) if t] or sorted(CONTENT_CANDIDATE_TYPES)
    source_set = [s for s in (source_systems or []) if s]
    term_set = [str(t).strip() for t in (terms or []) if str(t).strip()]
    payload = _content_search_body(query, type_set, limit, source_set, term_set)
    try:
        result = _post_json(f"/{CONTENT_INDEX}/_search", payload)
        hits = [_content_hit(hit) for hit in result.get("hits", {}).get("hits", [])]
        return {
            "ok": True,
            "query": query,
            "types": type_set,
            "source_systems": source_set,
            "terms": term_set,
            "retrieval_backend": "elasticsearch",
            "index": CONTENT_INDEX,
            "hits": hits,
            "total": _total_value(result.get("hits", {}).get("total")),
        }
    except Exception as exc:  # noqa: BLE001
        return {
            "ok": False,
            "query": query,
            "types": type_set,
            "source_systems": source_set,
            "terms": term_set,
            "retrieval_backend": "elasticsearch",
            "index": CONTENT_INDEX,
            "error": str(exc),
            "hits": [],
            "total": 0,
        }


def _normalize_content_batch_requests(
    requests: List[Dict[str, Any]],
    *,
    default_types: List[str] | None = None,
    default_source_systems: List[str] | None = None,
    default_limit: int = 5,
) -> List[Dict[str, Any]]:
    normalized = []
    fallback_types = [t for t in (default_types or []) if t] or sorted(CONTENT_CANDIDATE_TYPES)
    fallback_sources = [s for s in (default_source_systems or []) if s]
    for index, request in enumerate(requests or []):
        query = str(request.get("q") or request.get("query") or "").strip()
        type_set = [str(t).strip() for t in (request.get("types") or []) if str(t).strip()] or fallback_types
        source_set = [str(s).strip() for s in (request.get("source_systems") or request.get("sources") or []) if str(s).strip()] or fallback_sources
        term_set = [str(t).strip() for t in (request.get("terms") or request.get("semantic_terms") or []) if str(t).strip()]
        try:
            limit = int(request.get("limit") or default_limit)
        except (TypeError, ValueError):
            limit = default_limit
        normalized.append(
            {
                "id": str(request.get("id") or request.get("turn_id") or f"request-{index + 1}"),
                "query": query,
                "types": type_set,
                "source_systems": source_set,
                "terms": term_set,
                "limit": max(1, min(limit, 25)),
            }
        )
    return normalized


def content_candidates_batch(
    requests: List[Dict[str, Any]],
    *,
    default_types: List[str] | None = None,
    default_source_systems: List[str] | None = None,
    default_limit: int = 5,
) -> Dict[str, Any]:
    normalized = _normalize_content_batch_requests(
        requests,
        default_types=default_types,
        default_source_systems=default_source_systems,
        default_limit=default_limit,
    )
    if not normalized:
        return {
            "ok": True,
            "retrieval_backend": "elasticsearch_msearch",
            "index": CONTENT_INDEX,
            "requests": [],
            "request_count": 0,
            "hit_count": 0,
        }
    lines: List[str] = []
    for request in normalized:
        lines.append(json.dumps({"index": CONTENT_INDEX}, separators=(",", ":")))
        lines.append(
            json.dumps(
                _content_search_body(
                    request["query"],
                    request["types"],
                    request["limit"],
                    request["source_systems"],
                    request["terms"],
                ),
                separators=(",", ":"),
            )
        )
    try:
        result = _post_ndjson("/_msearch", lines)
        responses = result.get("responses", [])
        results = []
        hit_count = 0
        errors = 0
        for request, response in zip(normalized, responses):
            if response.get("error"):
                errors += 1
                results.append({**request, "ok": False, "error": response.get("error"), "hits": [], "total": 0})
                continue
            hits = [_content_hit(hit) for hit in response.get("hits", {}).get("hits", [])]
            hit_count += len(hits)
            results.append({**request, "ok": True, "hits": hits, "total": _total_value(response.get("hits", {}).get("total"))})
        return {
            "ok": errors == 0,
            "retrieval_backend": "elasticsearch_msearch",
            "index": CONTENT_INDEX,
            "requests": results,
            "request_count": len(results),
            "hit_count": hit_count,
            "errors": errors,
        }
    except Exception as exc:  # noqa: BLE001
        return {
            "ok": False,
            "retrieval_backend": "elasticsearch_msearch",
            "index": CONTENT_INDEX,
            "error": str(exc),
            "requests": normalized,
            "request_count": len(normalized),
            "hit_count": 0,
        }
