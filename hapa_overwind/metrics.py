from __future__ import annotations

import json
import hashlib
import subprocess
from datetime import datetime, timezone
from typing import Any, Dict, Iterable, List

from . import settings
from .adapters import public_value, redact_private_refs


VALID_GRAINS = {"day", "week", "month", "year"}
VALID_TRAILING_UNITS = {"day", "week", "month", "year"}


def _psql(args: List[str], *, input_text: str | None = None) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [
            str(settings.POSTGRES_PSQL),
            "-h",
            settings.POSTGRES_HOST,
            "-d",
            settings.POSTGRES_DB,
            "-X",
            "-q",
            "-v",
            "ON_ERROR_STOP=1",
            *args,
        ],
        input=input_text,
        text=True,
        capture_output=True,
        check=False,
    )


def _json_query(sql: str) -> Dict[str, Any]:
    if not settings.POSTGRES_PSQL.is_file():
        return {"ok": False, "backend": "postgres", "error": "psql_not_found", "path": str(settings.POSTGRES_PSQL)}
    proc = _psql(["-At", "-c", sql])
    if proc.returncode != 0:
        return {"ok": False, "backend": "postgres", "error": "query_failed", "stderr": proc.stderr.strip()}
    raw = proc.stdout.strip()
    if not raw:
        return {"ok": False, "backend": "postgres", "error": "empty_query_result"}
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError as exc:
        return {"ok": False, "backend": "postgres", "error": "invalid_json_result", "detail": str(exc), "stdout": raw[:1200]}
    return parsed if isinstance(parsed, dict) else {"ok": True, "data": parsed}


def _quote(value: Any) -> str:
    return "'" + str(value).replace("'", "''") + "'"


def _text_list(value: Any) -> List[str]:
    if value is None:
        return []
    if isinstance(value, str):
        raw_items: Iterable[Any] = value.split(",")
    elif isinstance(value, (list, tuple, set)):
        raw_items = value
    else:
        raw_items = [value]
    items = []
    for item in raw_items:
        for part in str(item or "").split(","):
            text = part.strip()
            if text:
                items.append(text)
    return items


def _first(params: Dict[str, Any], *keys: str, default: Any = None) -> Any:
    for key in keys:
        if key not in params:
            continue
        value = params[key]
        if isinstance(value, list):
            if value:
                return value[0]
        elif value not in (None, ""):
            return value
    return default


def _truthy(value: Any) -> bool:
    return str(value or "").strip().lower() in {"1", "true", "yes", "on"}


def _public_json_query(sql: str) -> Dict[str, Any]:
    """Run a metrics query and remove local filesystem references from API output."""
    return public_value(_json_query(sql))


def _param_list(params: Dict[str, Any], *keys: str) -> List[str]:
    values: List[str] = []
    for key in keys:
        if key not in params:
            continue
        values.extend(_text_list(params[key]))
    return values


def _in_clause(column: str, values: List[str]) -> str | None:
    if not values:
        return None
    return f"{column} IN ({', '.join(_quote(value) for value in values)})"


def _date_range_clauses(params: Dict[str, Any]) -> List[str]:
    clauses: List[str] = []
    start = _first(params, "start", "start_date", "date_from")
    end = _first(params, "end", "end_date", "date_to")
    trailing_count = _first(params, "trailing_count", "trailingCount")
    trailing_unit = str(_first(params, "trailing_unit", "trailingUnit", default="day")).lower()

    if start:
        clauses.append(f"f.observed_date >= {_quote(start)}::date")
    if end:
        clauses.append(f"f.observed_date <= {_quote(end)}::date")
    if trailing_count and not start:
        try:
            count = max(1, min(int(trailing_count), 10000))
        except (TypeError, ValueError):
            count = 30
        if trailing_unit not in VALID_TRAILING_UNITS:
            trailing_unit = "day"
        clauses.append(
            "f.observed_date >= ("
            "SELECT (max(observed_date) - "
            f"({count} || ' {trailing_unit}')::interval)::date FROM hapa_metric_facts"
            ")"
        )
    if trailing_count and not end:
        clauses.append("f.observed_date <= (SELECT max(observed_date) FROM hapa_metric_facts)")
    return clauses


