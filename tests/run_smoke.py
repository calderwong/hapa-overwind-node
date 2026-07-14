#!/usr/bin/env python3
from __future__ import annotations

import json
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from hapa_overwind.server import liveness, readiness  # noqa: E402
from hapa_overwind.card_contract import (  # noqa: E402
    AliasRegistry,
    CardContractError,
    canonical_global_id,
    denormalize_authoritative,
    recover_native_identity,
    validate_card_envelope,
)
from hapa_overwind.card_events import (  # noqa: E402
    EVENT_TYPES,
    CardEventStream,
    CardRelationshipGraph,
    deterministic_order_key,
    make_card_event,
    validate_card_event,
)


def validate_subscriber_truth_contract() -> dict:
    schema_path = ROOT / "schema" / "hapa-card-subscriber-read-envelope.schema.json"
    examples_dir = ROOT / "schema" / "examples"
    schema = json.loads(schema_path.read_text(encoding="utf-8"))
    required = set(schema["$defs"]["consistency"]["required"])
    allowed_states = set(schema["$defs"]["consistency"]["properties"]["state"]["enum"])
    allowed_backends = set(schema["$defs"]["consistency"]["properties"]["served_by"]["enum"])
    example_paths = sorted(examples_dir.glob("hapa-card-subscriber-read-*.json"))
    if len(example_paths) < 2:
        raise AssertionError("subscriber-truth contract requires consistent and degraded/stale examples")

    checked = []
    for path in example_paths:
        packet = json.loads(path.read_text(encoding="utf-8"))
        if packet.get("schema") != "hapa.card.subscriber-read-envelope.v1":
            raise AssertionError(f"{path.name}: unexpected schema identifier")
        consistency = packet.get("consistency", {})
        missing = sorted(required - consistency.keys())
        if missing:
            raise AssertionError(f"{path.name}: missing consistency fields {missing}")
        if consistency["state"] not in allowed_states:
            raise AssertionError(f"{path.name}: invalid consistency state")
        if consistency["served_by"] not in allowed_backends:
            raise AssertionError(f"{path.name}: invalid serving backend")
        fallback = consistency["fallback"]
        if consistency["served_by"] == "local_snapshot" and not fallback.get("used"):
            raise AssertionError(f"{path.name}: local snapshot must be an explicit fallback")
        if consistency["state"] == "offline_stale" and fallback.get("mode") != "local_snapshot":
            raise AssertionError(f"{path.name}: offline_stale must identify local_snapshot mode")
        checked.append(path.name)

    return {
        "ok": True,
        "schema": schema["$id"],
        "required_consistency_fields": sorted(required),
        "examples": checked,
    }


def validate_card_fleet_census() -> dict:
    registry_path = ROOT / "config" / "hapa-card-source-registry.json"
    script_path = ROOT / "scripts" / "census_hapa_card_fleet.py"
    checked = json.loads(registry_path.read_text(encoding="utf-8"))
    proc = subprocess.run(
        [sys.executable, str(script_path)],
        cwd=ROOT,
        text=True,
        capture_output=True,
        check=False,
        timeout=90,
    )
    if proc.returncode != 0:
        raise AssertionError(f"fleet census failed\nSTDOUT={proc.stdout}\nSTDERR={proc.stderr}")
    live = json.loads(proc.stdout)

    required_counts = {
        "avatar-builder-canonical-avatar-cards": 74,
        "dev-proto-hell-week-card-projection": 1909,
        "wiki-dev-proto-card-catalog": 1947,
        "avatar-builder-item-cards": 1690,
        "hapacatalog-generated-commerce-products": 2021,
        "hapacatalog-governance-cards": 11,
    }
    checked_by_id = {item["population_id"]: item for item in checked.get("populations", [])}
    live_by_id = {item["population_id"]: item for item in live.get("populations", [])}
    missing = sorted(set(required_counts) - set(checked_by_id))
    if missing:
        raise AssertionError(f"checked fleet census is missing populations: {missing}")

    drift = []
    for population_id, expected_count in required_counts.items():
        checked_item = checked_by_id[population_id]
        live_item = live_by_id.get(population_id)
        if checked_item.get("record_count") != expected_count:
            drift.append({"population": population_id, "expected": expected_count, "checked": checked_item.get("record_count")})
        if not live_item:
            drift.append({"population": population_id, "error": "missing_live_population"})
            continue
        for field in ["record_count", "stable_digest_sha256"]:
            if checked_item.get(field) != live_item.get(field):
                drift.append({
                    "population": population_id,
                    "field": field,
                    "checked": checked_item.get(field),
                    "live": live_item.get(field),
                })
        for field in [
            "source_owner", "writers", "readers", "history_model",
            "mutation_behavior", "current_overwind_path", "subscriber_status", "adapter_task"
        ]:
            if not checked_item.get(field):
                drift.append({"population": population_id, "field": field, "error": "missing_compatibility_metadata"})

    equations = live.get("summary", {}).get("population_equations", {})
    if not equations.get("avatar_shell_legacy", {}).get("matches"):
        drift.append({"equation": "avatar_shell_legacy", "error": "count_mismatch"})
    if not equations.get("catalog_generated", {}).get("matches"):
        drift.append({"equation": "catalog_generated", "error": "count_mismatch"})
    if drift:
        raise AssertionError(f"fleet census drift detected: {json.dumps(drift, sort_keys=True)}")

    return {
        "ok": True,
        "schema": checked.get("schema_version"),
        "population_count": len(checked_by_id),
        "verified_counts": required_counts,
        "catalog_live_minus_generated": live_by_id["hapacatalog-live-products"]["details"]["live_minus_generated"],
        "adapter_coverage": checked.get("adapter_coverage"),
    }


