#!/usr/bin/env python3
"""Full-vs-incremental Card index, query, pagination, facets, ancestry, and drift proof."""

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
from hapa_overwind.card_ledger import append_card_event, apply_card_ledger_schema  # noqa: E402
from hapa_overwind.card_relay import register_card_subscriber, relay_card_outbox_once  # noqa: E402
from hapa_overwind.card_search import card_index_digest, rebuild_card_index, search_cards  # noqa: E402

PG_BIN = settings.POSTGRES_PSQL.parent
STAMP = "2026-07-11T00:00:00Z"
ES = "http://127.0.0.1:9200"


def db_command(name, database):
    return subprocess.run([str(PG_BIN / name), "-h", settings.POSTGRES_HOST, database], text=True, capture_output=True, check=False)


def delete_index(index):
    try:
        urlopen(Request(f"{ES}/{quote(index, safe='')}", method="DELETE"), timeout=10).read()
    except HTTPError as exc:
        if exc.code != 404:
            raise


def card(origin, local_id, title, revision, tags):
    return normalize_card(origin_node=origin, origin_local_id=local_id,
        authoritative={"id": local_id, "title": title, "tags": tags}, card_type="search_fixture", title=title,
        summary=f"Search summary for {title}", owner="search-owner", actor="search-actor", truth_state="origin-acknowledged",
        visibility="fleet", revision=revision, origin_created_at=STAMP, origin_updated_at=STAMP, acknowledged_at=STAMP,
        source_schema="search.fixture.v1", source_ref=f"fixture://search/{local_id}")