def _filters(params: Dict[str, Any]) -> str:
    clauses: List[str] = ["1=1"]
    clauses.extend(_date_range_clauses(params))
    for column, keys in [
        ("f.metric_id", ("metric_id", "metric_ids", "metricIds")),
        ("f.persona_type", ("persona_type", "persona", "personas")),
        ("f.entity_type", ("entity_type", "entityType", "entity_types")),
        ("f.entity_id", ("entity_id", "entityId", "entity_ids")),
        ("f.segment", ("segment", "segments")),
        ("f.operation", ("operation", "operations")),
    ]:
        clause = _in_clause(column, _param_list(params, *keys))
        if clause:
            clauses.append(clause)
    return " AND ".join(clauses)


def _grain_sql(grain: str) -> Dict[str, str]:
    if grain == "week":
        return {
            "bucket": "f.period_week",
            "label": "to_char(f.period_week, 'IYYY-\"W\"IW')",
            "order": "f.period_week",
        }
    if grain == "month":
        return {
            "bucket": "f.period_month",
            "label": "to_char(f.period_month, 'YYYY-MM')",
            "order": "f.period_month",
        }
    if grain == "year":
        return {
            "bucket": "make_date(f.period_year, 1, 1)",
            "label": "f.period_year::text",
            "order": "make_date(f.period_year, 1, 1)",
        }
    return {
        "bucket": "f.period_day",
        "label": "to_char(f.period_day, 'YYYY-MM-DD')",
        "order": "f.period_day",
    }


def metrics_catalog(params: Dict[str, Any] | None = None) -> Dict[str, Any]:
    params = params or {}
    active_only = str(_first(params, "active", default="true")).lower() not in {"false", "0", "all"}
    where = "WHERE c.active = true" if active_only else ""
    sql = f"""
SELECT json_build_object(
  'ok', true,
  'backend', 'postgres',
  'schema', 'hapa.metrics.catalog.v1',
  'metrics', COALESCE(json_agg(row_to_json(metric_row) ORDER BY metric_group, label), '[]'::json)
)
FROM (
  SELECT
    c.metric_id,
    c.label,
    c.metric_group,
    c.persona_type,
    c.entity_type,
    c.unit,
    c.default_operation,
    c.chart_family,
    c.owner,
    c.description,
    c.definition_json,
    c.source_policy_json,
    d.version AS definition_version,
    d.operation AS definition_operation,
    d.formula_text,
    d.grain_strategy,
    d.cumulative_strategy,
    d.confidence AS definition_confidence,
    d.definition_json AS operation_definition_json
    , card.card_id AS definition_card_id
    , card.card_type AS definition_card_type
    , card.status AS definition_card_status
  FROM hapa_metric_catalog c
  LEFT JOIN hapa_metric_definitions d ON d.metric_id = c.metric_id AND d.active = true
  LEFT JOIN LATERAL (
    SELECT dc.card_id, dc.card_type, dc.status
    FROM hapa_metric_definition_cards dc
    WHERE dc.metric_id = c.metric_id AND dc.status = 'active'
    ORDER BY dc.updated_at DESC
    LIMIT 1
  ) card ON true
  {where}
) metric_row;
"""
    return _public_json_query(sql)


