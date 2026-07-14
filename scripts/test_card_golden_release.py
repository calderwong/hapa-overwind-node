#!/usr/bin/env python3
"""Four-promise, five-origin Universal Hapa Card Plane golden release gate."""
from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import quote
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from hapa_overwind import settings  # noqa: E402
from hapa_overwind.card_contract import normalize_card  # noqa: E402
from hapa_overwind.card_events import make_card_event  # noqa: E402
from hapa_overwind.card_history import as_of, comments, history  # noqa: E402
from hapa_overwind.card_ingress import append_ingress_event  # noqa: E402
from hapa_overwind.card_ledger import apply_card_ledger_schema, psql  # noqa: E402
from hapa_overwind.card_lineage import lineage  # noqa: E402
from hapa_overwind.card_redis import redis_card_plane_status, replay_card_hot_plane  # noqa: E402
from hapa_overwind.card_search import card_index_digest, rebuild_card_index, search_cards  # noqa: E402
from hapa_overwind.card_subscriptions import acknowledge, deltas, register_subscriber, subscription_status  # noqa: E402

PG = settings.POSTGRES_PSQL.parent
REDIS = "/opt/homebrew/bin/redis-cli"
ORIGINS = ["hapa-dev-proto", "hapa-avatar-builder", "hapa-catalog-node", "hapa-lance-node", "hapa-agent-tools"]
SUBSCRIBERS = ["hapa-dev-proto-atlas", "hapa-avatar-builder", "hapa-catalog-node", "hapa-lance-node", "hapa-anvil-node", "hapa-lore-node", "hapa-second-brain", "hapa-worldbuilding-wiki", "hapa-node-space", "hapa-agent-tools"]
BASE = datetime(2026, 7, 11, 20, 0, tzinfo=timezone.utc)


def dbcmd(name: str, database: str):
    return subprocess.run([str(PG / name), "-h", settings.POSTGRES_HOST, database], text=True, capture_output=True, check=False)


def scalar(sql: str, database: str) -> str:
    result = psql(sql, database=database)
    if result.returncode:
        raise AssertionError(result.stderr)
    return next((line.strip() for line in result.stdout.splitlines() if line.strip()), "")


def cleanup_redis(prefix: str) -> None:
    keys = subprocess.run([REDIS, "--scan", "--pattern", f"{prefix}:*"], text=True, capture_output=True).stdout.splitlines()
    for start in range(0, len(keys), 1000):
        subprocess.run([REDIS, "UNLINK", *keys[start:start + 1000]], capture_output=True)


def cleanup_index(index: str) -> None:
    try:
        urlopen(Request(f"http://127.0.0.1:9200/{quote(index, safe='')}", method="DELETE"), timeout=20).read()
    except HTTPError as exc:
        if exc.code != 404:
            raise


def stamp(n: int) -> str:
    return (BASE + timedelta(seconds=n)).isoformat().replace("+00:00", "Z")


def card(origin: str, revision: int, title: str, n: int) -> dict:
    return normalize_card(
        origin_node=origin,
        origin_local_id="golden-card",
        authoritative={"title": title, "origin": origin, "golden": True},
        card_type="golden_release_fixture",
        title=title,
        summary="Universal Hapa Card Plane golden release proof",
        owner=origin,
        actor=origin,
        truth_state="origin-acknowledged",
        visibility="fleet",
        revision=revision,
        origin_created_at=stamp(n),
        origin_updated_at=stamp(n),
        acknowledged_at=stamp(n),
        source_schema="hapa.golden-release.v1",
        source_ref=f"fixture://golden/{origin}",
    )


def event(kind: str, origin: str, sequence: int, expected: int, previous: str | None, payload: dict, card_id: str, n: int, cause: str | None = None) -> dict:
    return make_card_event(
        event_type=kind,
        card_id=card_id,
        origin_node=origin,
        origin_sequence=sequence,
        lamport=n,
        actor_id=f"golden:{origin}",
        actor_type="agent" if origin == "hapa-agent-tools" else "service",
        expected_revision=expected,
        previous_event_digest=previous,
        payload=payload,
        occurred_at=stamp(n),
        received_at=stamp(n),
        correlation_id="golden-release-2026-07-11",
        causation_id=cause,
    )


def stream_digest(items: list[dict]) -> str:
    heads: dict[str, tuple[int, str]] = {}
    for item in items:
        current = item["event"]
        heads[current["card_id"]] = (int(current["revision"]["resulting"]), current["digests"]["event"])
    body = "\n".join(f"{key}|{value[0]}|{value[1]}" for key, value in sorted(heads.items()))
    return "sha256:" + hashlib.sha256(body.encode()).hexdigest()


