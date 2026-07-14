#!/usr/bin/env python3
"""Kill/retry/idempotency and no-10k-cap tests for the Card relay."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import quote
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from hapa_overwind import settings  # noqa: E402
from hapa_overwind.card_contract import canonical_global_id, normalize_card  # noqa: E402
from hapa_overwind.card_events import make_card_event  # noqa: E402
from hapa_overwind.card_ledger import append_card_event, apply_card_ledger_schema, psql  # noqa: E402
from hapa_overwind.card_relay import (  # noqa: E402
    claim_card_outbox,
    deliver_card_outbox_item,
    nack_card_outbox,
    register_card_subscriber,
    relay_card_outbox_once,
)


PG_BIN = settings.POSTGRES_PSQL.parent
REDIS_CLI = "/opt/homebrew/bin/redis-cli"
STAMP = "2026-07-11T00:00:00Z"


def database_command(name: str, database: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run([str(PG_BIN / name), "-h", settings.POSTGRES_HOST, database], text=True, capture_output=True, check=False)


def scalar(sql: str, database: str) -> str:
    proc = psql(sql, database=database)
    if proc.returncode != 0:
        raise AssertionError(proc.stderr)
    return next((line.strip() for line in proc.stdout.splitlines() if line.strip()), "")


def envelope(origin: str, local_id: str):
    return normalize_card(
        origin_node=origin, origin_local_id=local_id, authoritative={"id": local_id, "title": "Relay Card"},
        card_type="relay_fixture", title="Relay Card", summary="", owner="relay-test", actor="relay-test",
        truth_state="origin-acknowledged", visibility="fleet", revision=1,
        origin_created_at=STAMP, origin_updated_at=STAMP, acknowledged_at=STAMP,
        source_schema="relay.fixture.v1", source_ref=f"fixture://{origin}/{local_id}",
    )


def cleanup_redis(prefix: str) -> None:
    scan = subprocess.run([REDIS_CLI, "--scan", "--pattern", f"{prefix}:*"], text=True, capture_output=True, check=False)
    for key in scan.stdout.splitlines():
        subprocess.run([REDIS_CLI, "DEL", key], text=True, capture_output=True, check=False)


def cleanup_index(index: str) -> None:
    request = Request(f"http://127.0.0.1:9200/{quote(index, safe='')}", method="DELETE")
    try:
        urlopen(request, timeout=10).read()
    except HTTPError as exc:
        if exc.code != 404:
            raise


def main() -> int:
    database = f"hapa_overwind_relay_test_{os.getpid()}"
    prefix = f"hapa:card:relay:test:{os.getpid()}"
    index = f"hapa_cards_relay_test_{os.getpid()}"
    createdb = database_command("createdb", database)
    if createdb.returncode != 0:
        raise AssertionError(createdb.stderr)
    try:
        apply_card_ledger_schema(database=database)
        origin = "relay-origin"
        card_id = canonical_global_id(origin, "card-001")
        created = make_card_event(
            event_type="card.created", card_id=card_id, origin_node=origin, origin_sequence=1, lamport=1,
            actor_id="relay-test", actor_type="system", expected_revision=0, previous_event_digest=None,
            payload={"card": envelope(origin, "card-001")}, occurred_at=STAMP, received_at=STAMP,
            correlation_id="corr-relay", causation_id=None,
        )
        tombstoned = make_card_event(
            event_type="card.tombstoned", card_id=card_id, origin_node=origin, origin_sequence=2, lamport=2,
            actor_id="relay-test", actor_type="system", expected_revision=1,
            previous_event_digest=created["digests"]["event"], payload={"reason": "relay tombstone"},
            occurred_at=STAMP, received_at=STAMP, correlation_id="corr-relay", causation_id=created["event_id"],
        )
        append_card_event(created, database=database)
        append_card_event(tombstoned, database=database)
        before_duplicate = int(scalar("SELECT count(*) FROM hapa_card_outbox;", database))
        duplicate = append_card_event(created, database=database)
        after_duplicate = int(scalar("SELECT count(*) FROM hapa_card_outbox;", database))
        if duplicate["outcome"] != "idempotent_duplicate" or before_duplicate != after_duplicate or after_duplicate != 2:
            raise AssertionError("duplicate event emitted another outbox change")

        kill_subscriber = f"kill-feed-{os.getpid()}"
        register_card_subscriber(kill_subscriber, "feed", database=database)
        first_claim = claim_card_outbox(kill_subscriber, "worker-before-kill", limit=1, lease_seconds=1, database=database)
        first_item = first_claim["items"][0]
        first_effect = deliver_card_outbox_item(first_item, "worker-before-kill", database=database, acknowledge=False)
        if not first_effect["new_logical_effect"]:
            raise AssertionError("first delivery did not apply a logical effect")
        psql(f"UPDATE hapa_card_outbox_deliveries SET lease_expires_at=now()-interval '1 second' WHERE subscriber_id='{kill_subscriber}' AND event_id='{first_item['event_id']}';", database=database)
        reclaimed = claim_card_outbox(kill_subscriber, "worker-after-restart", limit=1, lease_seconds=30, database=database)
        if reclaimed["items"][0]["event_id"] != first_item["event_id"]:
            raise AssertionError("expired delivery was not reclaimed")
        second_effect = deliver_card_outbox_item(reclaimed["items"][0], "worker-after-restart", database=database, acknowledge=True)
        if second_effect["new_logical_effect"] or scalar(f"SELECT count(*) FROM hapa_card_delivery_effects WHERE subscriber_id='{kill_subscriber}';", database) != "1" or scalar(f"SELECT count(*) FROM hapa_card_feed_events WHERE subscriber_id='{kill_subscriber}';", database) != "1":
            raise AssertionError("redelivery created a duplicate logical effect")
        if scalar(f"SELECT last_ledger_position FROM hapa_card_subscriber_checkpoints WHERE subscriber_id='{kill_subscriber}' AND stream_name='hapa-card-events';", database) != str(first_item["ledger_position"]):
            raise AssertionError("restarted worker did not advance durable checkpoint")

        failure_subscriber = f"failure-feed-{os.getpid()}"
        register_card_subscriber(failure_subscriber, "feed", database=database)
        failure_claim = claim_card_outbox(failure_subscriber, "failure-worker", limit=1, database=database)
        failure_event_id = failure_claim["items"][0]["event_id"]
        first_nack = nack_card_outbox(failure_subscriber, failure_event_id, "failure-worker", "synthetic failure", max_attempts=2, database=database)
        psql(f"UPDATE hapa_card_outbox_deliveries SET available_at=now() WHERE subscriber_id='{failure_subscriber}' AND event_id='{failure_event_id}';", database=database)
        second_claim = claim_card_outbox(failure_subscriber, "failure-worker", limit=1, database=database)
        second_nack = nack_card_outbox(failure_subscriber, failure_event_id, "failure-worker", "synthetic failure again", max_attempts=2, database=database)
        if first_nack["outcome"] != "retry" or second_nack["outcome"] != "dead_letter" or scalar(f"SELECT count(*) FROM hapa_card_dead_letters WHERE subscriber_id='{failure_subscriber}';", database) != "1":
            raise AssertionError("retry/dead-letter policy failed")

        redis_subscriber = f"redis-test-{os.getpid()}"
        es_subscriber = f"es-test-{os.getpid()}"
        feed_subscriber = f"feed-test-{os.getpid()}"
        register_card_subscriber(redis_subscriber, "redis", {"key_prefix": prefix}, database=database)
        register_card_subscriber(es_subscriber, "elasticsearch", {"index": index}, database=database)
        register_card_subscriber(feed_subscriber, "feed", database=database)
        redis_result = relay_card_outbox_once(redis_subscriber, "redis-worker", database=database)
        es_result = relay_card_outbox_once(es_subscriber, "es-worker", database=database)
        feed_result = relay_card_outbox_once(feed_subscriber, "feed-worker", database=database)
        if not all(result["ok"] and result["claimed"] == 2 for result in [redis_result, es_result, feed_result]):
            raise AssertionError("one or more committed-outbox subscribers failed")
        redis_head = subprocess.run([REDIS_CLI, "GET", f"{prefix}:head:{card_id}"], text=True, capture_output=True, check=False)
        redis_stream = subprocess.run([REDIS_CLI, "XLEN", f"{prefix}:stream"], text=True, capture_output=True, check=False)
        if json.loads(redis_head.stdout).get("tombstoned") is not True or redis_stream.stdout.strip() != "2":
            raise AssertionError("Redis consumer did not apply create+tombstone exactly once")
        with urlopen(f"http://127.0.0.1:9200/{quote(index, safe='')}/_doc/{quote(card_id, safe='')}", timeout=10) as response:
            es_doc = json.loads(response.read().decode("utf-8"))["_source"]
        if es_doc.get("tombstoned") is not True or es_doc.get("revision") != 2:
            raise AssertionError("Elasticsearch consumer did not retain committed tombstone head")
        if scalar(f"SELECT count(*) FROM hapa_card_feed_events WHERE subscriber_id='{feed_subscriber}';", database) != "2":
            raise AssertionError("feed consumer did not consume committed outbox")

        bulk_sql = """
        WITH generated AS (
          SELECT g,
                 'hapa-card-event:v1:YnVsaw:' || lpad(g::text,20,'0') || ':' || lpad(to_hex(g),24,'0') AS event_id,
                 'hapa-card:v1:YnVsaw:Y2FyZA' || g::text AS card_id,
                 'sha256:' || lpad(to_hex(100000+g),64,'0') AS event_digest,
                 'sha256:' || lpad(to_hex(200000+g),64,'0') AS content_digest
          FROM generate_series(1,10005) g
        ), inserted AS (
          INSERT INTO hapa_card_events(event_id,card_id,event_type,origin_node,origin_sequence,lamport,correlation_id,causation_id,actor_id,actor_type,expected_revision,resulting_revision,previous_event_digest,content_digest,event_digest,occurred_at,received_at,visibility,payload,event_json)
          SELECT event_id,card_id,'card.created','bulk-'||g,1,1,'bulk-corr',NULL,'bulk-test','system',0,1,NULL,content_digest,event_digest,now(),now(),'fleet','{}'::jsonb,
                 jsonb_build_object('schema','hapa.card.event.v1','event_id',event_id,'event_type','card.created','card_id',card_id,'origin',jsonb_build_object('node','bulk-'||g,'sequence',1),'revision',jsonb_build_object('expected',0,'resulting',1),'digests',jsonb_build_object('event',event_digest,'content',content_digest),'received_at',now())
          FROM generated RETURNING ledger_position,event_id,card_id,event_type,event_json
        )
        INSERT INTO hapa_card_outbox(event_id,ledger_position,card_id,event_type,payload,available_at,created_at)
        SELECT event_id,ledger_position,card_id,event_type,event_json,now(),now() FROM inserted;
        """
        bulk = psql(bulk_sql, database=database, tuples_only=False)
        if bulk.returncode != 0:
            raise AssertionError(f"bulk outbox test failed: {bulk.stderr}")
        outbox_count = int(scalar("SELECT count(*) FROM hapa_card_outbox;", database))
        if outbox_count != 10007:
            raise AssertionError(f"outbox was truncated or lost rows above 10,000: {outbox_count}")

        report = {
            "ok": True,
            "database": database,
            "database_disposition": "dropped_after_test",
            "duplicate_emitted_change": False,
            "kill_after_effect_before_ack_reclaimed": True,
            "redelivery_new_logical_effect": second_effect["new_logical_effect"],
            "logical_effect_rows": 1,
            "retry_outcome": first_nack["outcome"],
            "dead_letter_outcome": second_nack["outcome"],
            "dead_letters": 1,
            "redis_events": int(redis_stream.stdout.strip()),
            "redis_tombstone": True,
            "elasticsearch_revision": es_doc["revision"],
            "elasticsearch_tombstone": es_doc["tombstoned"],
            "feed_events": 2,
            "outbox_rows_after_10k_test": outbox_count,
            "outbox_not_truncated": True,
            "committed_outbox_consumers": ["redis", "elasticsearch", "feed"],
            "no_bypass_card_consumer": "hapa_overwind.card_relay",
        }
        print(json.dumps(report, indent=2))
        return 0
    finally:
        cleanup_redis(prefix)
        cleanup_index(index)
        database_command("dropdb", database)


if __name__ == "__main__":
    raise SystemExit(main())