def metrics_definition_cards(params: Dict[str, Any] | None = None) -> Dict[str, Any]:
    params = params or {}
    clauses = ["dc.status = 'active'"]
    metric_clause = _in_clause("dc.metric_id", _param_list(params, "metric_id", "metric_ids", "metricIds"))
    if metric_clause:
        clauses.append(metric_clause)
    where = " AND ".join(clauses)
    sql = f"""
SELECT json_build_object(
  'ok', true,
  'backend', 'postgres',
  'schema', 'hapa.metrics.definition-cards.v1',
  'cards', COALESCE(json_agg(row_to_json(card_row) ORDER BY metric_group, title), '[]'::json)
)
FROM (
  SELECT dc.card_id, dc.metric_id, dc.card_type, dc.title, dc.summary, c.metric_group,
         dc.owner, dc.status, dc.version, dc.unit, dc.operation, dc.chart_family,
         dc.source_id, dc.confidence, dc.content_json, dc.provenance_json, dc.updated_at
  FROM hapa_metric_definition_cards dc
  JOIN hapa_metric_catalog c ON c.metric_id = dc.metric_id
  WHERE {where}
) card_row;
"""
    return _public_json_query(sql)


def metrics_query(params: Dict[str, Any] | None = None) -> Dict[str, Any]:
    params = params or {}
    grain = str(_first(params, "grain", "time_unit", "timeUnit", default="day")).lower()
    if grain not in VALID_GRAINS:
        grain = "day"
    grain_parts = _grain_sql(grain)
    where = _filters(params)
    try:
        limit = max(1, min(int(_first(params, "limit", default=5000)), 50000))
    except (TypeError, ValueError):
        limit = 5000

    sql = f"""
WITH filtered AS (
  SELECT f.*, c.label AS metric_label, c.metric_group, c.default_operation
  FROM hapa_metric_facts f
  JOIN hapa_metric_catalog c ON c.metric_id = f.metric_id
  WHERE {where}
),
grouped AS (
  SELECT
    {grain_parts['bucket']}::date AS bucket_start,
    {grain_parts['label']} AS bucket_label,
    f.metric_id,
    min(f.metric_label) AS metric_label,
    min(f.metric_group) AS metric_group,
    f.persona_type,
    f.entity_type,
    COALESCE(f.segment, 'all') AS segment,
    min(f.unit) AS unit,
    CASE
      WHEN bool_or(f.operation IN ('average', 'ratio', 'share', 'index')) THEN avg(f.value)
      ELSE sum(f.value)
    END AS value,
    max(f.cumulative_value) AS cumulative_value,
    min(f.operation) AS operation,
    count(*) AS sample_count,
    min(f.observed_date) AS first_observed_date,
    max(f.observed_date) AS last_observed_date,
    avg(f.confidence) AS confidence
  FROM filtered f
  WHERE {grain_parts['bucket']} IS NOT NULL
  GROUP BY {grain_parts['bucket']}, {grain_parts['label']}, f.metric_id, f.persona_type, f.entity_type, COALESCE(f.segment, 'all')
  ORDER BY {grain_parts['bucket']}, f.metric_id, COALESCE(f.segment, 'all')
  LIMIT {limit}
)
SELECT json_build_object(
  'ok', true,
  'backend', 'postgres',
  'schema', 'hapa.metrics.query.v1',
  'query', json_build_object(
    'grain', { _quote(grain) },
    'filters', { _quote(json.dumps(params, separators=(',', ':'))) }::jsonb,
    'limit', {limit}
  ),
  'row_count', (SELECT count(*) FROM grouped),
  'rows', COALESCE(json_agg(row_to_json(grouped)), '[]'::json)
)
FROM grouped;
"""
    return _public_json_query(sql)