def validate_service_identity() -> dict:
    manifest = json.loads((ROOT / "hapa-node.json").read_text(encoding="utf-8"))
    samples = []
    payload = None
    for _ in range(25):
        started = time.perf_counter()
        payload = liveness()
        samples.append((time.perf_counter() - started) * 1000)
    samples.sort()
    p95 = samples[round((len(samples) - 1) * 0.95)]
    ready = readiness()
    ok = bool(
        payload
        and payload.get("node") == "hapa-overwind-node"
        and payload.get("service") == "overwind"
        and manifest.get("node_id") == "hapa-overwind-node"
        and manifest.get("default_port") == 8788
        and manifest.get("endpoints", {}).get("liveness") == "/health"
        and manifest.get("endpoints", {}).get("readiness") == "/ready"
        and p95 < 100
        and ready.get("contract") == "hapa.overwind.readiness.v1"
    )
    return {
        "ok": ok,
        "identity": payload,
        "manifest": {"node_id": manifest.get("node_id"), "default_port": manifest.get("default_port")},
        "liveness_p95_ms": round(p95, 3),
        "readiness": {"ok": ready.get("ok"), "status": ready.get("status"), "duration_ms": ready.get("duration_ms")},
    }


def validate_universal_card_contract() -> dict:
    schema = json.loads((ROOT / "schema" / "hapa-card-envelope.schema.json").read_text(encoding="utf-8"))
    alias_schema = json.loads((ROOT / "schema" / "hapa-card-alias-registry.schema.json").read_text(encoding="utf-8"))
    registry_payload = json.loads((ROOT / "config" / "hapa-card-alias-registry.json").read_text(encoding="utf-8"))
    fixtures = sorted((ROOT / "schema" / "examples").glob("hapa-card-envelope-*.json"))
    required_origins = {
        "hapa-lance-node", "hapa-dev-proto", "hapa-dev-proto-atlas", "hapa-avatar-builder",
        "hapa-catalog-node", "hapa-anvil-node", "hapa-second-brain", "hapa-worldbuilding-wiki",
    }
    if schema.get("properties", {}).get("schema", {}).get("const") != "hapa.card.envelope.v1":
        raise AssertionError("unexpected Card envelope schema identifier")
    if alias_schema.get("properties", {}).get("schema", {}).get("const") != "hapa.card.alias-registry.v1":
        raise AssertionError("unexpected alias registry schema identifier")
    if len(fixtures) != len(required_origins):
        raise AssertionError(f"expected {len(required_origins)} fleet fixtures, found {len(fixtures)}")

    runtime_registry = AliasRegistry()
    origins = set()
    card_ids = set()
    for path in fixtures:
        envelope = json.loads(path.read_text(encoding="utf-8"))
        validate_card_envelope(envelope)
        origin = envelope["identity"]["origin_node"]
        local_id = envelope["identity"]["origin_local_id"]
        origins.add(origin)
        card_ids.add(envelope["card_id"])
        if local_id != "card-001":
            raise AssertionError(f"{path.name}: collision fixture must reuse card-001")
        if recover_native_identity(envelope["card_id"]) != (origin, local_id):
            raise AssertionError(f"{path.name}: global ID did not recover native identity")
        if denormalize_authoritative(envelope) != envelope["content"]["authoritative"]:
            raise AssertionError(f"{path.name}: authoritative round trip changed fields")
        if envelope["projections"] == envelope["content"]["authoritative"]:
            raise AssertionError(f"{path.name}: projection is not separated from authoritative fields")
        runtime_registry.register(envelope)

    if origins != required_origins:
        raise AssertionError(f"fixture origin coverage mismatch: {sorted(required_origins - origins)}")
    if len(card_ids) != len(required_origins):
        raise AssertionError("same-looking native IDs collided across origins")
    if canonical_global_id("node-a", "same") == canonical_global_id("node-b", "same"):
        raise AssertionError("origin-scoped identity collision")

    tampered = json.loads(fixtures[0].read_text(encoding="utf-8"))
    tampered["content"]["authoritative"]["tampered"] = True
    try:
        validate_card_envelope(tampered)
    except CardContractError:
        pass
    else:
        raise AssertionError("envelope accepted authoritative content with a stale digest")

    collision_fixture = json.loads(fixtures[0].read_text(encoding="utf-8"))
    collision_fixture["identity"]["aliases"].append("legacy:forced-collision")
    runtime_registry.register(collision_fixture)
    other = json.loads(fixtures[1].read_text(encoding="utf-8"))
    other["identity"]["aliases"].append("legacy:forced-collision")
    try:
        runtime_registry.register(other)
    except CardContractError:
        pass
    else:
        raise AssertionError("alias registry accepted one alias for two global Cards")

    checked_aliases = registry_payload.get("aliases", {})
    if checked_aliases != AliasRegistryFromFixtures(fixtures).as_dict():
        raise AssertionError("checked alias registry drifted from contract fixtures")
    return {
        "ok": True,
        "schema": schema["$id"],
        "alias_schema": alias_schema["$id"],
        "fixture_origins": sorted(origins),
        "collision_safe_global_ids": len(card_ids),
        "aliases": len(checked_aliases),
        "round_trip": True,
    }


