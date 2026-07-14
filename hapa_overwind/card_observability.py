"""Card convergence SLOs, drift gates, and privacy-safe API latency telemetry."""
from __future__ import annotations

import json
import math
import subprocess
import threading
from collections import defaultdict, deque
from datetime import datetime, timezone
from typing import Any, Dict, Mapping, Optional

from .card_ledger import psql
from .card_search import _http as es_http

SCHEMA = "hapa.card.observability.v1"
SLO_DEFINITIONS = {
    "subscriber_lag_events": {"target": 0, "severity": "critical"},
    "outbox_oldest_pending_seconds": {"target_max": 60, "severity": "critical"},
    "elasticsearch_projection_lag_events": {"target": 0, "severity": "critical"},
    "redis_projection_lag_events": {"target": 0, "severity": "critical"},
    "dead_letters": {"target": 0, "severity": "critical"},
    "api_error_rate": {"target_max": 0.01, "severity": "warning"},
    "api_p95_ms": {"read": 250, "search": 750, "append": 1000, "comment": 1000, "lineage": 750},
}


class CardLatencyRegistry:
    def __init__(self, max_samples: int = 4096):
        self.max_samples = max_samples
        self._samples: Dict[tuple[str, str], deque[tuple[float, int]]] = defaultdict(lambda: deque(maxlen=max_samples))
        self._lock = threading.Lock()

    def observe(self, operation: str, backend: str, duration_ms: float, status: int) -> None:
        with self._lock:
            self._samples[(operation, backend)].append((max(0.0, float(duration_ms)), int(status)))

    @staticmethod
    def _percentile(values: list[float], q: float) -> float:
        if not values:
            return 0.0
        values = sorted(values)
        return round(values[min(len(values) - 1, max(0, math.ceil(q * len(values)) - 1))], 3)

    def snapshot(self) -> list[Dict[str, Any]]:
        with self._lock:
            rows = []
            for (operation, backend), samples in sorted(self._samples.items()):
                values = [x[0] for x in samples]
                failures = sum(1 for _, status in samples if status >= 400)
                rows.append({
                    "operation": operation, "backend": backend, "count": len(values),
                    "p50_ms": self._percentile(values, 0.50), "p95_ms": self._percentile(values, 0.95),
                    "p99_ms": self._percentile(values, 0.99), "error_rate": round(failures / len(values), 6) if values else 0.0,
                })
            return rows


CARD_LATENCY = CardLatencyRegistry()


def classify_operation(method: str, path: str) -> str:
    if "/comments" in path:
        return "comment"
    if "/lineage" in path or "/relationships" in path:
        return "lineage"
    if path in {"/v1/cards", "/v1/cards/search"} and method == "GET":
        return "search"
    if path.startswith("/v1/cards") and method == "GET":
        return "read"
    if path.startswith("/v1/cards") and method == "POST":
        return "append"
    return "other"


def observe_request(method: str, path: str, duration_ms: float, status: int, payload: Optional[Mapping[str, Any]] = None) -> None:
    if not path.startswith("/v1/cards") or path.startswith("/v1/cards/observability"):
        return
    backend = str((payload or {}).get("serving_backend") or ("postgres" if method == "POST" else "unknown"))
    CARD_LATENCY.observe(classify_operation(method, path), backend, duration_ms, status)


def _json(sql: str, database: Optional[str] = None) -> Any:
    proc = psql(sql, database=database)
    if proc.returncode:
        raise RuntimeError(proc.stderr.strip())
    raw = next((line for line in reversed(proc.stdout.splitlines()) if line.strip()), "null")
    return json.loads(raw)