def metrics_summary(params: Dict[str, Any] | None = None) -> Dict[str, Any]:
    params = params or {}
    where = _filters(params)
    sql = f"""
WITH filtered AS (
  SELECT f.*, c.metric_group
  FROM hapa_metric_facts f
  JOIN hapa_metric_catalog c ON c.metric_id = f.metric_id
  WHERE {where}
),
group_counts AS (
  SELECT metric_group, count(DISTINCT metric_id) AS metric_count, count(*) AS fact_count
  FROM filtered
  GROUP BY metric_group
),
latest AS (
  SELECT DISTINCT ON (f.metric_id)
    f.metric_id,
    c.label,
    f.observed_date,
    f.value,
    f.cumulative_value,
    f.unit,
    f.segment
  FROM filtered f
  JOIN hapa_metric_catalog c ON c.metric_id = f.metric_id
  ORDER BY f.metric_id, f.observed_date DESC, f.loaded_at DESC
)
SELECT json_build_object(
  'ok', true,
  'backend', 'postgres',
  'schema', 'hapa.metrics.summary.v1',
  'totals', json_build_object(
    'metric_count', (SELECT count(DISTINCT metric_id) FROM filtered),
    'fact_count', (SELECT count(*) FROM filtered),
    'source_count', (SELECT count(*) FROM hapa_metric_sources),
    'freshness_count', (SELECT count(*) FROM hapa_metric_freshness),
    'min_date', (SELECT min(observed_date) FROM filtered),
    'max_date', (SELECT max(observed_date) FROM filtered)
  ),
  'groups', COALESCE((SELECT json_agg(row_to_json(group_counts) ORDER BY metric_group) FROM group_counts), '[]'::json),
  'latest', COALESCE((SELECT json_agg(row_to_json(latest) ORDER BY metric_id) FROM latest), '[]'::json)
);
"""
    return _public_json_query(sql)


def metrics_sources(
    params: Dict[str, Any] | None = None,
    *,
    allow_private_refs: bool = False,
) -> Dict[str, Any]:
    params = params or {}
    private_requested = _truthy(_first(params, "include_private_refs", "includePrivateRefs"))
    include_private_refs = private_requested and allow_private_refs
    source_ref_sql = "s.source_ref" if include_private_refs else "'[private-source-ref]'::text"
    error_summary_sql = (
        "w.error_summary"
        if include_private_refs
        else "CASE WHEN lower(trim(COALESCE(w.error_summary, ''))) IN ('', 'none') THEN '' ELSE 'adapter_error_redacted' END"
    )
    sql = f"""
SELECT json_build_object(
  'ok', true,
  'backend', 'postgres',
  'schema', 'hapa.metrics.sources.v1',
  'publication', json_build_object(
    'scope', 'aggregate_metrics',
    'private_refs_requested', {str(private_requested).lower()},
    'private_refs_included', {str(include_private_refs).lower()}
  ),
  'sources', COALESCE(json_agg(row_to_json(source_row) ORDER BY source_system, source_id), '[]'::json)
)
FROM (
  SELECT
    s.source_id,
    s.source_system,
    s.source_type,
    {source_ref_sql} AS source_ref,
    s.adapter_name,
    s.adapter_version,
    s.privacy_level,
    s.source_hash,
    s.source_metadata_json AS source_declaration,
    s.last_seen_at,
    w.last_attempted_at,
    w.last_success_at,
    w.latest_source_at,
    w.rows_scanned,
    w.rows_changed,
    w.status AS watermark_status,
    {error_summary_sql} AS error_summary
  FROM hapa_metric_sources s
  LEFT JOIN hapa_metric_watermarks w ON w.source_id = s.source_id
) source_row;
"""
    result = _json_query(sql)
    return result if include_private_refs else public_value(result)


def metrics_freshness(params: Dict[str, Any] | None = None) -> Dict[str, Any]:
    params = params or {}
    clauses = ["1=1"]
    metric_clause = _in_clause("f.metric_id", _param_list(params, "metric_id", "metric_ids", "metricIds"))
    status_clause = _in_clause("f.status", _param_list(params, "status", "statuses"))
    if metric_clause:
        clauses.append(metric_clause)
    if status_clause:
        clauses.append(status_clause)
    where = " AND ".join(clauses)
    sql = f"""
SELECT json_build_object(
  'ok', true,
  'backend', 'postgres',
  'schema', 'hapa.metrics.freshness.v1',
  'freshness', COALESCE(json_agg(row_to_json(freshness_row) ORDER BY metric_group, metric_id), '[]'::json)
)
FROM (
  SELECT
    f.metric_id,
    c.label,
    c.metric_group,
    f.source_id,
    s.source_system,
    s.source_type,
    f.last_value_at,
    f.last_refresh_at,
    f.lag_seconds,
    f.completeness,
    f.divergence_flag,
    f.divergence_summary,
    f.status,
    f.evidence_json,
    f.updated_at
  FROM hapa_metric_freshness f
  JOIN hapa_metric_catalog c ON c.metric_id = f.metric_id
  LEFT JOIN hapa_metric_sources s ON s.source_id = f.source_id
  WHERE {where}
) freshness_row;
"""
    return _public_json_query(sql)


