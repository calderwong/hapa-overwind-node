"""Authenticated durable ingress for Universal Hapa Card events."""

from __future__ import annotations

import json
from collections import Counter
from typing import Any, Dict, Iterable, Mapping, Optional, Sequence, Set

from .card_events import CardEventError, validate_card_event
from .card_ledger import CardLedgerError, append_card_event, psql


INGRESS_SCHEMA = "hapa.card.ingress-response.v1"


def parse_authenticated_origins(value: Any) -> Set[str]:
    if isinstance(value, str):
        return {item.strip() for item in value.split(",") if item.strip()}
    if isinstance(value, Sequence):
        return {str(item).strip() for item in value if str(item).strip()}
    return set()


def _sql_literal(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def record_card_conflict(
    event: Any,
    *,
    reason_code: str,
    diagnostics: Mapping[str, Any],
    database: Optional[str] = None,
) -> Optional[int]:
    packet = event if isinstance(event, Mapping) else {"raw": event}
    origin = packet.get("origin") if isinstance(packet.get("origin"), Mapping) else {}
    raw_event = json.dumps(packet, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    raw_diagnostics = json.dumps(dict(diagnostics), ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    sql = f"""
    INSERT INTO hapa_card_conflicts(origin_node, origin_sequence, card_id, event_id, reason_code, diagnostics, event_json)
    VALUES (
      NULLIF({_sql_literal(str(origin.get('node') or ''))}, ''),
      CASE WHEN {_sql_literal(str(origin.get('sequence') or ''))} ~ '^[0-9]+$' THEN {_sql_literal(str(origin.get('sequence') or ''))}::BIGINT ELSE NULL END,
      NULLIF({_sql_literal(str(packet.get('card_id') or ''))}, ''),
      NULLIF({_sql_literal(str(packet.get('event_id') or ''))}, ''),
      {_sql_literal(reason_code)}, {_sql_literal(raw_diagnostics)}::jsonb, {_sql_literal(raw_event)}::jsonb
    ) RETURNING conflict_id;
    """
    proc = psql(sql, database=database)
    if proc.returncode != 0:
        return None
    line = next((line.strip() for line in proc.stdout.splitlines() if line.strip()), "")
    return int(line) if line.isdigit() else None


def classify_ledger_error(message: str) -> tuple[str, int]:
    lowered = message.lower()
    if "origin sequence fork" in lowered:
        return "origin_sequence_fork", 409
    if "sequence gap" in lowered or "sequence must begin" in lowered:
        return "origin_sequence_gap", 409
    if "stale or gapped expected revision" in lowered:
        return "revision_conflict", 409
    if "previous event digest" in lowered:
        return "digest_chain_conflict", 409
    if "lamport" in lowered:
        return "causal_clock_conflict", 409
    if "cycle" in lowered:
        return "relationship_cycle", 409
    if "dangling relationship" in lowered:
        return "relationship_dangling_reference", 409
    if "relationship identity collision" in lowered:
        return "relationship_identity_collision", 409
    if "relationship is absent or already tombstoned" in lowered:
        return "relationship_state_conflict", 409
    if "alias collision" in lowered:
        return "alias_collision", 409
    if "unique constraint" in lowered or "duplicate key" in lowered:
        return "idempotency_conflict", 409
    if "check constraint" in lowered or "invalid input" in lowered:
        return "database_contract_violation", 422
    return "ledger_rejected", 409


def append_ingress_event(
    event: Any,
    *,
    authenticated_origins: Iterable[str],
    database: Optional[str] = None,
) -> Dict[str, Any]:
    origins = {str(item) for item in authenticated_origins if str(item)}
    packet = event if isinstance(event, Mapping) else {}
    event_origin = packet.get("origin", {}).get("node") if isinstance(packet.get("origin"), Mapping) else None
    if not event_origin or event_origin not in origins:
        conflict_id = record_card_conflict(
            event,
            reason_code="origin_identity_mismatch",
            diagnostics={"authenticated_origins": sorted(origins), "event_origin": event_origin},
            database=database,
        )
        return {
            "ok": False, "schema": INGRESS_SCHEMA, "outcome": "origin_identity_mismatch",
            "event_id": packet.get("event_id"), "http_status": 403, "conflict_id": conflict_id,
        }
    try:
        validate_card_event(packet)
    except CardEventError as exc:
        conflict_id = record_card_conflict(
            packet, reason_code="invalid_event", diagnostics={"error": str(exc)}, database=database
        )
        return {
            "ok": False, "schema": INGRESS_SCHEMA, "outcome": "invalid_event",
            "event_id": packet.get("event_id"), "http_status": 422,
            "error": str(exc), "conflict_id": conflict_id,
        }
    try:
        acknowledgement = append_card_event(packet, database=database)
    except CardLedgerError as exc:
        outcome, http_status = classify_ledger_error(str(exc))
        conflict_id = record_card_conflict(
            packet, reason_code=outcome, diagnostics={"error": str(exc)}, database=database
        )
        return {
            "ok": False, "schema": INGRESS_SCHEMA, "outcome": outcome,
            "event_id": packet.get("event_id"), "http_status": http_status,
            "error": str(exc), "conflict_id": conflict_id,
        }
    return {
        "schema": INGRESS_SCHEMA,
        **acknowledgement,
        "durable": True,
        "authoritative_backend": "postgres",
        "http_status": 200 if acknowledgement.get("outcome") == "idempotent_duplicate" else 201,
    }


def append_ingress_batch(
    events: Any,
    *,
    authenticated_origins: Iterable[str],
    database: Optional[str] = None,
) -> Dict[str, Any]:
    if not isinstance(events, list):
        return {
            "ok": False, "schema": "hapa.card.ingress-batch-response.v1",
            "outcome": "invalid_batch", "results": [], "http_status": 422,
        }
    indexed = list(enumerate(events))

    def order_key(item):
        index, event = item
        if not isinstance(event, Mapping):
            return ("~invalid", 2**63 - 1, index)
        origin = event.get("origin") if isinstance(event.get("origin"), Mapping) else {}
        sequence = origin.get("sequence") if isinstance(origin.get("sequence"), int) else 2**63 - 1
        return (str(origin.get("node") or "~invalid"), sequence, index)

    processed: Dict[int, Dict[str, Any]] = {}
    for index, event in sorted(indexed, key=order_key):
        processed[index] = append_ingress_event(
            event, authenticated_origins=authenticated_origins, database=database
        )
    results = [processed[index] for index in range(len(events))]
    outcomes = Counter(result.get("outcome") for result in results)
    failures = sum(1 for result in results if not result.get("ok"))
    return {
        "ok": failures == 0,
        "schema": "hapa.card.ingress-batch-response.v1",
        "outcome": "accepted" if failures == 0 else "partial",
        "input_count": len(events),
        "accepted_count": len(events) - failures,
        "failed_count": failures,
        "outcome_counts": dict(sorted(outcomes.items())),
        "results": results,
        "http_status": 200 if failures == 0 else 207,
    }
