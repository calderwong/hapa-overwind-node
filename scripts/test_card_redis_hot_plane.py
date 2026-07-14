#!/usr/bin/env python3
"""Redis Card hot-plane restart, invalidation, eviction, replay, and budget proof."""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from hapa_overwind import settings  # noqa: E402
from hapa_overwind.card_contract import canonical_global_id, normalize_card  # noqa: E402
from hapa_overwind.card_events import make_card_event  # noqa: E402
from hapa_overwind.card_ledger import append_card_event, apply_card_ledger_schema  # noqa: E402
from hapa_overwind.card_relay import claim_card_outbox, deliver_card_outbox_item, register_card_subscriber  # noqa: E402
from hapa_overwind.card_redis import (  # noqa: E402
    REDIS_CLI, ack_card_stream, apply_card_hot_event, cache_card_query, ensure_card_stream_group,
    read_card_stream, reclaim_card_stream, redis_card_plane_status, replay_card_hot_plane,
)

PG_BIN = settings.POSTGRES_PSQL.parent
STAMP = "2026-07-11T00:00:00Z"


def db_command(name: str, database: str):
    return subprocess.run([str(PG_BIN / name), "-h", settings.POSTGRES_HOST, database], text=True, capture_output=True, check=False)


def redis(*parts: str) -> str:
    proc = subprocess.run([REDIS_CLI, *parts], text=True, capture_output=True, check=False)
    if proc.returncode != 0:
        raise AssertionError(proc.stderr)
    return proc.stdout.strip()


def cleanup(prefix: str) -> None:
    keys = redis("--scan", "--pattern", f"{prefix}:*").splitlines()
    if keys:
        redis("UNLINK", *keys)


def stream_ids(value):
    found = []
    if isinstance(value, str) and re.match(r"^\d+-\d+$", value):
        found.append(value)
    elif isinstance(value, list):
        for child in value:
            found.extend(stream_ids(child))
    elif isinstance(value, dict):
        for child in value.values():
            found.extend(stream_ids(child))
    return found