def metrics_health(params: Dict[str, Any] | None = None) -> Dict[str, Any]:
    params = params or {}
    try:
        stale_after = max(300, min(int(_first(params, "stale_after_seconds", "staleAfterSeconds", default=129600)), 2592000))
    except (TypeError, ValueError):
        stale_after = 129600
    sources_result = metrics_sources()
    freshness_result = metrics_freshness(params)
    now = datetime.now(timezone.utc)

    def age_seconds(value: Any) -> float | None:
        if not value:
            return None
        try:
            text = str(value).replace("Z", "+00:00")
            timezone_suffix = text[-6:] if len(text) >= 6 and text[-6] in {"+", "-"} else ""
            timestamp = text[:-6] if timezone_suffix else text
            if "." in timestamp:
                base, fraction = timestamp.rsplit(".", 1)
                timestamp = f"{base}.{fraction[:6].ljust(6, '0')}"
            parsed = datetime.fromisoformat(timestamp + timezone_suffix)
            return max(0.0, (now - parsed.astimezone(timezone.utc)).total_seconds())
        except (TypeError, ValueError):
            return None

    source_health = []
    source_issue_ids = set()
    for source in sources_result.get("sources", []):
        refresh_age = age_seconds(source.get("last_success_at"))
        status = "current"
        reasons = []
        if source.get("watermark_status") != "completed" or source.get("error_summary"):
            status = "error"
            reasons.append(source.get("error_summary") or f"watermark_{source.get('watermark_status') or 'missing'}")
        if refresh_age is None or refresh_age > stale_after:
            status = "stale" if status == "current" else status
            reasons.append("refresh_age_exceeded")
        if status != "current":
            source_issue_ids.add(source.get("source_id"))
        source_health.append({
            "source_id": source.get("source_id"), "source_system": source.get("source_system"),
            "adapter_name": source.get("adapter_name"), "status": status, "reasons": reasons,
            "last_attempted_at": source.get("last_attempted_at"), "last_success_at": source.get("last_success_at"),
            "refresh_age_seconds": refresh_age, "rows_scanned": source.get("rows_scanned", 0),
            "rows_changed": source.get("rows_changed", 0), "error_summary": source.get("error_summary", ""),
        })
    metric_health = []
    for row in freshness_result.get("freshness", []):
        reasons = []
        if row.get("status") != "current": reasons.append(f"status_{row.get('status') or 'missing'}")
        if float(row.get("completeness") or 0) < 1: reasons.append("partial")
        if row.get("divergence_flag"): reasons.append("divergent")
        if row.get("source_id") in source_issue_ids: reasons.append("source_unhealthy")
        metric_health.append({
            "metric_id": row.get("metric_id"), "source_id": row.get("source_id"),
            "status": "current" if not reasons else "warning", "reasons": reasons,
            "last_value_at": row.get("last_value_at"), "last_refresh_at": row.get("last_refresh_at"),
            "value_lag_seconds": row.get("lag_seconds"), "completeness": row.get("completeness"),
            "divergence_flag": row.get("divergence_flag"), "divergence_summary": row.get("divergence_summary"),
        })
    source_issues = [row for row in source_health if row["status"] != "current"]
    metric_issues = [row for row in metric_health if row["status"] != "current"]
    status = "current" if not source_issues and not metric_issues else "degraded"
    return public_value({
        "ok": True, "backend": "postgres", "schema": "hapa.metrics.health.v1", "status": status,
        "checked_at": now.isoformat().replace("+00:00", "Z"), "stale_after_seconds": stale_after,
        "counts": {"sources": len(source_health), "source_issues": len(source_issues), "metrics": len(metric_health), "metric_issues": len(metric_issues)},
        "sources": source_health, "metrics": metric_health, "issues": {"sources": source_issues, "metrics": metric_issues},
    })