def validate_surface_parity_manifest() -> dict:
    manifest = json.loads((ROOT / "hapa-node.json").read_text(encoding="utf-8"))
    parity_doc = (ROOT / "docs" / "HAPA_SURFACE_PARITY.md").read_text(encoding="utf-8")
    current = manifest.get("parity", {})
    if manifest.get("parity_scope") != "universal_hapa_card_plane_v1":
        raise AssertionError("parity flags must be scoped to released Universal Hapa Card Plane v1")
    if not all(current.get(key) is True for key in ["api", "cli", "dashboard", "tests", "kanban"]):
        raise AssertionError("implemented current-service surfaces are not all declared")
    card_plane = manifest.get("universal_card_plane", {})
    if card_plane.get("status") != "released":
        raise AssertionError("universal Card Plane release status is missing")
    if card_plane.get("release_gate") != "ow-card-036-four-promise-release-gate":
        raise AssertionError("universal Card Plane release gate is missing")
    if card_plane.get("release_evidence") != "docs/UNIVERSAL_HAPA_CARD_PLANE_V1_RELEASE.md":
        raise AssertionError("universal Card Plane release evidence is missing")
    referenced = {
        task_id
        for task_ids in card_plane.get("surfaces", {}).values()
        for task_id in task_ids
    }
    required = {
        "ow-card-003-event-lineage-conflict-contract",
        "ow-card-004-postgres-immutable-ledger",
        "ow-card-006-ingress-ack-idempotency-api",
        "ow-card-007-origin-outbox-adapter-sdk",
        "ow-card-013-hapacatalog-append-only-adapter",
        "ow-card-018-redis-card-hot-stream-plane",
        "ow-card-019-elasticsearch-card-index",
        "ow-card-021-read-search-sort-facets-api",
        "ow-card-023-comments-history-asof-api",
        "ow-card-024-parent-child-lineage-api",
        "ow-card-026-cli-ui-sdk-mcp-parity",
        "ow-card-035-docs-registry-flow-parity",
        "ow-card-036-four-promise-release-gate",
    }
    missing = required - referenced
    if missing:
        raise AssertionError(f"surface parity manifest is missing roadmap owners: {sorted(missing)}")
    if any(task_id not in parity_doc for task_id in required):
        raise AssertionError("surface parity document does not expose every required follow-up owner")
    return {
        "ok": True,
        "current_service_surfaces": sorted(current),
        "universal_card_plane_status": card_plane["status"],
        "mapped_followup_tasks": len(referenced),
        "release_gate": card_plane["release_gate"],
    }


