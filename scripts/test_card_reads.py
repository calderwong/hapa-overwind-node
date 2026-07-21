#!/usr/bin/env python3
"""Acceptance fixtures for authoritative Card get/list/search/sort/facets."""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from hapa_overwind import card_reads  # noqa: E402
from hapa_overwind.card_ledger import psql  # noqa: E402


def main() -> int:
    sample = next(line for line in psql("SELECT card_id FROM hapa_card_heads WHERE origin_node='hapa-catalog-node' ORDER BY card_id LIMIT 1;").stdout.splitlines() if line.strip()).strip()
    accelerated_get = card_reads.get_card(sample)
    missed_get = card_reads.get_card(sample, redis_prefix="hapa:test:missing")

    first = card_reads.search_cards_authoritative(filters={"sources": "hapa-catalog-node"}, sort="source,card_id", limit=7)
    second = card_reads.search_cards_authoritative(filters={"sources": "hapa-catalog-node"}, sort="source,card_id", limit=7, cursor=first["next_cursor"])
    scoped = card_reads.search_cards_authoritative(
        sort="-updated_at,card_id",
        limit=7,
        authorization={"origins": ["hapa-catalog-node"], "private": False, "organization": False},
    )
    read_all = card_reads.search_cards_authoritative(
        sort="-updated_at,card_id",
        limit=7,
        authorization={"read_all": True},
    )
    cursor_mismatch = None
    try:
        card_reads.search_cards_authoritative(filters={"sources": "hapa-anvil-node"}, sort="source,card_id", limit=7, cursor=first["next_cursor"])
    except ValueError as exc:
        cursor_mismatch = str(exc)

    postgres = card_reads.search_cards_authoritative(filters={"sources": "hapa-anvil-node"}, sort="-revision,card_id", limit=20, force_backend="postgres")
    original_es = card_reads._es
    original_projection = card_reads._es_projection_watermark
    try:
        card_reads._es = lambda *_args, **_kwargs: (_ for _ in ()).throw(ConnectionError("fixture outage"))
        outage = card_reads.search_cards_authoritative(filters={"sources": "hapa-anvil-node"}, limit=2)
    finally:
        card_reads._es = original_es
    try:
        card_reads._es_projection_watermark = lambda: 0
        stale = card_reads.search_cards_authoritative(filters={"sources": "hapa-anvil-node"}, limit=2)
    finally:
        card_reads._es_projection_watermark = original_projection

    clauses = card_reads._filter_clauses({"parent_id": "parent-1", "ancestor_id": "root-1"})
    required_meta = {"as_of_watermark", "origin_watermark", "projection_watermarks", "consistency_state", "serving_backend"}
    ids1 = {item["card_id"] for item in first["items"]}
    ids2 = {item["card_id"] for item in second["items"]}
    checks = {
        "get_identity_revision": accelerated_get["card_id"] == sample and accelerated_get["revision"] >= 1,
        "get_hydrates_canonical_envelope": accelerated_get.get("envelope", {}).get("schema") == "hapa.card.envelope.v1" and accelerated_get["envelope"].get("card_id") == sample,
        "get_metadata": all(key in accelerated_get for key in {"as_of_time", "origin_watermark", "projection_watermarks", "consistency_state", "serving_backend"}),
        "redis_miss_explicit": missed_get["serving_backend"] == "postgres" and missed_get["degraded"]["reason"] == "redis_miss_or_stale",
        "global_facets": first["total"] == 2032 and first["facets"]["source"].get("hapa-catalog-node") == 2032,
        "authorization_before_paging": scoped["total"] == 2032 and len(scoped["items"]) == 7 and all(item.get("source") == "hapa-catalog-node" for item in scoped["items"]),
        "read_all_scope": read_all["total"] == 12995 and len(read_all["items"]) == 7,
        "stable_pagination": bool(first["next_cursor"]) and not ids1.intersection(ids2) and first["as_of_watermark"] == second["as_of_watermark"],
        "item_identity_revision": all(item.get("card_id") and item.get("revision", 0) >= 1 for item in first["items"] + second["items"]),
        "response_metadata": all(key in first for key in required_meta),
        "cursor_bound_to_query": cursor_mismatch == "cursor query mismatch",
        "postgres_multisort": postgres["total"] == 10 and postgres["serving_backend"] == "postgres" and postgres["facets"]["source"].get("hapa-anvil-node") == 10,
        "outage_fallback_explicit": outage["serving_backend"] == "postgres" and outage["degraded"]["reason"] == "elasticsearch_unavailable_or_bypassed",
        "stale_fallback_explicit": stale["serving_backend"] == "postgres" and stale["degraded"]["reason"] == "elasticsearch_projection_stale",
        "lineage_filters": {"term": {"parent_ids": "parent-1"}} in clauses and {"term": {"ancestor_ids": "root-1"}} in clauses,
    }
    report = {
        "ok": all(checks.values()),
        "checks": checks,
        "sample_card_id": sample,
        "watermark": first["as_of_watermark"],
        "first_page_ids": sorted(ids1),
        "second_page_ids": sorted(ids2),
        "fallbacks": {"redis": missed_get["degraded"], "elasticsearch_outage": outage["degraded"], "elasticsearch_stale": stale["degraded"]},
    }
    print(json.dumps(report, indent=2))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