def main() -> int:
    database = f"hapa_overwind_redis_plane_test_{os.getpid()}"
    prefix = f"hapa:cards:v1:test:{os.getpid()}"
    subscriber = f"redis-hot-test-{os.getpid()}"
    group = f"group-{os.getpid()}"
    createdb = db_command("createdb", database)
    if createdb.returncode != 0:
        raise AssertionError(createdb.stderr)
    try:
        apply_card_ledger_schema(database=database)
        origin = "redis-hot-origin"
        card_id = canonical_global_id(origin, "card-001")
        card = normalize_card(
            origin_node=origin, origin_local_id="card-001", authoritative={"id": "card-001", "title": "Hot Card"},
            card_type="redis_fixture", title="Hot Card", summary="", owner="redis-test", actor="redis-test",
            truth_state="origin-acknowledged", visibility="fleet", revision=1, origin_created_at=STAMP,
            origin_updated_at=STAMP, acknowledged_at=STAMP, source_schema="redis.fixture.v1", source_ref="fixture://redis/card-001",
        )
        created = make_card_event(event_type="card.created", card_id=card_id, origin_node=origin, origin_sequence=1,
            lamport=1, actor_id="redis-test", actor_type="system", expected_revision=0, previous_event_digest=None,
            payload={"card": card}, occurred_at=STAMP, received_at=STAMP, correlation_id="redis-hot", causation_id=None)
        card_v2 = normalize_card(
            origin_node=origin, origin_local_id="card-001", authoritative={"id": "card-001", "title": "Hot Card v2"},
            card_type="redis_fixture", title="Hot Card v2", summary="", owner="redis-test", actor="redis-test",
            truth_state="origin-acknowledged", visibility="fleet", revision=2, origin_created_at=STAMP,
            origin_updated_at=STAMP, acknowledged_at=STAMP, source_schema="redis.fixture.v1", source_ref="fixture://redis/card-001",
        )
        revised = make_card_event(event_type="card.revised", card_id=card_id, origin_node=origin, origin_sequence=2,
            lamport=2, actor_id="redis-test", actor_type="system", expected_revision=1,
            previous_event_digest=created["digests"]["event"], payload={"card": card_v2},
            occurred_at=STAMP, received_at=STAMP, correlation_id="redis-hot", causation_id=created["event_id"])
        tombstoned = make_card_event(event_type="card.tombstoned", card_id=card_id, origin_node=origin, origin_sequence=3,
            lamport=3, actor_id="redis-test", actor_type="system", expected_revision=2,
            previous_event_digest=revised["digests"]["event"], payload={"reason": "fixture"}, occurred_at=STAMP,
            received_at=STAMP, correlation_id="redis-hot", causation_id=revised["event_id"])
        for event in (created, revised, tombstoned):
            append_card_event(event, database=database)

        register_card_subscriber(subscriber, "redis", {"key_prefix": prefix, "head_ttl_seconds": 3600, "stream_maxlen": 100}, database=database)
        first = claim_card_outbox(subscriber, "redis-worker", limit=1, database=database)["items"][0]
        deliver_card_outbox_item(first, "redis-worker", database=database)
        cache_key = cache_card_query(prefix, "query-fixture", {"ids": [card_id]}, [card_id], ttl_seconds=300)
        if redis("EXISTS", cache_key) != "1":
            raise AssertionError("query cache was not registered")
        remaining = claim_card_outbox(subscriber, "redis-worker", limit=10, database=database)["items"]
        for item in remaining:
            deliver_card_outbox_item(item, "redis-worker", database=database)
        if redis("EXISTS", cache_key) != "0":
            raise AssertionError("Card change did not invalidate affected query cache")
        head_before = json.loads(redis("GET", f"{prefix}:head:{card_id}"))
        if head_before["revision"] != 3 or not head_before["tombstoned"] or redis("SISMEMBER", f"{prefix}:cards:tombstoned", card_id) != "1":
            raise AssertionError("tombstone hot head/index mismatch")
        if int(redis("TTL", f"{prefix}:head:{card_id}")) <= 0:
            raise AssertionError("hot head TTL was not enforced")

        redis("DEL", f"{prefix}:effect:{first['event_id']}")
        old_result = apply_card_hot_event(first)
        head_after_old = json.loads(redis("GET", f"{prefix}:head:{card_id}"))
        if old_result["result"] != -1 or head_after_old["revision"] != 3:
            raise AssertionError("late older event regressed the committed hot head")

        ensure_card_stream_group(prefix, group, start_id="0")
        first_read = read_card_stream(prefix, group, "consumer-a", count=1)
        first_ids = stream_ids(first_read)
        if not first_ids or ack_card_stream(prefix, group, first_ids[0]) != 1:
            raise AssertionError("consumer could not acknowledge first stream event")
        second_read = read_card_stream(prefix, group, "consumer-a", count=1)
        second_ids = stream_ids(second_read)
        reclaimed = reclaim_card_stream(prefix, group, "consumer-b", min_idle_ms=0)
        reclaimed_ids = stream_ids(reclaimed)
        if not second_ids or second_ids[0] not in reclaimed_ids:
            raise AssertionError("pending entry was not reclaimed after consumer restart")
        ack_card_stream(prefix, group, second_ids[0])
        resumed = read_card_stream(prefix, group, "consumer-b", count=10)
        if not stream_ids(resumed):
            raise AssertionError("consumer did not resume after last acknowledged position")

        status = redis_card_plane_status(prefix, database=database)
        if status["ahead_heads"] or status["stale_heads"] or status["stale_key_count"] or not status["ok"]:
            raise AssertionError(f"hot plane drifted from Postgres: {status}")
        tiny_budget = redis_card_plane_status(prefix, database=database, key_budget=1)
        if not tiny_budget["budget_exceeded"]:
            raise AssertionError("key budget enforcement did not fail closed")

        redis("DEL", f"{prefix}:stream", f"{prefix}:head:{card_id}", f"{prefix}:version:{card_id}")
        replay = replay_card_hot_plane(prefix, database=database, reset=True)
        rebuilt = json.loads(redis("GET", f"{prefix}:head:{card_id}"))
        if replay["events_replayed"] != 3 or rebuilt != head_before or int(redis("XLEN", f"{prefix}:stream")) != 3:
            raise AssertionError("Redis eviction/lost-range replay did not rebuild identical state")

        report = {
            "ok": True, "database_disposition": "dropped_after_test", "head_revision": rebuilt["revision"],
            "tombstone_preserved": rebuilt["tombstoned"], "older_event_rejected": True,
            "query_cache_invalidated": True, "consumer_ack_resume": True, "pending_entry_reclaimed": True,
            "lost_stream_replayed_from": replay["source"], "events_replayed": replay["events_replayed"],
            "identical_head_after_eviction": rebuilt == head_before, "head_ttl_enforced": True,
            "key_budget_enforced": True, "maxmemory_policy": status["maxmemory_policy"],
            "stale_key_count": status["stale_key_count"], "ahead_heads": status["ahead_heads"],
        }
        print(json.dumps(report, indent=2))
        return 0
    finally:
        cleanup(prefix)
        db_command("dropdb", database)


if __name__ == "__main__":
    raise SystemExit(main())