def validate_card_event_lineage_contract() -> dict:
    examples = ROOT / "schema" / "examples"
    schema = json.loads((ROOT / "schema" / "hapa-card-event.schema.json").read_text(encoding="utf-8"))
    fixture_paths = sorted(examples.glob("hapa-card-event-*.json"))
    fixtures = [json.loads(path.read_text(encoding="utf-8")) for path in fixture_paths]
    if {event["event_type"] for event in fixtures} != EVENT_TYPES:
        raise AssertionError("event fixtures do not cover the complete mutation vocabulary")
    for event in fixtures:
        validate_card_event(event)
    ordered = sorted(reversed(fixtures), key=deterministic_order_key)
    if [event["causality"]["lamport"] for event in ordered] != sorted(event["causality"]["lamport"] for event in fixtures):
        raise AssertionError("deterministic total ordering failed")

    by_type = {event["event_type"]: event for event in fixtures}
    card_id = by_type["card.created"]["card_id"]
    stream = CardEventStream(card_id)
    chain_types = ["card.created", "card.revised", "card.comment.appended", "card.relationship.appended", "card.tombstoned", "card.restored", "card.superseded"]
    outcomes = [stream.append(by_type[event_type]).outcome for event_type in chain_types]
    if outcomes != ["accepted"] * len(chain_types) or stream.state != "superseded" or stream.revision != 7:
        raise AssertionError(f"legal event chain failed: {outcomes}, state={stream.state}, revision={stream.revision}")
    if stream.append(by_type["card.created"]).outcome != "idempotent_duplicate":
        raise AssertionError("duplicate event did not behave idempotently")

    created = by_type["card.created"]
    revised = by_type["card.revised"]
    conflict_stream = CardEventStream(card_id)
    if conflict_stream.append(created).outcome != "accepted":
        raise AssertionError("conflict stream create failed")
    gap = make_card_event(
        event_type="card.revised", card_id=card_id, origin_node="gap-origin", origin_sequence=1, lamport=20,
        actor_id="fixture-agent", actor_type="agent", expected_revision=3,
        previous_event_digest=created["digests"]["event"], payload={"card": {"title": "gap"}},
        occurred_at="2026-07-11T00:00:00Z", received_at="2026-07-11T00:00:00Z",
        correlation_id="corr-gap", causation_id=created["event_id"]
    )
    if conflict_stream.append(gap).outcome != "pending_revision_gap":
        raise AssertionError("revision gap was not held pending")
    if conflict_stream.append(revised).outcome != "accepted":
        raise AssertionError("valid revision failed after pending gap")
    stale = make_card_event(
        event_type="card.revised", card_id=card_id, origin_node="stale-origin", origin_sequence=1, lamport=21,
        actor_id="fixture-agent", actor_type="agent", expected_revision=1,
        previous_event_digest=created["digests"]["event"], payload={"card": {"title": "stale"}},
        occurred_at="2026-07-11T00:00:00Z", received_at="2026-07-11T00:00:00Z",
        correlation_id="corr-stale", causation_id=created["event_id"]
    )
    if conflict_stream.append(stale).outcome != "stale_revision":
        raise AssertionError("stale revision was not quarantined")
    fork = make_card_event(
        event_type="card.revised", card_id=card_id, origin_node="fork-origin", origin_sequence=1, lamport=22,
        actor_id="fixture-agent", actor_type="agent", expected_revision=2,
        previous_event_digest="sha256:" + "0" * 64, payload={"card": {"title": "fork"}},
        occurred_at="2026-07-11T00:00:00Z", received_at="2026-07-11T00:00:00Z",
        correlation_id="corr-fork", causation_id=created["event_id"]
    )
    if conflict_stream.append(fork).outcome != "forked_head":
        raise AssertionError("forked head was not quarantined")
    non_monotonic = make_card_event(
        event_type="card.revised", card_id=card_id, origin_node="clock-origin", origin_sequence=1, lamport=2,
        actor_id="fixture-agent", actor_type="agent", expected_revision=2,
        previous_event_digest=revised["digests"]["event"], payload={"card": {"title": "clock regression"}},
        occurred_at="2026-07-11T00:00:00Z", received_at="2026-07-11T00:00:00Z",
        correlation_id="corr-clock", causation_id=revised["event_id"]
    )
    if conflict_stream.append(non_monotonic).outcome != "non_monotonic_lamport":
        raise AssertionError("non-monotonic Lamport clock was not quarantined")
    sequence_fork = make_card_event(
        event_type="card.revised", card_id=card_id, origin_node=revised["origin"]["node"], origin_sequence=revised["origin"]["sequence"], lamport=23,
        actor_id="fixture-agent", actor_type="agent", expected_revision=2,
        previous_event_digest=revised["digests"]["event"], payload={"card": {"title": "sequence fork"}},
        occurred_at="2026-07-11T00:00:00Z", received_at="2026-07-11T00:00:00Z",
        correlation_id="corr-sequence-fork", causation_id=revised["event_id"]
    )
    if conflict_stream.append(sequence_fork).outcome != "origin_sequence_fork":
        raise AssertionError("origin sequence fork was not quarantined")

    quarantine_stream = CardEventStream(card_id)
    if quarantine_stream.append(created).outcome != "accepted":
        raise AssertionError("quarantine stream create failed")
    if quarantine_stream.append(by_type["card.quarantined"]).outcome != "accepted" or quarantine_stream.state != "quarantined":
        raise AssertionError("explicit quarantine event did not enter quarantined state")
    if quarantine_stream.append(by_type["card.merged"]).outcome != "accepted" or quarantine_stream.state != "active":
        raise AssertionError("explicit merge did not resolve quarantined state")

    comment_stream = CardEventStream(card_id)
    comment_stream.append(created)
    dangling_reply = make_card_event(
        event_type="card.comment.appended", card_id=card_id, origin_node="comment-origin", origin_sequence=1, lamport=24,
        actor_id="fixture-agent", actor_type="agent", expected_revision=1,
        previous_event_digest=created["digests"]["event"],
        payload={"comment_id": "comment-dangling", "body": "Waiting for parent", "reply_to_comment_id": "comment-missing"},
        occurred_at="2026-07-11T00:00:00Z", received_at="2026-07-11T00:00:00Z",
        correlation_id="corr-comment", causation_id=created["event_id"]
    )
    if comment_stream.append(dangling_reply).outcome != "pending_comment_reference":
        raise AssertionError("dangling comment reply was not held pending")
    illegal_restore = make_card_event(
        event_type="card.restored", card_id=card_id, origin_node="restore-origin", origin_sequence=1, lamport=25,
        actor_id="fixture-agent", actor_type="agent", expected_revision=1,
        previous_event_digest=created["digests"]["event"], payload={"reason": "not tombstoned"},
        occurred_at="2026-07-11T00:00:00Z", received_at="2026-07-11T00:00:00Z",
        correlation_id="corr-restore", causation_id=created["event_id"]
    )
    if comment_stream.append(illegal_restore).outcome != "restore_without_tombstone":
        raise AssertionError("restore without tombstone was not quarantined")

    tombstone_stream = CardEventStream(card_id)
    for event_type in ["card.created", "card.revised", "card.comment.appended", "card.relationship.appended", "card.tombstoned"]:
        if tombstone_stream.append(by_type[event_type]).outcome != "accepted":
            raise AssertionError("tombstone setup failed")
    mutate_after_tombstone = make_card_event(
        event_type="card.revised", card_id=card_id, origin_node="late-origin", origin_sequence=1, lamport=30,
        actor_id="fixture-agent", actor_type="agent", expected_revision=tombstone_stream.revision,
        previous_event_digest=tombstone_stream.head_digest, payload={"card": {"title": "illegal after tombstone"}},
        occurred_at="2026-07-11T00:00:00Z", received_at="2026-07-11T00:00:00Z",
        correlation_id="corr-late", causation_id=by_type["card.tombstoned"]["event_id"]
    )
    if tombstone_stream.append(mutate_after_tombstone).outcome != "mutation_after_tombstone":
        raise AssertionError("mutation after tombstone was not quarantined")

    parent = card_id
    child = by_type["card.relationship.appended"]["payload"]["target_card_id"]
    grandchild = canonical_global_id("fixture-origin", "card-003")
    missing = canonical_global_id("fixture-origin", "missing")
    graph = CardRelationshipGraph({parent, child, grandchild})

    def relation_event(rel_id, source, target, sequence, operation="add"):
        return make_card_event(
            event_type="card.relationship.appended", card_id=source, origin_node="graph-origin", origin_sequence=sequence, lamport=40 + sequence,
            actor_id="fixture-agent", actor_type="agent", expected_revision=1,
            previous_event_digest="sha256:" + "1" * 64,
            payload={"relationship_id": rel_id, "relationship_type": "parent_of", "operation": operation, "source_card_id": source, "target_card_id": target},
            occurred_at="2026-07-11T00:00:00Z", received_at="2026-07-11T00:00:00Z",
            correlation_id="corr-graph", causation_id=created["event_id"]
        )

    if graph.apply(relation_event("rel-parent-child", parent, child, 1))["outcome"] != "accepted":
        raise AssertionError("parent-child relation failed")
    if graph.apply(relation_event("rel-child-grandchild", child, grandchild, 2))["outcome"] != "accepted":
        raise AssertionError("nested relation failed")
    if graph.ancestors(grandchild) != sorted([parent, child]) or graph.descendants(parent) != sorted([child, grandchild]):
        raise AssertionError("historical ancestry traversal failed")
    if graph.apply(relation_event("rel-cycle", grandchild, parent, 3))["outcome"] != "quarantined_cycle":
        raise AssertionError("parent-child cycle was not quarantined")
    if graph.apply(relation_event("rel-dangling", parent, missing, 4))["outcome"] != "pending_reference":
        raise AssertionError("dangling relationship was not held pending")
    if graph.apply(relation_event("rel-parent-child", parent, child, 5, operation="tombstone"))["outcome"] != "accepted":
        raise AssertionError("relationship tombstone failed")
    if child in graph.descendants(parent) or len(graph.history) != 4:
        raise AssertionError("relationship tombstone erased history or left active adjacency")

    truth_table = json.loads((examples / "hapa-card-conflict-truth-table.json").read_text(encoding="utf-8"))
    expected_outcomes = {row["outcome"] for row in truth_table["scenarios"]}
    required_outcomes = {"idempotent_duplicate", "origin_sequence_fork", "pending_revision_gap", "stale_revision", "forked_head", "non_monotonic_lamport", "invalid_event", "mutation_after_tombstone", "pending_reference", "quarantined_cycle"}
    if not required_outcomes.issubset(expected_outcomes):
        raise AssertionError("conflict truth table is incomplete")
    return {
        "ok": True,
        "schema": schema["$id"],
        "event_types": sorted(EVENT_TYPES),
        "fixture_count": len(fixtures),
        "conflict_scenarios": len(truth_table["scenarios"]),
        "stream_revision": stream.revision,
        "stream_state": stream.state,
        "graph_history_events": len(graph.history),
        "cycle_policy": "quarantine",
        "dangling_policy": "pending_reference",
    }