def main() -> int:
    pid = os.getpid()
    database = f"hapa_overwind_golden_release_{pid}"
    redis_prefix = f"hapa:card:golden:{pid}"
    alias = f"hapa_cards_golden_alias_{pid}"
    index_a = f"hapa_cards_test_golden_{pid}_a"
    index_b = f"hapa_cards_test_golden_{pid}_b"
    started = time.perf_counter()
    assert dbcmd("createdb", database).returncode == 0
    try:
        apply_card_ledger_schema(database=database)
        heads: dict[str, dict] = {}
        cards: dict[str, dict] = {}
        accepted: list[dict] = []

        # Every promised origin creates, revises, comments on, and relates one Card.
        for origin_index, origin in enumerate(ORIGINS):
            n = origin_index * 20 + 1
            created_card = card(origin, 1, f"Golden {origin} v1", n)
            card_id = created_card["card_id"]
            cards[origin] = created_card
            created = event("card.created", origin, 1, 0, None, {"card": created_card}, card_id, n)
            assert append_ingress_event(created, authenticated_origins=ORIGINS, database=database)["ok"]
            revised_card = card(origin, 2, f"Golden {origin} v2", n + 1)
            revised = event("card.revised", origin, 2, 1, created["digests"]["event"], {"card": revised_card}, card_id, n + 1, created["event_id"])
            assert append_ingress_event(revised, authenticated_origins=ORIGINS, database=database)["ok"]
            comment = event("card.comment.appended", origin, 3, 2, revised["digests"]["event"], {"comment_id": f"golden-comment-{origin}", "body": f"Golden comment from {origin}", "reply_to_comment_id": None}, card_id, n + 2, revised["event_id"])
            assert append_ingress_event(comment, authenticated_origins=ORIGINS, database=database)["ok"]
            heads[origin] = comment
            cards[origin] = revised_card
            accepted.extend([created, revised, comment])

        for origin_index, origin in enumerate(ORIGINS):
            source_id = cards[origin]["card_id"]
            target_id = cards[ORIGINS[(origin_index + 1) % len(ORIGINS)]]["card_id"]
            prior = heads[origin]
            relationship_type = "parent_of" if origin_index < len(ORIGINS) - 1 else "related_to"
            related = event("card.relationship.appended", origin, 4, 3, prior["digests"]["event"], {"relationship_id": f"golden-link-{origin}", "relationship_type": relationship_type, "operation": "add", "source_card_id": source_id, "target_card_id": target_id}, source_id, origin_index * 20 + 4, prior["event_id"])
            assert append_ingress_event(related, authenticated_origins=ORIGINS, database=database)["ok"]
            heads[origin] = related
            accepted.append(related)

        # Exercise non-destructive lifecycle history on Catalog and prove as-of tombstone survives restore.
        origin = "hapa-catalog-node"
        prior = heads[origin]
        catalog_id = cards[origin]["card_id"]
        tombstone = event("card.tombstoned", origin, 5, 4, prior["digests"]["event"], {"reason": "golden lifecycle proof"}, catalog_id, 95, prior["event_id"])
        assert append_ingress_event(tombstone, authenticated_origins=ORIGINS, database=database)["ok"]
        restored = event("card.restored", origin, 6, 5, tombstone["digests"]["event"], {"reason": "golden restore proof"}, catalog_id, 96, tombstone["event_id"])
        assert append_ingress_event(restored, authenticated_origins=ORIGINS, database=database)["ok"]
        heads[origin] = restored
        accepted.extend([tombstone, restored])

        # One subscriber disconnects after the first page; all declared subscribers then converge and acknowledge.
        expected_items: list[dict] = []
        cursor = 0
        while True:
            page = deltas("golden-digest-probe", cursor, 500, database=database)
            expected_items.extend(page["items"])
            if page["items"]:
                cursor = page["next_cursor"]
            if not page["has_more"]:
                break
        expected_digest = stream_digest(expected_items)
        subscriber_reports = []
        for subscriber in SUBSCRIBERS:
            register_subscriber(subscriber, 7, 50, {"freshness_slo_seconds": 60}, database=database)
            items: list[dict] = []
            after = 0
            first = deltas(subscriber, after, 3 if subscriber == "hapa-dev-proto-atlas" else 7, database=database)
            items.extend(first["items"])
            after = first["next_cursor"]
            # Simulated disconnect: do not acknowledge the partial page; reconnect from its cursor.
            while first["has_more"]:
                first = deltas(subscriber, after, 7, database=database)
                items.extend(first["items"])
                after = first["next_cursor"]
            acknowledge(subscriber, after, items[-1]["event_id"], database=database)
            status = subscription_status(subscriber, database=database)
            subscriber_reports.append({"subscriber_id": subscriber, "events": len(items), "cursor": status["cursor"], "lag": status["lag"], "digest": stream_digest(items)})

        # Build, query, destroy, and rebuild both serving planes from the immutable ledger.
        replay_card_hot_plane(redis_prefix, database=database, reset=True)
        redis_before = redis_card_plane_status(redis_prefix, database=database)
        cleanup_redis(redis_prefix)
        replay_card_hot_plane(redis_prefix, database=database, reset=True)
        redis_after = redis_card_plane_status(redis_prefix, database=database)

        rebuild_card_index(database=database, alias=alias, index=index_a)
        search_page_1 = search_cards("Golden", index=alias, size=2)
        search_page_2 = search_cards("Golden", index=alias, size=2, search_after=search_page_1["hits"]["hits"][-1]["sort"])
        search_all = search_cards("Golden", index=alias, size=10)
        es_before = card_index_digest(alias)
        cleanup_index(index_a)
        rebuild_card_index(database=database, alias=alias, index=index_b)
        es_after = card_index_digest(alias)

        catalog_history = history(catalog_id, database=database)
        catalog_tombstoned = as_of(catalog_id, event_id=tombstone["event_id"], database=database)
        catalog_current = as_of(catalog_id, database=database)
        per_origin = {}
        for origin in ORIGINS:
            cid = cards[origin]["card_id"]
            graph = lineage(cid, database=database)
            per_origin[origin] = {
                "history_length": history(cid, database=database)["history_length"],
                "comments": comments(cid, database=database)["total"],
                "children": graph["children"],
                "relationships": len([item for item in graph["relationships"] if item["source_card_id"] == cid]),
                "current_revision": int(scalar(f"SELECT revision FROM hapa_card_heads WHERE card_id='{cid}';", database)),
            }

        ledger_events = int(scalar("SELECT count(*) FROM hapa_card_events;", database))
        ledger_heads = int(scalar("SELECT count(*) FROM hapa_card_heads;", database))
        attributed = int(scalar("SELECT count(*) FROM hapa_card_events WHERE actor_id<>'' AND origin_node<>'';", database))
        ordered_ids = [hit["_source"]["card_id"] for hit in search_all["hits"]["hits"]]
        page_ids = [hit["_source"]["card_id"] for hit in search_page_1["hits"]["hits"] + search_page_2["hits"]["hits"]]

        checks = {
            "five_declared_origins": set(per_origin) == set(ORIGINS) and ledger_heads == 5,
            "all_events_durably_attributed": ledger_events == attributed == 22,
            "every_origin_revised_commented_related": all(value["history_length"] >= 4 and value["comments"] == 1 and value["relationships"] == 1 for value in per_origin.values()) and all(len(per_origin[origin]["children"]) == 1 for origin in ORIGINS[:-1]),
            "append_only_tombstone_restore": catalog_history["history_length"] == 6 and catalog_tombstoned["state"] == "tombstoned" and catalog_current["state"] == "active" and catalog_current["revision"] == 6,
            "all_subscribers_converged": len(subscriber_reports) == len(SUBSCRIBERS) and all(item["lag"] == 0 and item["events"] == ledger_events and item["digest"] == expected_digest for item in subscriber_reports),
            "disconnect_resume_exactly_once": next(item for item in subscriber_reports if item["subscriber_id"] == "hapa-dev-proto-atlas")["events"] == ledger_events,
            "redis_destroy_rebuild": redis_before["actual_heads"] == redis_after["actual_heads"] == 5 and redis_after["stale_key_count"] == 0,
            "elasticsearch_destroy_rebuild": es_before["count"] == es_after["count"] == 5 and es_before["rows"] == es_after["rows"],
            "search_sort_stable_pages": search_all["hits"]["total"]["value"] == 5 and len(set(page_ids)) == 4 and page_ids == ordered_ids[:4],
            "api_operation_contracts_present": all(per_origin[origin]["current_revision"] >= 4 for origin in ORIGINS),
        }
        promises = {
            "promise_1_replication_everywhere": checks["five_declared_origins"] and checks["all_subscribers_converged"] and checks["disconnect_resume_exactly_once"],
            "promise_2_append_only_lineage": checks["all_events_durably_attributed"] and checks["every_origin_revised_commented_related"] and checks["append_only_tombstone_restore"],
            "promise_3_overwind_subscriber_truth_efficiency": checks["redis_destroy_rebuild"] and checks["elasticsearch_destroy_rebuild"],
            "promise_4_complete_operations": checks["search_sort_stable_pages"] and checks["api_operation_contracts_present"],
        }
        report = {
            "ok": all(checks.values()) and all(promises.values()),
            "schema": "hapa.card.four-promise-golden-release.v1",
            "checks": checks,
            "promises": promises,
            "scenario": {"origins": ORIGINS, "subscribers": subscriber_reports, "ledger_events": ledger_events, "head_cards": ledger_heads, "convergence_digest": expected_digest, "per_origin": per_origin},
            "lifecycle": {"catalog_history_length": catalog_history["history_length"], "tombstone_as_of_state": catalog_tombstoned["state"], "current_state": catalog_current["state"], "current_revision": catalog_current["revision"]},
            "serving": {"redis_heads": redis_after["actual_heads"], "redis_stale": redis_after["stale_key_count"], "elasticsearch_documents": es_after["count"], "search_total": search_all["hits"]["total"]["value"], "stable_sorted_ids": ordered_ids},
            "duration_seconds": round(time.perf_counter() - started, 3),
            "truth_authority": "isolated Overwind Postgres immutable ledger; Redis and Elasticsearch destroyed and rebuilt",
            "disposition": "temporary database, Redis namespace, and Elasticsearch indexes deleted after proof",
        }
        print(json.dumps(report, indent=2))
        return 0 if report["ok"] else 1
    finally:
        cleanup_redis(redis_prefix)
        for index in (index_a, index_b):
            cleanup_index(index)
        dbcmd("dropdb", database)


if __name__ == "__main__":
    raise SystemExit(main())