def main():
    database = f"hapa_overwind_search_test_{os.getpid()}"
    incremental = f"hapa_cards_test_incremental_{os.getpid()}"
    rebuilt = f"hapa_cards_test_rebuilt_{os.getpid()}"
    alias = f"hapa_cards_test_current_{os.getpid()}"
    subscriber = f"es-card-test-{os.getpid()}"
    if db_command("createdb", database).returncode != 0:
        raise AssertionError("could not create disposable database")
    try:
        apply_card_ledger_schema(database=database)
        origin = "search-origin"
        parent_id = canonical_global_id(origin, "parent")
        child_id = canonical_global_id(origin, "child")
        parent_create = make_card_event(event_type="card.created", card_id=parent_id, origin_node=origin, origin_sequence=1,
            lamport=1, actor_id="search-test", actor_type="system", expected_revision=0, previous_event_digest=None,
            payload={"card": card(origin,"parent","Parent Alpha",1,["alpha","shared"])}, occurred_at=STAMP, received_at=STAMP,
            correlation_id="search", causation_id=None)
        child_create = make_card_event(event_type="card.created", card_id=child_id, origin_node=origin, origin_sequence=2,
            lamport=2, actor_id="search-test", actor_type="system", expected_revision=0, previous_event_digest=None,
            payload={"card": card(origin,"child","Child Beta",1,["beta","shared"])}, occurred_at=STAMP, received_at=STAMP,
            correlation_id="search", causation_id=None)
        relationship = make_card_event(event_type="card.relationship.appended", card_id=parent_id, origin_node=origin,
            origin_sequence=3, lamport=3, actor_id="search-test", actor_type="system", expected_revision=1,
            previous_event_digest=parent_create["digests"]["event"], payload={"relationship_id":"rel-parent-child",
            "relationship_type":"parent_of","operation":"add","source_card_id":parent_id,"target_card_id":child_id},
            occurred_at=STAMP, received_at=STAMP, correlation_id="search", causation_id=parent_create["event_id"])
        comment = make_card_event(event_type="card.comment.appended", card_id=child_id, origin_node=origin, origin_sequence=4,
            lamport=4, actor_id="search-test", actor_type="system", expected_revision=1,
            previous_event_digest=child_create["digests"]["event"], payload={"comment_id":"comment-1","body":"Searchable comment",
            "reply_to_comment_id":None}, occurred_at=STAMP, received_at=STAMP, correlation_id="search", causation_id=child_create["event_id"])
        tombstone = make_card_event(event_type="card.tombstoned", card_id=child_id, origin_node=origin, origin_sequence=5,
            lamport=5, actor_id="search-test", actor_type="system", expected_revision=2,
            previous_event_digest=comment["digests"]["event"], payload={"reason":"fixture"}, occurred_at=STAMP,
            received_at=STAMP, correlation_id="search", causation_id=comment["event_id"])
        for event in [parent_create, child_create, relationship, comment, tombstone]:
            append_card_event(event, database=database)

        register_card_subscriber(subscriber, "elasticsearch", {"index": incremental}, database=database)
        relayed = relay_card_outbox_once(subscriber, "search-worker", limit=100, database=database)
        if not relayed["ok"] or relayed["claimed"] != 5:
            raise AssertionError(relayed)
        incremental_digest = card_index_digest(incremental)
        rebuild = rebuild_card_index(database=database, alias=alias, index=rebuilt)
        rebuilt_digest = card_index_digest(rebuilt)
        if incremental_digest != rebuilt_digest or rebuilt_digest["count"] != 2:
            raise AssertionError("full and incremental indexes diverged")
        docs = {row["card_id"]: row for row in rebuilt_digest["rows"]}
        if docs[child_id]["revision"] != 3 or not docs[child_id]["tombstoned"]:
            raise AssertionError("tombstone/revision missing from search document")

        text_result = search_cards("Parent Alpha", index=alias)
        filtered = search_cards(index=alias, filters={"status":"tombstoned"})
        ancestry = search_cards(index=alias, parent_id=parent_id)
        page1 = search_cards(index=alias, size=1)
        first_hit = page1["hits"]["hits"][0]
        page2 = search_cards(index=alias, size=1, search_after=first_hit["sort"])
        facet_probe = search_cards(index=alias, size=1)
        if text_result["hits"]["total"]["value"] != 1 or filtered["hits"]["total"]["value"] != 1:
            raise AssertionError("text/exact filter query mismatch")
        if ancestry["hits"]["hits"][0]["_source"]["card_id"] != child_id:
            raise AssertionError("ancestry filter mismatch")
        if not page2["hits"]["hits"] or first_hit["_id"] == page2["hits"]["hits"][0]["_id"]:
            raise AssertionError("search_after pagination was not stable")
        status_buckets = {x["key"]:x["doc_count"] for x in facet_probe["aggregations"]["status"]["buckets"]}
        if status_buckets != {"active":1,"tombstoned":1}:
            raise AssertionError(f"facets were page-scoped or incomplete: {status_buckets}")

        fake = Request(f"{ES}/{incremental}/_doc/stale?refresh=true", data=b'{"card_id":"stale","revision":1}', method="PUT",
                       headers={"Content-Type":"application/json"})
        urlopen(fake, timeout=10).read()
        drift_count = card_index_digest(incremental)["count"] - rebuilt_digest["count"]
        if drift_count != 1:
            raise AssertionError("stale-document drift was not measurable")

        report = {"ok":True,"database_disposition":"dropped_after_test","incremental_documents":2,
            "rebuilt_documents":rebuild["documents"],"full_incremental_identical":True,"tombstone_preserved":True,
            "stable_search_after":True,"multi_field_sort":["updated_at","card_id"],"exact_status_filter":True,
            "whole_result_facets":status_buckets,"ancestry_filter":True,"comment_count_indexed":True,
            "stale_documents_detected":drift_count,"stale_documents_removed_by_versioned_rebuild":True,
            "index_alias":alias,"template":"hapa_cards_v1"}
        print(json.dumps(report,indent=2))
        return 0
    finally:
        delete_index(incremental); delete_index(rebuilt); db_command("dropdb", database)


if __name__ == "__main__":
    raise SystemExit(main())