def validate_postgres_card_ledger() -> dict:
    proc = subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "test_card_ledger.py")],
        cwd=ROOT,
        text=True,
        capture_output=True,
        check=False,
        timeout=60,
    )
    if proc.returncode != 0:
        raise AssertionError(f"Postgres Card ledger test failed\nSTDOUT={proc.stdout}\nSTDERR={proc.stderr}")
    result = json.loads(proc.stdout)
    required_true = ["update_rejected", "delete_rejected", "atomic_rollback", "replay_identical"]
    if not all(result.get(key) is True for key in required_true):
        raise AssertionError(f"Postgres Card ledger invariant failed: {result}")
    if result.get("events") != result.get("receipts") or result.get("events") != result.get("outbox"):
        raise AssertionError("event, receipt, and outbox counts are not atomic")
    return result


def validate_postgres_card_ledger_integrity() -> dict:
    proc = subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "test_card_ledger_integrity.py")],
        cwd=ROOT,
        text=True,
        capture_output=True,
        check=False,
        timeout=60,
    )
    if proc.returncode != 0:
        raise AssertionError(f"Postgres Card integrity test failed\nSTDOUT={proc.stdout}\nSTDERR={proc.stderr}")
    result = json.loads(proc.stdout)
    required_true = [
        "sequence_gap_rejected", "digest_chain_break_rejected", "malformed_digest_rejected",
        "stale_revision_rejected", "alias_collision_rejected_atomically",
        "parent_cycle_rejected_atomically", "migration_idempotent", "source_fingerprints_present",
    ]
    if not all(result.get(key) is True for key in required_true):
        raise AssertionError(f"Card ledger integrity invariant failed: {result}")
    report = json.loads((Path("/Users/calderwong/Documents/Codex/2026-07-10/ple/outputs/legacy-card-alias-migration-report.json")).read_text(encoding="utf-8"))
    if report.get("migration_digest") != result.get("migration_digest"):
        raise AssertionError("checked migration report drifted from executable migration")
    if result.get("ambiguous_aliases_installed") != 0 or result.get("migration_alias_collisions") < 1:
        raise AssertionError("legacy alias collisions were not quarantined")
    return result


def validate_card_ingress_api() -> dict:
    openapi = json.loads((ROOT / "schema" / "hapa-card-ingress.openapi.json").read_text(encoding="utf-8"))
    required_paths = {"/v1/cards/events", "/v1/cards/events/batch"}
    if not required_paths.issubset(openapi.get("paths", {})):
        raise AssertionError("Card ingress OpenAPI contract is missing required paths")
    proc = subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "test_card_ingress_api.py")],
        cwd=ROOT, text=True, capture_output=True, check=False, timeout=60,
    )
    if proc.returncode != 0:
        raise AssertionError(f"Card ingress API test failed\nSTDOUT={proc.stdout}\nSTDERR={proc.stderr}")
    result = json.loads(proc.stdout)
    expected = {
        "http_unauthorized_status": 401,
        "single_append_status": 201,
        "duplicate_outcome": "idempotent_duplicate",
        "reordered_batch_accepted": 2,
        "gap_outcome": "origin_sequence_gap",
        "partial_batch_status": 207,
        "poison_outcome": "invalid_event",
        "independent_outcome": "accepted",
        "origin_mismatch_outcome": "origin_identity_mismatch",
        "cli_parity": True,
    }
    mismatches = {key: {"expected": value, "actual": result.get(key)} for key, value in expected.items() if result.get(key) != value}
    if mismatches:
        raise AssertionError(f"Card ingress contract mismatch: {mismatches}")
    counts = result.get("durable_counts", {})
    if counts.get("events") != counts.get("receipts") or counts.get("events") != counts.get("outbox"):
        raise AssertionError("Card ingress acknowledged non-atomic durable counts")
    return result


def validate_card_outbox_relay() -> dict:
    proc = subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "test_card_outbox_relay.py")],
        cwd=ROOT, text=True, capture_output=True, check=False, timeout=120,
    )
    if proc.returncode != 0:
        raise AssertionError(f"Card outbox relay test failed\nSTDOUT={proc.stdout}\nSTDERR={proc.stderr}")
    result = json.loads(proc.stdout)
    expected = {
        "duplicate_emitted_change": False,
        "kill_after_effect_before_ack_reclaimed": True,
        "redelivery_new_logical_effect": False,
        "logical_effect_rows": 1,
        "retry_outcome": "retry",
        "dead_letter_outcome": "dead_letter",
        "dead_letters": 1,
        "redis_events": 2,
        "redis_tombstone": True,
        "elasticsearch_revision": 2,
        "elasticsearch_tombstone": True,
        "feed_events": 2,
        "outbox_rows_after_10k_test": 10007,
        "outbox_not_truncated": True,
    }
    mismatches = {
        key: {"expected": value, "actual": result.get(key)}
        for key, value in expected.items()
        if result.get(key) != value
    }
    if mismatches:
        raise AssertionError(f"Card outbox relay invariant mismatch: {mismatches}")
    if set(result.get("committed_outbox_consumers", [])) != {"redis", "elasticsearch", "feed"}:
        raise AssertionError("Card serving consumers are not all committed-outbox driven")
    return result


