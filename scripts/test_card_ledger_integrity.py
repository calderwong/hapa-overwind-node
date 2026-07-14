#!/usr/bin/env python3
"""Real-Postgres integrity and legacy migration tests in a disposable database."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from hapa_overwind import settings  # noqa: E402
from hapa_overwind.card_contract import canonical_global_id, canonical_json, normalize_card  # noqa: E402
from hapa_overwind.card_events import make_card_event  # noqa: E402
from hapa_overwind.card_ledger import CardLedgerError, append_card_event, apply_card_ledger_schema, psql  # noqa: E402
from hapa_overwind.legacy_card_migration import plan_legacy_card_migration  # noqa: E402


PG_BIN = settings.POSTGRES_PSQL.parent
STAMP = "2026-07-11T00:00:00Z"


def database_command(name: str, database: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run([str(PG_BIN / name), "-h", settings.POSTGRES_HOST, database], text=True, capture_output=True, check=False)


def scalar(sql: str, database: str) -> str:
    proc = psql(sql, database=database)
    if proc.returncode != 0:
        raise AssertionError(proc.stderr)
    return next((line.strip() for line in proc.stdout.splitlines() if line.strip()), "")


def card_envelope(origin: str, local_id: str, title: str, aliases=()):
    return normalize_card(
        origin_node=origin, origin_local_id=local_id,
        authoritative={"id": local_id, "title": title},
        card_type="integrity_fixture", title=title, summary="",
        owner="integrity-test", actor="integrity-test",
        truth_state="origin-acknowledged", visibility="fleet", revision=1,
        origin_created_at=STAMP, origin_updated_at=STAMP, acknowledged_at=STAMP,
        source_schema="integrity.fixture.v1", source_ref=f"fixture://{origin}/{local_id}", aliases=aliases,
    )


def event(event_type, card_id, origin, sequence, revision, previous, payload, causation=None, lamport=None):
    return make_card_event(
        event_type=event_type, card_id=card_id, origin_node=origin, origin_sequence=sequence,
        lamport=lamport or sequence, actor_id="integrity-test", actor_type="system",
        expected_revision=revision, previous_event_digest=previous, payload=payload,
        occurred_at=STAMP, received_at=STAMP, correlation_id=f"corr:{card_id}", causation_id=causation,
    )


def must_fail_append(candidate, database, label):
    try:
        append_card_event(candidate, database=database)
    except CardLedgerError:
        return
    raise AssertionError(f"{label} was accepted")


def main() -> int:
    database = f"hapa_overwind_integrity_test_{os.getpid()}"
    createdb = database_command("createdb", database)
    if createdb.returncode != 0:
        raise AssertionError(createdb.stderr)
    try:
        apply_card_ledger_schema(database=database)

        base_id = canonical_global_id("integrity-origin", "base")
        created = event("card.created", base_id, "integrity-origin", 1, 0, None, {"card": card_envelope("integrity-origin", "base", "Base")})
        append_card_event(created, database=database)
        gap = event("card.revised", base_id, "integrity-origin", 3, 1, created["digests"]["event"], {"card": card_envelope("integrity-origin", "base", "Gap")}, created["event_id"], 3)
        must_fail_append(gap, database, "origin sequence gap")
        revised = event("card.revised", base_id, "integrity-origin", 2, 1, created["digests"]["event"], {"card": card_envelope("integrity-origin", "base", "Base v2")}, created["event_id"], 2)
        append_card_event(revised, database=database)
        stale = event("card.revised", base_id, "stale-origin", 1, 1, created["digests"]["event"], {"card": card_envelope("integrity-origin", "base", "Stale")}, created["event_id"], 3)
        must_fail_append(stale, database, "stale expected revision")
        broken_chain = event("card.revised", base_id, "digest-origin", 1, 2, "sha256:" + "0" * 64, {"card": card_envelope("integrity-origin", "base", "Broken")}, revised["event_id"], 3)
        must_fail_append(broken_chain, database, "digest-chain break")

        malformed = dict(revised)
        malformed = json.loads(json.dumps(malformed))
        malformed["event_id"] = malformed["event_id"].replace("00000000000000000002", "00000000000000000009")
        malformed["origin"]["sequence"] = 9
        malformed["digests"]["content"] = "not-a-digest"
        raw = json.dumps(malformed, separators=(",", ":")).replace("'", "''")
        malformed_result = psql(f"SELECT hapa_append_card_event('{raw}'::jsonb);", database=database)
        if malformed_result.returncode == 0:
            raise AssertionError("database digest-shape constraint accepted malformed digest")

        alias_one_id = canonical_global_id("alias-origin-a", "shared")
        alias_one = event("card.created", alias_one_id, "alias-origin-a", 1, 0, None, {"card": card_envelope("alias-origin-a", "shared", "Alias A", ["legacy:collision"])})
        append_card_event(alias_one, database=database)
        alias_two_id = canonical_global_id("alias-origin-b", "shared")
        alias_two = event("card.created", alias_two_id, "alias-origin-b", 1, 0, None, {"card": card_envelope("alias-origin-b", "shared", "Alias B", ["legacy:collision"])})
        before_alias = int(scalar("SELECT count(*) FROM hapa_card_events;", database))
        must_fail_append(alias_two, database, "alias collision")
        if int(scalar("SELECT count(*) FROM hapa_card_events;", database)) != before_alias or scalar(f"SELECT count(*) FROM hapa_card_heads WHERE card_id='{alias_two_id}';", database) != "0":
            raise AssertionError("alias collision escaped partial ledger visibility")

        graph_ids = [canonical_global_id(f"graph-origin-{letter}", letter) for letter in "abc"]
        graph_creates = []
        for letter, card_id in zip("abc", graph_ids):
            candidate = event("card.created", card_id, f"graph-origin-{letter}", 1, 0, None, {"card": card_envelope(f"graph-origin-{letter}", letter, f"Graph {letter.upper()}")})
            append_card_event(candidate, database=database)
            graph_creates.append(candidate)
        rel_ab = event("card.relationship.appended", graph_ids[0], "graph-origin-a", 2, 1, graph_creates[0]["digests"]["event"], {"relationship_id": "rel-ab", "relationship_type": "parent_of", "operation": "add", "source_card_id": graph_ids[0], "target_card_id": graph_ids[1]}, graph_creates[0]["event_id"], 2)
        rel_bc = event("card.relationship.appended", graph_ids[1], "graph-origin-b", 2, 1, graph_creates[1]["digests"]["event"], {"relationship_id": "rel-bc", "relationship_type": "parent_of", "operation": "add", "source_card_id": graph_ids[1], "target_card_id": graph_ids[2]}, graph_creates[1]["event_id"], 2)
        append_card_event(rel_ab, database=database)
        append_card_event(rel_bc, database=database)
        rel_ca = event("card.relationship.appended", graph_ids[2], "graph-origin-c", 2, 1, graph_creates[2]["digests"]["event"], {"relationship_id": "rel-ca", "relationship_type": "parent_of", "operation": "add", "source_card_id": graph_ids[2], "target_card_id": graph_ids[0]}, graph_creates[2]["event_id"], 2)
        before_cycle = int(scalar("SELECT count(*) FROM hapa_card_events;", database))
        must_fail_append(rel_ca, database, "parent-child cycle")
        if int(scalar("SELECT count(*) FROM hapa_card_events;", database)) != before_cycle:
            raise AssertionError("cycle rejection left an immutable event behind")

        migration_input = json.loads((ROOT / "schema" / "examples" / "legacy-card-migration-input.json").read_text(encoding="utf-8"))["records"]
        migration_a = plan_legacy_card_migration(migration_input)
        migration_b = plan_legacy_card_migration(migration_input)
        if canonical_json(migration_a) != canonical_json(migration_b):
            raise AssertionError("legacy migration plan is not idempotent")
        for migration_event in migration_a["events"]:
            append_card_event(migration_event, database=database)
        duplicate_acks = [append_card_event(migration_event, database=database)["outcome"] for migration_event in migration_b["events"]]
        if set(duplicate_acks) != {"idempotent_duplicate"}:
            raise AssertionError("replayed migration did not deduplicate")
        if scalar("SELECT count(*) FROM hapa_card_aliases WHERE alias='legacy:shared';", database) != "0":
            raise AssertionError("ambiguous legacy alias was silently assigned")
        if scalar("SELECT count(*) FROM hapa_card_aliases WHERE alias IN ('legacy:a:card-001','legacy:b:card-001','legacy:c:card-002');", database) != "3":
            raise AssertionError("unambiguous legacy aliases were not mapped")
        if not all(event_row["payload"]["migration"].get("source_fingerprint", "").startswith("sha256:") for event_row in migration_a["events"]):
            raise AssertionError("migration events lack attributable source fingerprints")

        report = {
            "ok": True,
            "database": database,
            "database_disposition": "dropped_after_test",
            "sequence_gap_rejected": True,
            "digest_chain_break_rejected": True,
            "malformed_digest_rejected": True,
            "stale_revision_rejected": True,
            "alias_collision_rejected_atomically": True,
            "parent_cycle_rejected_atomically": True,
            "migration_idempotent": True,
            "migration_events": migration_a["report"]["events_emitted"],
            "migration_cards": migration_a["report"]["canonical_cards"],
            "migration_duplicate_observations": migration_a["report"]["deduplicated_observations"],
            "migration_alias_collisions": migration_a["report"]["alias_collisions"],
            "migration_quarantined_alias_claims": migration_a["report"]["quarantined_alias_claims"],
            "migration_digest": migration_a["migration_digest"],
            "ambiguous_aliases_installed": 0,
            "unambiguous_aliases_installed": 3,
            "source_fingerprints_present": True
        }
        print(json.dumps(report, indent=2))
        return 0
    finally:
        database_command("dropdb", database)


if __name__ == "__main__":
    raise SystemExit(main())