def _redis_probe(prefix: str) -> Dict[str, Any]:
    cli = "/opt/homebrew/bin/redis-cli"
    def command(*args: str) -> str:
        proc = subprocess.run([cli, *args], text=True, capture_output=True, check=False, timeout=5)
        if proc.returncode:
            raise RuntimeError(proc.stderr.strip())
        return proc.stdout.strip()
    score = command("ZREVRANGE", f"{prefix}:index:ledger", "0", "0", "WITHSCORES").splitlines()
    watermark = int(float(score[-1])) if score else 0
    heads = int(command("SCARD", f"{prefix}:cards:active") or 0) + int(command("SCARD", f"{prefix}:cards:tombstoned") or 0)
    stream_length = int(command("XLEN", f"{prefix}:stream") or 0)
    groups_raw = subprocess.run([cli, "--json", "XINFO", "GROUPS", f"{prefix}:stream"], text=True, capture_output=True, check=False, timeout=5)
    groups = json.loads(groups_raw.stdout) if groups_raw.returncode == 0 and groups_raw.stdout.strip() else []
    return {"available": True, "watermark": watermark, "head_count": heads, "stream_length": stream_length,
            "stream_pending": sum(int(x.get("pending", 0)) for x in groups), "consumer_groups": len(groups)}


def _elasticsearch_probe() -> Dict[str, Any]:
    result = es_http("POST", "/hapa_cards_current/_search", {"size": 0, "track_total_hits": True,
        "aggs": {"watermark": {"max": {"field": "ledger_position"}}}})
    total = result.get("hits", {}).get("total", 0)
    if isinstance(total, dict):
        total = total.get("value", 0)
    return {"available": True, "watermark": int((result.get("aggregations", {}).get("watermark", {}).get("value") or 0)),
            "document_count": int(total)}