def validate_card_redis_hot_plane() -> dict:
    proc = subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "test_card_redis_hot_plane.py")],
        cwd=ROOT, text=True, capture_output=True, check=False, timeout=120,
    )
    if proc.returncode != 0:
        raise AssertionError(f"Redis Card hot-plane test failed\nSTDOUT={proc.stdout}\nSTDERR={proc.stderr}")
    result = json.loads(proc.stdout)
    required_true = [
        "tombstone_preserved", "older_event_rejected", "query_cache_invalidated", "consumer_ack_resume",
        "pending_entry_reclaimed", "identical_head_after_eviction", "head_ttl_enforced", "key_budget_enforced",
    ]
    if not all(result.get(key) is True for key in required_true):
        raise AssertionError(f"Redis Card hot-plane invariant failed: {result}")
    if result.get("lost_stream_replayed_from") != "committed_postgres_outbox" or result.get("stale_key_count") != 0 or result.get("ahead_heads"):
        raise AssertionError(f"Redis Card replay/drift invariant failed: {result}")
    return result


def validate_card_elasticsearch_index() -> dict:
    proc = subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "test_card_elasticsearch_index.py")],
        cwd=ROOT, text=True, capture_output=True, check=False, timeout=120,
    )
    if proc.returncode != 0:
        raise AssertionError(f"Elasticsearch Card index test failed\nSTDOUT={proc.stdout}\nSTDERR={proc.stderr}")
    result = json.loads(proc.stdout)
    required_true = ["full_incremental_identical", "tombstone_preserved", "stable_search_after", "exact_status_filter",
                     "ancestry_filter", "comment_count_indexed", "stale_documents_removed_by_versioned_rebuild"]
    if not all(result.get(key) is True for key in required_true):
        raise AssertionError(f"Elasticsearch Card index invariant failed: {result}")
    if result.get("incremental_documents") != result.get("rebuilt_documents") or result.get("stale_documents_detected") != 1:
        raise AssertionError(f"Elasticsearch rebuild/drift invariant failed: {result}")
    return result


def validate_origin_adapter_sdk() -> dict:
    proc = subprocess.run([sys.executable, str(ROOT / "scripts" / "test_origin_adapter_sdk.py")], cwd=ROOT,
                          text=True, capture_output=True, check=False, timeout=60)
    if proc.returncode != 0:
        raise AssertionError(f"Origin adapter SDK test failed\nSTDOUT={proc.stdout}\nSTDERR={proc.stderr}")
    result = json.loads(proc.stdout)
    required_true = ["all_mutations_committed_pending", "offline_preserved_pending", "restart_recovered_spool",
                     "missing_range_rejected", "atomic_gap_rollback"]
    if not all(result.get(key) is True for key in required_true):
        raise AssertionError(f"Origin adapter conformance failed: {result}")
    if result.get("source_head") != result.get("acknowledged_head") or result.get("pending_ranges") or result.get("dead_letter_state") != "dead_letter":
        raise AssertionError(f"Origin adapter checkpoint/dead-letter invariant failed: {result}")
    return result


def validate_dev_proto_atlas_adapter() -> dict:
    proc = subprocess.run([sys.executable, str(ROOT / "scripts" / "test_dev_proto_atlas_adapter.py")], cwd=ROOT,
                          text=True, capture_output=True, check=False, timeout=120)
    if proc.returncode != 0:
        raise AssertionError(f"Dev Proto/Atlas adapter test failed\nSTDOUT={proc.stdout}\nSTDERR={proc.stderr}")
    result = json.loads(proc.stdout)
    required_true = ["core_key_absent_supported", "production_lineage_preserved", "replay_identical"]
    if not all(result.get(key) is True for key in required_true):
        raise AssertionError(f"Dev Proto/Atlas round-trip invariant failed: {result}")
    if result.get("events") != 7 or result.get("events") != result.get("receipts") or result.get("events") != result.get("outbox"):
        raise AssertionError(f"Dev Proto/Atlas durable counts diverged: {result}")
    return result


def validate_dev_proto_overlay_parity() -> dict:
    proc = subprocess.run([sys.executable, str(ROOT / "scripts" / "test_dev_proto_overlay_parity.py")], cwd=ROOT,
                          text=True, capture_output=True, check=False, timeout=60)
    if proc.returncode != 0:
        raise AssertionError(f"Dev Proto overlay parity test failed\nSTDOUT={proc.stdout}\nSTDERR={proc.stderr}")
    result = json.loads(proc.stdout)
    required = ["overlay_only_no_card_create", "create_overlay_preserves_base", "repeated_overlay_idempotent", "out_of_order_replay_identical"]
    if not all(result.get(key) is True for key in required):
        raise AssertionError(f"Dev Proto overlay parity invariant failed: {result}")
    return result


def validate_lance_card_plane_adapter() -> dict:
    proc = subprocess.run([sys.executable, str(ROOT / "scripts" / "test_lance_card_plane_adapter.py")], cwd=ROOT,
                          text=True, capture_output=True, check=False, timeout=120)
    if proc.returncode != 0:
        raise AssertionError(f"Lance Card-plane adapter test failed\nSTDOUT={proc.stdout}\nSTDERR={proc.stderr}")
    result = json.loads(proc.stdout)
    required = ["subscriber_idempotent", "append_only_current_history", "relationships_linked", "embedding_metadata_linked",
                "tombstones_append", "reserved_overwrite_delete_rejected", "rebuild_parity_digest", "source_watermark_reproduced"]
    if result.get("canonical_producer_events") != 2 or result.get("origin_cursors") != [1, 2] or not all(result.get(k) is True for k in required):
        raise AssertionError(f"Lance Card-plane invariant failed: {result}")
    return result


def validate_avatar_builder_card_adapter() -> dict:
    proc = subprocess.run([sys.executable, str(ROOT / "scripts" / "test_avatar_builder_card_adapter.py")], cwd=ROOT,
                          text=True, capture_output=True, check=False, timeout=120)
    if proc.returncode != 0:
        raise AssertionError(f"Avatar Builder Card adapter test failed\nSTDOUT={proc.stdout}\nSTDERR={proc.stderr}")
    result = json.loads(proc.stdout)
    if result.get("events") != 6 or result.get("events") != result.get("receipts") or result.get("events") != result.get("outbox"):
        raise AssertionError(f"Avatar Builder durable counts diverged: {result}")
    if not result.get("replay_identical") or result.get("history_truncation_or_duplicate_fanout_offenders"):
        raise AssertionError(f"Avatar Builder history invariant failed: {result}")
    if not result.get("one_acknowledged_stream") or not result.get("staged_repairs_not_publishable"):
        raise AssertionError(f"Avatar Builder convergence/repair invariant failed: {result}")
    return result