def metrics_export_json(params: Dict[str, Any] | None = None) -> Dict[str, Any]:
    params = dict(params or {})
    params.setdefault("limit", 50000)
    where = _filters(params)
    try:
        limit = max(1, min(int(_first(params, "limit", default=50000)), 100000))
    except (TypeError, ValueError):
        limit = 50000
    sql = f"""
SELECT json_build_object(
  'ok', true,
  'backend', 'postgres',
  'schema', 'hapa.metrics.export.v1',
  'format', 'json',
  'rows', COALESCE(json_agg(row_to_json(export_row)), '[]'::json)
)
FROM (
  SELECT
    f.observed_date AS date,
    f.period_day,
    to_char(f.period_week, 'IYYY-\"W\"IW') AS period_week,
    to_char(f.period_month, 'YYYY-MM') AS period_month,
    f.period_year,
    f.metric_id,
    c.label AS metric_label,
    c.metric_group,
    f.persona_type,
    f.entity_type,
    f.segment,
    f.value,
    f.cumulative_value,
    f.unit,
    s.source_system AS source,
    f.confidence,
    f.notes
  FROM hapa_metric_facts f
  JOIN hapa_metric_catalog c ON c.metric_id = f.metric_id
  LEFT JOIN hapa_metric_sources s ON s.source_id = f.source_id
  WHERE {where}
  ORDER BY f.observed_date, f.metric_id, f.segment
  LIMIT {limit}
) export_row;
"""
    return _public_json_query(sql)


def metrics_export_csv(params: Dict[str, Any] | None = None) -> Dict[str, Any]:
    params = dict(params or {})
    params.setdefault("limit", 100000)
    where = _filters(params)
    try:
        limit = max(1, min(int(_first(params, "limit", default=100000)), 200000))
    except (TypeError, ValueError):
        limit = 100000
    sql = f"""
COPY (
  SELECT
    f.observed_date AS date,
    f.period_day,
    to_char(f.period_week, 'IYYY-\"W\"IW') AS period_week,
    to_char(f.period_month, 'YYYY-MM') AS period_month,
    f.period_year,
    f.metric_id,
    c.label AS metric_label,
    c.metric_group,
    f.persona_type,
    f.entity_type,
    f.segment,
    f.value,
    f.cumulative_value,
    f.unit,
    s.source_system AS source,
    f.confidence,
    f.notes
  FROM hapa_metric_facts f
  JOIN hapa_metric_catalog c ON c.metric_id = f.metric_id
  LEFT JOIN hapa_metric_sources s ON s.source_id = f.source_id
  WHERE {where}
  ORDER BY f.observed_date, f.metric_id, f.segment
  LIMIT {limit}
) TO STDOUT WITH CSV HEADER
"""
    proc = _psql(["-c", sql])
    if proc.returncode != 0:
        return {"ok": False, "backend": "postgres", "error": "csv_export_failed", "stderr": proc.stderr.strip()}
    return {
        "ok": True,
        "backend": "postgres",
        "schema": "hapa.metrics.export.v1",
        "format": "csv",
        "csv": redact_private_refs(proc.stdout),
    }


