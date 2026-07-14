#!/usr/bin/env python3
"""Destructive ledger tests isolated inside a disposable Postgres database."""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
from copy import deepcopy
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from hapa_overwind import settings  # noqa: E402
from hapa_overwind.card_contract import canonical_global_id, canonical_json  # noqa: E402
from hapa_overwind.card_events import make_card_event  # noqa: E402
from hapa_overwind.card_ledger import (  # noqa: E402
    append_card_event,
    apply_card_ledger_schema,
    card_ledger_snapshot,
    psql,
    rebuild_card_projections,
)


PG_BIN = settings.POSTGRES_PSQL.parent


def database_command(name: str, database: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [str(PG_BIN / name), "-h", settings.POSTGRES_HOST, database],
        text=True, capture_output=True, check=False,
    )


def digest(value) -> str:
    return hashlib.sha256(canonical_json(value).encode("utf-8")).hexdigest()


def scalar(sql: str, database: str) -> str:
    proc = psql(sql, database=database)
    if proc.returncode != 0:
        raise AssertionError(proc.stderr)
    return next((line.strip() for line in proc.stdout.splitlines() if line.strip()), "")


def main() -> int:
    database = f"hapa_overwind_card_test_{os.getpid()}"
    createdb = database_command("createdb", database)
    if createdb.returncode != 0:
        raise AssertionError(f"could not create disposable database: {createdb.stderr}")
    try:
        apply_card_ledger_schema(database=database)
        fixture_paths = sorted((ROOT / "schema" / "examples").glob("hapa-card-event-*.json"))
        by_type = {json.loads(path.read_text(encoding="utf-8"))["event_type"]: json.loads(path.read_text(encoding="utf-8")) for path in fixture_paths}
        chain = [
            by_type["card.created"], by_type["card.revised"], by_type["card.comment.appended"],
            by_type["card.relationship.appended"], by_type["card.tombstoned"],
            by_type["card.restored"], by_type["card.superseded"],
        ]
        target_id = by_type["card.relationship.appended"]["payload"]["target_card_id"]
        target_create = make_card_event(
            event_type="card.created", card_id=target_id, origin_node="fixture-target-origin", origin_sequence=1, lamport=1,
            actor_id="ledger-test", actor_type="system", expected_revision=0, previous_event_digest=None,
            payload={"card": {"card_id": target_id, "title": "Relationship target"}},
            occurred_at="2026-07-11T00:00:00Z", received_at="2026-07-11T00:00:00Z",
            correlation_id="corr-fixture-target", causation_id=None,
        )
        append_card_event(target_create, database=database)
        acknowledgements = [append_card_event(event, database=database) for event in chain]
        if any(not ack.get("ok") or ack.get("outcome") != "accepted" for ack in acknowledgements):
            raise AssertionError(f"append acknowledgement failure: {acknowledgements}")
        duplicate = append_card_event(chain[0], database=database)
        if duplicate.get("outcome") != "idempotent_duplicate" or int(scalar("SELECT count(*) FROM hapa_card_events;", database)) != 8:
            raise AssertionError("idempotent retry created a second logical event")

        atomic_card_id = canonical_global_id("atomic-origin", "card-001")
        atomic_create = make_card_event(
            event_type="card.created", card_id=atomic_card_id, origin_node="atomic-origin", origin_sequence=1, lamport=1,
            actor_id="ledger-test", actor_type="system", expected_revision=0, previous_event_digest=None,
            payload={"card": {"card_id": atomic_card_id, "title": "Atomic fixture"}},
            occurred_at="2026-07-11T00:00:00Z", received_at="2026-07-11T00:00:00Z",
            correlation_id="corr-atomic", causation_id=None,
        )
        append_card_event(atomic_create, database=database)
        invalid_relation = make_card_event(
            event_type="card.relationship.appended", card_id=atomic_card_id, origin_node="atomic-origin", origin_sequence=2, lamport=2,
            actor_id="ledger-test", actor_type="system", expected_revision=1,
            previous_event_digest=atomic_create["digests"]["event"],
            payload={"relationship_id": "rel-atomic", "relationship_type": "related_to", "operation": "add", "source_card_id": atomic_card_id, "target_card_id": chain[0]["card_id"]},
            occurred_at="2026-07-11T00:00:00Z", received_at="2026-07-11T00:00:00Z",
            correlation_id="corr-atomic", causation_id=atomic_create["event_id"],
        )
        invalid_relation = deepcopy(invalid_relation)
        del invalid_relation["payload"]["relationship_id"]
        before_atomic = int(scalar("SELECT count(*) FROM hapa_card_events;", database))
        raw = json.dumps(invalid_relation, separators=(",", ":")).replace("'", "''")
        failed = psql(f"SELECT hapa_append_card_event('{raw}'::jsonb);", database=database)
        after_atomic = int(scalar("SELECT count(*) FROM hapa_card_events;", database))
        atomic_revision = scalar(f"SELECT revision FROM hapa_card_heads WHERE card_id='{atomic_card_id}';", database)
        if failed.returncode == 0 or before_atomic != after_atomic or atomic_revision != "1":
            raise AssertionError("failed projection escaped partial event/head visibility")

        update_attempt = psql("UPDATE hapa_card_events SET event_type='illegal' WHERE ledger_position=1;", database=database)
        delete_attempt = psql("DELETE FROM hapa_card_events WHERE ledger_position=1;", database=database)
        if update_attempt.returncode == 0 or delete_attempt.returncode == 0:
            raise AssertionError("immutable ledger accepted direct UPDATE or DELETE")

        before = card_ledger_snapshot(database=database)
        before_digest = digest(before)
        event_count = len(before["events"])
        if event_count != 9:
            raise AssertionError(f"unexpected ledger count: {event_count}")
        for key in ["receipts", "outbox"]:
            if len(before[key]) != event_count:
                raise AssertionError(f"{key} did not commit atomically with every event")
        if len(before["heads"]) != 3 or len(before["comments"]) != 1 or len(before["relationship_events"]) != 1:
            raise AssertionError("head/comment/relationship projections are incomplete")

        replay = rebuild_card_projections(database=database)
        after = card_ledger_snapshot(database=database)
        after_digest = digest(after)
        if replay.get("events_replayed") != event_count or before_digest != after_digest:
            raise AssertionError("empty projection replay did not reproduce identical state")

        report = {
            "ok": True,
            "database": database,
            "database_disposition": "dropped_after_test",
            "events": event_count,
            "heads": len(after["heads"]),
            "comments": len(after["comments"]),
            "relationship_events": len(after["relationship_events"]),
            "active_relationships": sum(1 for row in after["relationships"] if row["active"]),
            "receipts": len(after["receipts"]),
            "outbox": len(after["outbox"]),
            "producer_watermarks": len(after["producer_watermarks"]),
            "idempotent_retry": duplicate["outcome"],
            "update_rejected": True,
            "delete_rejected": True,
            "atomic_rollback": True,
            "replay_events": replay["events_replayed"],
            "snapshot_sha256_before": before_digest,
            "snapshot_sha256_after": after_digest,
            "replay_identical": True,
        }
        print(json.dumps(report, indent=2))
        return 0
    finally:
        database_command("dropdb", database)


if __name__ == "__main__":
    raise SystemExit(main())