def status(database: Optional[str] = None, overrides: Optional[Mapping[str, Any]] = None) -> Dict[str, Any]:
    now = datetime.now(timezone.utc)
    core = _json("""WITH h AS (SELECT coalesce(max(ledger_position),0) head,count(DISTINCT card_id) cards FROM hapa_card_events),
      p AS (SELECT count(*) depth,coalesce(max(extract(epoch from (now()-available_at))),0) oldest FROM hapa_card_outbox_deliveries WHERE delivered_at IS NULL),
      d AS (SELECT count(*) n FROM hapa_card_dead_letters WHERE resolved_at IS NULL),
      c AS (SELECT count(*) n FROM hapa_card_conflicts WHERE status='quarantined')
      SELECT jsonb_build_object('head',h.head,'cards',h.cards,'outbox_depth',p.depth,'oldest_pending_seconds',round(p.oldest::numeric,3),'dead_letters',d.n,'conflicts',c.n)::text FROM h,p,d,c;""", database)
    origins = _json("""SELECT coalesce(jsonb_agg(jsonb_build_object('origin_node',origin_node,'source_head',last_origin_sequence,
      'acknowledged_head',last_origin_sequence,'lag',0,'ledger_position',last_ledger_position,'last_event_id',last_event_id,
      'seconds_since_last_ack',round(extract(epoch from(now()-updated_at))::numeric,3),'state','acknowledged') ORDER BY origin_node),'[]'::jsonb)::text
      FROM hapa_card_producer_watermarks;""", database)
    subscribers = _json(f"""WITH s AS (
      SELECT subscriber_id,subscriber_kind kind,coalesce((config->>'freshness_slo_seconds')::int,30) slo FROM hapa_card_subscribers WHERE active
      UNION SELECT subscriber_id,'snapshot-delta-client',coalesce((config->>'freshness_slo_seconds')::int,120) FROM hapa_card_subscription_clients WHERE active),
      h AS (SELECT coalesce(max(ledger_position),0) head FROM hapa_card_events)
      SELECT coalesce(jsonb_agg(jsonb_build_object('subscriber_id',s.subscriber_id,'kind',s.kind,'cursor',coalesce(c.last_ledger_position,0),
      'head',h.head,'lag',h.head-coalesce(c.last_ledger_position,0),'oldest_pending_cursor',CASE WHEN coalesce(c.last_ledger_position,0)<h.head THEN coalesce(c.last_ledger_position,0)+1 END,
      'freshness_slo_seconds',s.slo,'seconds_since_ack',CASE WHEN c.updated_at IS NULL THEN null ELSE round(extract(epoch from(now()-c.updated_at))::numeric,3) END,
      'state',CASE WHEN coalesce(c.last_ledger_position,0)=h.head THEN 'current' WHEN coalesce(c.last_ledger_position,0)=0 THEN 'bootstrap_required' ELSE 'lagging' END) ORDER BY s.subscriber_id),'[]'::jsonb)::text
      FROM s CROSS JOIN h LEFT JOIN hapa_card_subscriber_checkpoints c ON c.subscriber_id=s.subscriber_id AND c.stream_name='hapa-card-events';""", database)
    delivery = _json("""SELECT jsonb_build_object('delivered',count(*) filter(where d.delivered_at is not null),
      'p50_ms',round((percentile_cont(.5) within group(order by extract(epoch from(d.delivered_at-o.created_at))*1000))::numeric,3),
      'p95_ms',round((percentile_cont(.95) within group(order by extract(epoch from(d.delivered_at-o.created_at))*1000))::numeric,3),
      'p99_ms',round((percentile_cont(.99) within group(order by extract(epoch from(d.delivered_at-o.created_at))*1000))::numeric,3))::text
      FROM hapa_card_outbox_deliveries d JOIN hapa_card_outbox o USING(outbox_id) WHERE d.delivered_at is not null;""", database)
    prefix = _json("SELECT to_jsonb(coalesce((SELECT config->>'key_prefix' FROM hapa_card_subscribers WHERE subscriber_id='redis-card-plane'),'hapa:card:relay'))::text;", database)
    try: redis = _redis_probe(str(prefix))
    except Exception as exc: redis = {"available": False, "error": str(exc), "watermark": 0, "head_count": 0, "stream_pending": 0}
    try: elasticsearch = _elasticsearch_probe()
    except Exception as exc: elasticsearch = {"available": False, "error": str(exc), "watermark": 0, "document_count": 0}
    overrides = dict(overrides or {})
    redis.update(overrides.get("redis") or {})
    elasticsearch.update(overrides.get("elasticsearch") or {})
    redis["lag"] = max(0, int(core["head"]) - int(redis.get("watermark") or 0))
    elasticsearch["lag"] = max(0, int(core["head"]) - int(elasticsearch.get("watermark") or 0))
    redis["stale_key_count"] = int((overrides.get("redis") or {}).get("stale_key_count", max(0, int(core["cards"]) - int(redis.get("head_count") or 0))))
    elasticsearch["stale_document_count"] = int((overrides.get("elasticsearch") or {}).get("stale_document_count", max(0, int(core["cards"]) - int(elasticsearch.get("document_count") or 0))))
    failures = []
    for item in subscribers:
        if int(item["lag"]) > 0: failures.append({"gate": "subscriber_lag", "subject": item["subscriber_id"], "observed": item["lag"], "target": 0, "repair": "replay snapshot/deltas and acknowledge cursor"})
    if int(core["dead_letters"]): failures.append({"gate": "dead_letters", "observed": core["dead_letters"], "target": 0, "repair": "inspect and requeue through audited admin repair"})
    if int(core["outbox_depth"]) and float(core["oldest_pending_seconds"]) > 60: failures.append({"gate": "outbox_age", "observed": core["oldest_pending_seconds"], "target_max": 60, "repair": "inspect relay leases and subscriber errors"})
    if not elasticsearch.get("available") or elasticsearch["lag"] or elasticsearch["stale_document_count"]: failures.append({"gate": "elasticsearch_drift", "observed": {"lag": elasticsearch["lag"], "stale_documents": elasticsearch["stale_document_count"]}, "target": 0, "repair": "run versioned Card index rebuild and alias swap"})
    if not redis.get("available") or redis["lag"] or redis["stale_key_count"]: failures.append({"gate": "redis_drift", "observed": {"lag": redis["lag"], "stale_keys": redis["stale_key_count"]}, "target": 0, "repair": "replay Redis hot plane from committed Postgres outbox"})
    return {"ok": not failures, "schema": SCHEMA, "generated_at": now.isoformat(), "privacy": "aggregate-only; no Card content",
        "slo_definitions": SLO_DEFINITIONS, "ledger": {"head": core["head"], "cards": core["cards"]}, "origins": origins,
        "subscribers": subscribers, "outbox": {"depth": core["outbox_depth"], "oldest_pending_seconds": core["oldest_pending_seconds"], **delivery},
        "dead_letters": core["dead_letters"], "conflicts": core["conflicts"], "redis": redis, "elasticsearch": elasticsearch,
        "api_latency": CARD_LATENCY.snapshot(), "failing_gates": failures, "consistency_state": "healthy" if not failures else "degraded"}