def validate_avatar_builder_split_brain_security() -> dict:
    proc = subprocess.run([sys.executable, str(ROOT / "scripts" / "test_avatar_builder_split_brain_security.py")], cwd=ROOT,
                          text=True, capture_output=True, check=False, timeout=120)
    if proc.returncode != 0:
        raise AssertionError(f"Avatar Builder split-brain/security test failed\nSTDOUT={proc.stdout}\nSTDERR={proc.stderr}")
    result = json.loads(proc.stdout)
    required = ["loopback_default", "cors_allowlist", "privileged_auth_fail_closed", "request_limit_enforced", "stale_shell_signature_rejected"]
    if result.get("service_id") != "hapa-avatar-builder" or result.get("combined_view_is_canonical") is not False or not all(result.get(k) is True for k in required):
        raise AssertionError(f"Avatar Builder service identity/security invariant failed: {result}")
    return result


def validate_hapa_catalog_card_adapter() -> dict:
    proc = subprocess.run([sys.executable, str(ROOT / "scripts" / "test_hapa_catalog_card_adapter.py")], cwd=ROOT,
                          text=True, capture_output=True, check=False, timeout=120)
    if proc.returncode != 0:
        raise AssertionError(f".hapaCatalog Card adapter test failed\nSTDOUT={proc.stdout}\nSTDERR={proc.stderr}")
    result = json.loads(proc.stdout)
    if result.get("products") != 2021 or result.get("governance_cards") != 11 or result.get("events") != 2032:
        raise AssertionError(f".hapaCatalog full-corpus count mismatch: {result}")
    required = ["repeat_replicated", "qualified_identity_collision_free", "ledger_digest_matches_origin"]
    if result.get("pending") != 0 or result.get("quarantined") != 0 or not all(result.get(k) is True for k in required):
        raise AssertionError(f".hapaCatalog acknowledgement/reconciliation invariant failed: {result}")
    return result


def validate_fleet_origin_adapters() -> dict:
    proc = subprocess.run([sys.executable, str(ROOT / "scripts" / "test_fleet_origin_live.py")], cwd=ROOT,
                          text=True, capture_output=True, check=False, timeout=120)
    if proc.returncode != 0:
        raise AssertionError(f"Fleet origin adapter test failed\nSTDOUT={proc.stdout}\nSTDERR={proc.stderr}")
    result = json.loads(proc.stdout)
    if result.get("released_events") != 7504 or not result.get("replay_idempotent") or not result.get("privacy_preserved") or not result.get("narrow_profiles_documented"):
        raise AssertionError(f"Fleet origin adapter invariant failed: {result}")
    return result


def validate_fleet_backfill_reconciliation() -> dict:
    proc = subprocess.run([sys.executable, str(ROOT / "scripts" / "test_fleet_reconciliation.py")], cwd=ROOT,
                          text=True, capture_output=True, check=False, timeout=180)
    if proc.returncode != 0:
        raise AssertionError(f"Fleet Card reconciliation failed\nSTDOUT={proc.stdout}\nSTDERR={proc.stderr}")
    result = json.loads(proc.stdout)
    if result.get("total_source_heads") != 12995 or not result.get("redis", {}).get("matches_postgres") or not result.get("elasticsearch", {}).get("matches_postgres"):
        raise AssertionError(f"Fleet Card projection parity failed: {result}")
    return result


def validate_card_subscriptions() -> dict:
    proc = subprocess.run([sys.executable, str(ROOT / "scripts" / "test_card_subscriptions.py")], cwd=ROOT,
                          text=True, capture_output=True, check=False, timeout=180)
    if proc.returncode != 0:
        raise AssertionError(f"Card subscription protocol failed\nSTDOUT={proc.stdout}\nSTDERR={proc.stderr}")
    result = json.loads(proc.stdout)
    if result.get("disconnect_resume_cursors") != [1, 2, 3] or result.get("duplicate_logical_effects") or result.get("expired_cursor_code") != "cursor_expired":
        raise AssertionError(f"Card subscription resume/expiry invariant failed: {result}")
    return result


def AliasRegistryFromFixtures(fixtures):
    registry = AliasRegistry()
    for path in fixtures:
        registry.register(json.loads(path.read_text(encoding="utf-8")))
    return registry


def run(*args: str) -> dict:
    proc = subprocess.run([sys.executable, "-m", "hapa_overwind", *args], cwd=ROOT, text=True, capture_output=True, check=False)
    if proc.returncode != 0:
        raise AssertionError(f"command failed: {' '.join(args)}\nSTDOUT={proc.stdout}\nSTDERR={proc.stderr}")
    return json.loads(proc.stdout)


def validate_card_observability() -> dict:
    proc = subprocess.run([sys.executable, str(ROOT / "scripts" / "test_card_observability.py")], cwd=ROOT,
                          text=True, capture_output=True, check=False, timeout=60)
    if proc.returncode != 0:
        raise AssertionError(f"Card observability test failed\nSTDOUT={proc.stdout}\nSTDERR={proc.stderr}")
    result = json.loads(proc.stdout)
    required = ["stalled_consumer_detected", "stale_elasticsearch_detected", "stale_redis_detected",
                "dead_letter_detected", "actionable_repairs", "latency_operations", "latency_percentiles",
                "privacy_safe", "heals_cleanly"]
    if not all(result.get("checks", {}).get(key) is True for key in required):
        raise AssertionError(f"Card observability invariant failed: {result}")
    return result


def validate_card_chaos_load() -> dict:
    proc = subprocess.run([sys.executable, str(ROOT / "scripts" / "test_card_chaos_load.py")], cwd=ROOT,
                          text=True, capture_output=True, check=False, timeout=180)
    if proc.returncode != 0:
        raise AssertionError(f"Card chaos/load test failed\nSTDOUT={proc.stdout}\nSTDERR={proc.stderr}")
    result = json.loads(proc.stdout)
    if not all(result.get("checks", {}).values()) or result.get("performance", {}).get("corpus_cards") != 100000:
        raise AssertionError(f"Card chaos/load invariant failed: {result}")
    return result


