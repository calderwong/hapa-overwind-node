"""Collision-aware, idempotent legacy Card identity migration planner."""

from __future__ import annotations

import hashlib
from collections import defaultdict
from typing import Any, Dict, Iterable, List, Mapping, Set

from .card_contract import canonical_global_id, canonical_json, normalize_card
from .card_events import make_card_event


MIGRATION_SCHEMA = "hapa.card.legacy-alias-migration.v1"


def _fingerprint(record: Mapping[str, Any]) -> str:
    supplied = record.get("source_fingerprint")
    if isinstance(supplied, str) and supplied.startswith("sha256:") and len(supplied) == 71:
        return supplied
    material = {
        "source_node": record.get("source_node"),
        "source_local_id": record.get("source_local_id"),
        "source_ref": record.get("source_ref"),
        "source_schema": record.get("source_schema"),
        "snapshot": record.get("snapshot"),
    }
    return "sha256:" + hashlib.sha256(canonical_json(material).encode("utf-8")).hexdigest()


def plan_legacy_card_migration(records: Iterable[Mapping[str, Any]]) -> Dict[str, Any]:
    normalized: List[Dict[str, Any]] = []
    for raw in records:
        source_node = str(raw.get("source_node") or "")
        source_local_id = str(raw.get("source_local_id") or "")
        if not source_node or not source_local_id or not isinstance(raw.get("snapshot"), Mapping):
            raise ValueError("legacy migration records require source_node, source_local_id, and snapshot")
        item = dict(raw)
        item["card_id"] = canonical_global_id(source_node, source_local_id)
        item["source_fingerprint"] = _fingerprint(raw)
        item["observed_at"] = str(raw.get("observed_at") or "1970-01-01T00:00:00Z")
        item["aliases"] = sorted({str(v) for v in raw.get("aliases", []) if str(v)})
        normalized.append(item)

    normalized.sort(key=lambda row: (
        row["source_node"], row["source_local_id"], row["observed_at"], row["source_fingerprint"]
    ))
    deduped: List[Dict[str, Any]] = []
    seen_observations: Set[tuple] = set()
    duplicate_observations = 0
    for row in normalized:
        key = (row["card_id"], row["source_fingerprint"])
        if key in seen_observations:
            duplicate_observations += 1
            continue
        seen_observations.add(key)
        deduped.append(row)

    alias_cards: Dict[str, Set[str]] = defaultdict(set)
    alias_refs: Dict[str, Set[str]] = defaultdict(set)
    for row in deduped:
        for alias in row["aliases"]:
            alias_cards[alias].add(row["card_id"])
            alias_refs[alias].add(str(row.get("source_ref") or ""))
    ambiguous = {alias: cards for alias, cards in alias_cards.items() if len(cards) > 1}

    by_card: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    for row in deduped:
        by_card[row["card_id"]].append(row)

    origin_sequences: Dict[str, int] = defaultdict(int)
    events: List[Dict[str, Any]] = []
    mappings: List[Dict[str, Any]] = []
    quarantines: List[Dict[str, Any]] = []
    for card_id in sorted(by_card):
        observations = sorted(by_card[card_id], key=lambda row: (row["observed_at"], row["source_fingerprint"]))
        first = observations[0]
        migration_origin = f"legacy-migration/{first['source_node']}"
        previous_digest = None
        previous_event_id = None
        source_fingerprints = []
        for index, row in enumerate(observations):
            origin_sequences[migration_origin] += 1
            allowed_aliases = [alias for alias in row["aliases"] if alias not in ambiguous]
            for alias in row["aliases"]:
                if alias in ambiguous:
                    quarantines.append({
                        "reason_code": "legacy_alias_collision",
                        "alias": alias,
                        "card_id": card_id,
                        "source_node": row["source_node"],
                        "source_local_id": row["source_local_id"],
                        "source_ref": row.get("source_ref"),
                        "source_fingerprint": row["source_fingerprint"],
                    })
            authoritative = {
                "legacy_snapshot": row["snapshot"],
                "migration_observation": {
                    "source_node": row["source_node"],
                    "source_local_id": row["source_local_id"],
                    "source_ref": row.get("source_ref"),
                    "source_schema": row.get("source_schema"),
                    "source_fingerprint": row["source_fingerprint"],
                    "observed_at": row["observed_at"],
                    "history_claim": "observed_snapshot_only",
                },
            }
            envelope = normalize_card(
                origin_node=row["source_node"],
                origin_local_id=row["source_local_id"],
                authoritative=authoritative,
                card_type=str(row.get("card_type") or "legacy_card"),
                title=str(row.get("title") or row["snapshot"].get("title") or row["source_local_id"]),
                summary=str(row.get("summary") or row["snapshot"].get("summary") or ""),
                owner=str(row.get("owner") or "legacy-source-owner"),
                actor="legacy-card-migration",
                truth_state="origin-acknowledged",
                visibility=str(row.get("visibility") or "fleet"),
                revision=index + 1,
                origin_created_at=row["observed_at"],
                origin_updated_at=row["observed_at"],
                acknowledged_at=row["observed_at"],
                source_schema=str(row.get("source_schema") or "legacy.unknown"),
                source_ref=str(row.get("source_ref") or f"legacy://{row['source_node']}/{row['source_local_id']}"),
                aliases=allowed_aliases,
                derived={"migration": True, "source_fingerprint": row["source_fingerprint"]},
            )
            event = make_card_event(
                event_type="card.created" if index == 0 else "card.revised",
                card_id=card_id,
                origin_node=migration_origin,
                origin_sequence=origin_sequences[migration_origin],
                lamport=index + 1,
                actor_id="legacy-card-migration",
                actor_type="system",
                expected_revision=index,
                previous_event_digest=previous_digest,
                payload={
                    "card": envelope,
                    "migration": {
                        "source_fingerprint": row["source_fingerprint"],
                        "source_ref": row.get("source_ref"),
                        "history_claim": "observed_snapshot_only",
                    },
                },
                occurred_at=row["observed_at"],
                received_at=row["observed_at"],
                correlation_id="migration:" + hashlib.sha256(card_id.encode("utf-8")).hexdigest()[:24],
                causation_id=previous_event_id,
                visibility=str(row.get("visibility") or "fleet"),
            )
            events.append(event)
            previous_digest = event["digests"]["event"]
            previous_event_id = event["event_id"]
            source_fingerprints.append(row["source_fingerprint"])
        mappings.append({
            "source_node": first["source_node"],
            "source_local_id": first["source_local_id"],
            "card_id": card_id,
            "event_ids": [event["event_id"] for event in events if event["card_id"] == card_id],
            "source_fingerprints": source_fingerprints,
            "accepted_aliases": sorted({alias for row in observations for alias in row["aliases"] if alias not in ambiguous}),
            "quarantined_aliases": sorted({alias for row in observations for alias in row["aliases"] if alias in ambiguous}),
        })

    collisions = [
        {"alias": alias, "card_ids": sorted(cards), "source_refs": sorted(alias_refs[alias])}
        for alias, cards in sorted(ambiguous.items())
    ]
    report = {
        "input_observations": len(normalized),
        "deduplicated_observations": duplicate_observations,
        "canonical_cards": len(by_card),
        "events_emitted": len(events),
        "genesis_events": sum(1 for event in events if event["event_type"] == "card.created"),
        "revision_events": sum(1 for event in events if event["event_type"] == "card.revised"),
        "alias_collisions": len(collisions),
        "quarantined_alias_claims": len(quarantines),
        "mappings": mappings,
        "collisions": collisions,
        "quarantines": quarantines,
    }
    packet = {"schema": MIGRATION_SCHEMA, "events": events, "report": report}
    packet["migration_digest"] = "sha256:" + hashlib.sha256(canonical_json(packet).encode("utf-8")).hexdigest()
    return packet
