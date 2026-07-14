"""Transactional Card outbox relay to Redis, Elasticsearch, and durable feeds."""

from __future__ import annotations

import hashlib
import json
import subprocess
from typing import Any, Dict, Mapping, Optional
from urllib.parse import quote
from urllib.request import Request, urlopen

from .card_contract import canonical_json
from .card_ledger import CardLedgerError, psql
from .card_redis import apply_card_hot_event
from .card_search import index_card_from_postgres


REDIS_CLI = "/opt/homebrew/bin/redis-cli"
ELASTICSEARCH_URL = "http://127.0.0.1:9200"


def _sql_literal(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def _json_result(proc, label: str) -> Dict[str, Any]:
    if proc.returncode != 0:
        raise CardLedgerError(proc.stderr.strip() or f"{label} failed")
    line = next((line.strip() for line in proc.stdout.splitlines() if line.strip()), "")
    if not line:
        raise CardLedgerError(f"{label} returned no JSON")
    return json.loads(line)


def register_card_subscriber(
    subscriber_id: str,
    subscriber_kind: str,
    config: Optional[Mapping[str, Any]] = None,
    *,
    database: Optional[str] = None,
) -> Dict[str, Any]:
    raw_config = json.dumps(dict(config or {}), sort_keys=True, separators=(",", ":"))
    sql = f"""
    INSERT INTO hapa_card_subscribers(subscriber_id, subscriber_kind, active, config, updated_at)
    VALUES ({_sql_literal(subscriber_id)}, {_sql_literal(subscriber_kind)}, true, {_sql_literal(raw_config)}::jsonb, now())
    ON CONFLICT (subscriber_id) DO UPDATE SET subscriber_kind=EXCLUDED.subscriber_kind, active=true, config=EXCLUDED.config, updated_at=now();
    INSERT INTO hapa_card_outbox_deliveries(subscriber_id, outbox_id, event_id, available_at)
    SELECT {_sql_literal(subscriber_id)}, outbox_id, event_id, available_at FROM hapa_card_outbox
    ON CONFLICT DO NOTHING;
    SELECT jsonb_build_object('ok',true,'subscriber_id',{_sql_literal(subscriber_id)},'subscriber_kind',{_sql_literal(subscriber_kind)})::text;
    """
    return _json_result(psql(sql, database=database), "subscriber registration")


def claim_card_outbox(
    subscriber_id: str,
    worker_id: str,
    *,
    limit: int = 100,
    lease_seconds: int = 60,
    database: Optional[str] = None,
) -> Dict[str, Any]:
    sql = f"SELECT hapa_claim_card_outbox({_sql_literal(subscriber_id)}, {_sql_literal(worker_id)}, {int(limit)}, {int(lease_seconds)})::text;"
    return _json_result(psql(sql, database=database), "outbox claim")


def ack_card_outbox(
    subscriber_id: str,
    event_id: str,
    worker_id: str,
    effect_digest: str,
    *,
    database: Optional[str] = None,
) -> Dict[str, Any]:
    sql = f"SELECT hapa_ack_card_outbox({_sql_literal(subscriber_id)}, {_sql_literal(event_id)}, {_sql_literal(worker_id)}, {_sql_literal(effect_digest)})::text;"
    return _json_result(psql(sql, database=database), "outbox acknowledgement")


def nack_card_outbox(
    subscriber_id: str,
    event_id: str,
    worker_id: str,
    error: str,
    *,
    max_attempts: int = 5,
    database: Optional[str] = None,
) -> Dict[str, Any]:
    sql = f"SELECT hapa_nack_card_outbox({_sql_literal(subscriber_id)}, {_sql_literal(event_id)}, {_sql_literal(worker_id)}, {_sql_literal(error)}, {int(max_attempts)})::text;"
    return _json_result(psql(sql, database=database), "outbox negative acknowledgement")


def _record_effect(item: Mapping[str, Any], effect_digest: str, effect_ref: str, *, database: Optional[str]) -> bool:
    sql = f"""
    INSERT INTO hapa_card_delivery_effects(subscriber_id, event_id, outbox_id, effect_digest, effect_ref)
    VALUES ({_sql_literal(str(item['subscriber_id']))}, {_sql_literal(str(item['event_id']))}, {int(item['outbox_id'])}, {_sql_literal(effect_digest)}, {_sql_literal(effect_ref)})
    ON CONFLICT (subscriber_id, event_id) DO NOTHING
    RETURNING 1;
    """
    proc = psql(sql, database=database)
    if proc.returncode != 0:
        raise CardLedgerError(proc.stderr.strip())
    return any(line.strip() == "1" for line in proc.stdout.splitlines())


def _redis_effect(item: Mapping[str, Any]) -> str:
    return str(apply_card_hot_event(item)["effect_ref"])


def _elasticsearch_effect(item: Mapping[str, Any], *, database: Optional[str] = None) -> str:
    return index_card_from_postgres(item, database=database)


def _feed_effect(item: Mapping[str, Any], *, database: Optional[str]) -> str:
    raw_event = json.dumps(item["event"], sort_keys=True, separators=(",", ":"))
    sql = f"""
    INSERT INTO hapa_card_feed_events(subscriber_id, event_id, outbox_id, ledger_position, card_id, event_type, event_json, created_at)
    VALUES ({_sql_literal(str(item['subscriber_id']))}, {_sql_literal(str(item['event_id']))}, {int(item['outbox_id'])}, {int(item['ledger_position'])},
            {_sql_literal(str(item['card_id']))}, {_sql_literal(str(item['event_type']))}, {_sql_literal(raw_event)}::jsonb,
            ({_sql_literal(str(item['event']['received_at']))})::timestamptz)
    ON CONFLICT (subscriber_id, event_id) DO NOTHING;
    """
    proc = psql(sql, database=database)
    if proc.returncode != 0:
        raise CardLedgerError(proc.stderr.strip())
    return f"feed:{item['subscriber_id']}:{item['event_id']}"


def deliver_card_outbox_item(
    item: Mapping[str, Any],
    worker_id: str,
    *,
    database: Optional[str] = None,
    acknowledge: bool = True,
) -> Dict[str, Any]:
    kind = item.get("subscriber_kind")
    if kind == "redis":
        effect_ref = _redis_effect(item)
    elif kind == "elasticsearch":
        effect_ref = _elasticsearch_effect(item, database=database)
    elif kind == "feed":
        effect_ref = _feed_effect(item, database=database)
    else:
        raise RuntimeError(f"unsupported Card subscriber kind: {kind}")
    effect_digest = "sha256:" + hashlib.sha256(canonical_json(item["event"]).encode("utf-8")).hexdigest()
    inserted = _record_effect(item, effect_digest, effect_ref, database=database)
    result = {
        "ok": True, "event_id": item["event_id"], "effect_ref": effect_ref,
        "effect_digest": effect_digest, "new_logical_effect": inserted,
        "acknowledged": False,
    }
    if acknowledge:
        result["ack"] = ack_card_outbox(
            str(item["subscriber_id"]), str(item["event_id"]), worker_id, effect_digest, database=database
        )
        result["acknowledged"] = True
    return result


def relay_card_outbox_once(
    subscriber_id: str,
    worker_id: str,
    *,
    limit: int = 100,
    lease_seconds: int = 60,
    max_attempts: int = 5,
    database: Optional[str] = None,
) -> Dict[str, Any]:
    claim = claim_card_outbox(subscriber_id, worker_id, limit=limit, lease_seconds=lease_seconds, database=database)
    delivered = []
    failed = []
    for item in claim.get("items", []):
        try:
            delivered.append(deliver_card_outbox_item(item, worker_id, database=database))
        except Exception as exc:  # noqa: BLE001
            nack = nack_card_outbox(
                subscriber_id, str(item["event_id"]), worker_id, str(exc), max_attempts=max_attempts, database=database
            )
            failed.append({"event_id": item["event_id"], "error": str(exc), "nack": nack})
    return {
        "ok": not failed,
        "subscriber_id": subscriber_id,
        "worker_id": worker_id,
        "claimed": len(claim.get("items", [])),
        "delivered": delivered,
        "failed": failed,
    }