def metrics_bundle(params: Dict[str, Any] | None = None) -> Dict[str, Any]:
    """Prepare a protocol-safe metric bundle for agents and Hapa apps."""
    params = dict(params or {})
    requested_ids = _param_list(params, "metric_id", "metric_ids", "metricIds")
    catalog_result = metrics_catalog()
    if not catalog_result.get("ok"):
        return catalog_result
    catalog = catalog_result.get("metrics", [])
    available = {metric["metric_id"]: metric for metric in catalog}
    metric_ids = sorted(dict.fromkeys(requested_ids or available.keys()))
    unknown = [metric_id for metric_id in metric_ids if metric_id not in available]
    if unknown:
        return {"ok": False, "backend": "postgres", "error": "unknown_metric_ids", "metric_ids": unknown}
    metric_ids = metric_ids[:100]
    grain = str(_first(params, "grain", "time_unit", "timeUnit", default="month")).lower()
    if grain not in VALID_GRAINS:
        grain = "month"
    query_params: Dict[str, Any] = {"metric_ids": metric_ids, "grain": grain, "limit": _first(params, "limit", default=50000)}
    for key in ("start", "end", "trailing_count", "trailing_unit", "persona_type", "entity_type", "entity_id", "segment", "operation"):
        value = _first(params, key)
        if value not in (None, ""):
            query_params[key] = value
    if "trailing_count" in query_params:
        try:
            query_params["trailing_count"] = max(1, min(int(query_params["trailing_count"]), 10000))
        except (TypeError, ValueError):
            query_params["trailing_count"] = 30
    query_result = metrics_query(query_params)
    if not query_result.get("ok"):
        return query_result
    freshness_result = metrics_freshness({"metric_ids": metric_ids})
    summary_result = metrics_summary(query_params)
    sources_result = metrics_sources()
    selected_catalog = [available[metric_id] for metric_id in metric_ids]
    source_ids = {str((metric.get("source_policy_json") or {}).get("source_id") or "") for metric in selected_catalog}
    selected_sources = [source for source in sources_result.get("sources", []) if source.get("source_id") in source_ids]
    freshness_by_metric = {row["metric_id"]: row for row in freshness_result.get("freshness", [])}
    latest_by_metric = {row["metric_id"]: row for row in summary_result.get("latest", [])}
    cards = []
    for metric in selected_catalog:
        metric_id = metric["metric_id"]
        cards.append({
            "metric_id": metric_id,
            "card_id": metric.get("definition_card_id"),
            "card_type": metric.get("definition_card_type"),
            "label": metric.get("label"),
            "metric_group": metric.get("metric_group"),
            "unit": metric.get("unit"),
            "operation": metric.get("definition_operation") or metric.get("default_operation"),
            "chart_family": metric.get("chart_family"),
            "formula_text": metric.get("formula_text"),
            "latest": latest_by_metric.get(metric_id),
            "freshness": freshness_by_metric.get(metric_id),
            "presentation": {
                "preferred_chart": metric.get("chart_family") or "time_series",
                "supports_chart_details": True,
                "supports_period_and_cumulative": (metric.get("definition_operation") or metric.get("default_operation")) == "sum",
            },
        })
    accepted_query = {
        "metric_ids": metric_ids, "grain": grain,
        "start": query_params.get("start"), "end": query_params.get("end"),
        "trailing_count": query_params.get("trailing_count"), "trailing_unit": query_params.get("trailing_unit"),
        "persona_type": query_params.get("persona_type"), "entity_type": query_params.get("entity_type"),
        "segment": query_params.get("segment"), "operation": query_params.get("operation"),
    }
    digest = hashlib.sha256(json.dumps(accepted_query, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()[:20]
    return public_value({
        "ok": True,
        "backend": "postgres",
        "canonical_backend": "postgres",
        "schema": "hapa.metrics.bundle.v1",
        "bundle_id": f"metrics-bundle-{digest}",
        "generated_at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
        "query": accepted_query,
        "metric_count": len(metric_ids),
        "row_count": query_result.get("row_count", 0),
        "cards": cards,
        "rows": query_result.get("rows", []),
        "sources": selected_sources,
        "source_hierarchy": ["live_source_systems", "overwind_postgres", "elasticsearch_and_redis_projections", "static_compatibility_exports"],
        "usage": {
            "agent": "Use cards for definitions/freshness and rows for analysis; cite bundle_id and source_id in derived reports.",
            "app": "Render cards/rows directly; do not scrape dashboard DOM or treat Redis/Elasticsearch as durable truth.",
            "human": "Open the Hapa Productivity Metrics Dashboard for interactive chart details and date controls.",
        },
    })