def validate_card_disaster_recovery() -> dict:
    proc = subprocess.run([sys.executable, str(ROOT / "scripts" / "test_card_disaster_recovery.py")], cwd=ROOT,
                          text=True, capture_output=True, check=False, timeout=300)
    if proc.returncode != 0:
        raise AssertionError(f"Card disaster-recovery test failed\nSTDOUT={proc.stdout}\nSTDERR={proc.stderr}")
    result = json.loads(proc.stdout)
    if not all(result.get("checks", {}).values()) or result.get("restore", {}).get("rto_seconds", 1800) >= 1800:
        raise AssertionError(f"Card disaster-recovery invariant failed: {result}")
    return result


def validate_card_docs_registry_parity() -> dict:
    proc = subprocess.run([sys.executable, str(ROOT / "scripts" / "test_card_docs_registry_parity.py")], cwd=ROOT,
                          text=True, capture_output=True, check=False, timeout=30)
    if proc.returncode != 0:
        raise AssertionError(f"Card docs/registry parity test failed\nSTDOUT={proc.stdout}\nSTDERR={proc.stderr}")
    result = json.loads(proc.stdout)
    if not result.get("ok") or result.get("failures"):
        raise AssertionError(f"Card docs/registry parity invariant failed: {result}")
    return result


def validate_card_golden_release() -> dict:
    proc = subprocess.run([sys.executable, str(ROOT / "scripts" / "test_card_golden_release.py")], cwd=ROOT,
                          text=True, capture_output=True, check=False, timeout=120)
    if proc.returncode != 0:
        raise AssertionError(f"Card golden release test failed\nSTDOUT={proc.stdout}\nSTDERR={proc.stderr}")
    result = json.loads(proc.stdout)
    if not result.get("ok") or not all(result.get("checks", {}).values()) or not all(result.get("promises", {}).values()):
        raise AssertionError(f"Card golden release invariant failed: {result}")
    return result


def main() -> int:
    checks = []

    def check(name: str, fn):
        try:
            data = fn()
            ok = bool(data.get("ok", True))
            checks.append((name, ok, data))
            print(f"[{'ok' if ok else 'FAIL'}] {name}")
        except Exception as exc:  # noqa: BLE001
            checks.append((name, False, {"error": str(exc)}))
            print(f"[FAIL] {name} — {exc}")

    check("health", lambda: run("health"))
    check("capabilities", lambda: run("capabilities"))
    check("subscriber truth contract", validate_subscriber_truth_contract)
    check("card fleet census", validate_card_fleet_census)
    check("universal Card identity and envelope", validate_universal_card_contract)
    check("Hapa surface parity manifest", validate_surface_parity_manifest)
    check("Card event, lineage, and conflict contract", validate_card_event_lineage_contract)
    check("immutable Postgres Card ledger and replay", validate_postgres_card_ledger)
    check("Postgres Card ledger integrity and legacy migration", validate_postgres_card_ledger_integrity)
    check("authenticated durable Card ingress API and CLI", validate_card_ingress_api)
    check("transactional Card outbox relay and crash redelivery", validate_card_outbox_relay)
    check("Redis Card hot plane, Streams resume, eviction replay, and budgets", validate_card_redis_hot_plane)
    check("versioned Elasticsearch Card index, queries, facets, and rebuild parity", validate_card_elasticsearch_index)
    check("offline origin outbox adapter SDK and conformance", validate_origin_adapter_sdk)
    check("Dev Proto and Atlas canonical producer round trip", validate_dev_proto_atlas_adapter)
    check("Dev Proto overlay live and clean-replay parity", validate_dev_proto_overlay_parity)
    check("Lance versioned Card producer, subscriber, and rebuild parity", validate_lance_card_plane_adapter)
    check("Avatar Builder acknowledged Card origin and legacy history migration", validate_avatar_builder_card_adapter)
    check("Avatar Builder population identity, stale-shell rejection, and security", validate_avatar_builder_split_brain_security)
    check(".hapaCatalog append-only full-corpus origin and durable acknowledgement", validate_hapa_catalog_card_adapter)
    check("Anvil, Lore, Second Brain, Wiki, and agent origin profiles and replay", validate_fleet_origin_adapters)
    check("fleet Card backfill, source/ledger/projection digest reconciliation", validate_fleet_backfill_reconciliation)
    check("Card bootstrap snapshots, cursor deltas, acknowledgement, backpressure, and repair", validate_card_subscriptions)
    check("Card convergence SLOs, drift gates, and serving latency", validate_card_observability)
    check("multi-origin conflict, outage, recovery, and 100k Card load", validate_card_chaos_load)
    check("Card backup, empty-service restore, replay, and RPO/RTO", validate_card_disaster_recovery)
    check("Card documentation, registry, Wiki, Second Brain, and flow parity", validate_card_docs_registry_parity)
    check("four-promise five-origin golden release", validate_card_golden_release)
    check("service identity and readiness", validate_service_identity)
    check("sync dry-run", lambda: run("sync", "--dry-run"))
    check("sync", lambda: run("sync"))
    check("search Blue", lambda: run("search", "Blue systems architect", "--type", "avatar"))
    check("search Avatar Genesis", lambda: run("search", "Hapa Avatar Genesis", "--type", "agent_archetype"))
    check("search Hapa Turns", lambda: run("search", "Overwind Hapa Turns", "--type", "hapa_turn"))
    check("lineage candidates", lambda: run("lineage-candidates", "Overwind Hapa Turns", "--type", "hapa_turn"))
    check("attach pack Blue", lambda: run("attach-pack", "avatar", "blue", "--preload"))
    check("smoke", lambda: run("smoke"))
    passed = sum(1 for _, ok, _ in checks if ok)
    print(f"{passed}/{len(checks)} checks passed")
    return 0 if passed == len(checks) else 1


if __name__ == "__main__":
    raise SystemExit(main())
