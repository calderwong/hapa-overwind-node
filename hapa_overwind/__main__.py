from __future__ import annotations

import argparse
import json
import os
import sys
from time import perf_counter

from . import VERSION
from .adapters import contains_private_ref
from .metrics import metrics_bundle, metrics_catalog, metrics_definition_cards, metrics_export_csv, metrics_export_json, metrics_freshness, metrics_health, metrics_query, metrics_sources, metrics_summary
from .card_ingress import append_ingress_batch, append_ingress_event
from .card_reads import search_cards_authoritative
from .card_client import HapaCardClient
from .native import import_productivity_metrics_csv, native_sync, productivity_metric_search, productivity_metric_shapes, productivity_metrics_live, refresh_productivity_metrics, sync_direct_productivity_sources, sync_elasticsearch_productivity_metrics, sync_metric_file_index, sync_redis_productivity_metrics, sync_second_brain_turn_metrics
from .retrieval import content_candidates, content_candidates_batch, lineage_candidates, lineage_candidates_batch
from .server import capabilities, liveness, readiness, serve, service_status
from .storage import attach_pack, search, status, sync


def print_json(value: dict, code: int = 0) -> None:
    sys.stdout.write(json.dumps(value, indent=2) + "\n")
    raise SystemExit(code)


def run_smoke() -> dict:
    start = perf_counter()
    steps = []

    def step(name, fn):
        s = perf_counter()
        try:
            data = fn()
            ok = bool(data.get("ok", True)) if isinstance(data, dict) else True
            steps.append({"name": name, "ok": ok, "data": data, "duration_seconds": round(perf_counter() - s, 3), "error": None})
        except Exception as exc:  # noqa: BLE001
            steps.append({"name": name, "ok": False, "data": None, "duration_seconds": round(perf_counter() - s, 3), "error": str(exc)})

    step("health", lambda: {"ok": True, "node": "hapa-overwind-node", "version": VERSION})
    step("capabilities", capabilities)
    step("sync_dry_run", lambda: sync(dry_run=True))
    step("sync", lambda: sync(dry_run=False))
    step("search_blue", lambda: search("Blue systems architect", types=["avatar"], limit=5))
    step("search_avatar_agent_genesis", lambda: search("Hapa Avatar Genesis", types=["agent_archetype"], limit=5))
    step("search_hapa_turns", lambda: search("Overwind Hapa Turns", types=["hapa_turn"], limit=5))
    step("lineage_candidates", lambda: lineage_candidates("Overwind Hapa Turns", types=["hapa_turn"], limit=5))
    step("content_candidates", lambda: content_candidates("Hapa Protocol", types=["wiki_article"], limit=5))
    step(
        "metrics_direct_source_sync",
        lambda: {
            "ok": (result := sync_direct_productivity_sources()).get("ok"),
            "duration_seconds": result.get("duration_seconds"),
            "source_status": {key: value.get("ok") for key, value in result.get("sources", {}).items()},
            "turn_reconciliation": result.get("sources", {}).get("turns", {}).get("reconciliation"),
        },
    )
    step("metrics_redis_live_sync", lambda: sync_redis_productivity_metrics(limit=1000))
    step("metrics_live", lambda: productivity_metrics_live(count=3))
    step("metrics_elasticsearch_sync", sync_elasticsearch_productivity_metrics)
    step("metrics_search", lambda: productivity_metric_search("turns per node", limit=3))
    step("metrics_shapes", lambda: productivity_metric_shapes(issues_only=True, limit=100))
    step("metrics_bundle", lambda: metrics_bundle({"metric_ids": ["hapa_turns", "turns_per_node"], "grain": "month", "trailing_count": 12, "trailing_unit": "month"}))
    step("metrics_definition_cards", lambda: metrics_definition_cards({"metric_ids": ["hapa_turns", "turns_per_node"]}))
    step("metrics_health", metrics_health)
    step("metrics_catalog", lambda: {"ok": metrics_catalog().get("ok"), "metric_count": len(metrics_catalog().get("metrics", []))})
    step(
        "metrics_query",
        lambda: metrics_query({"metric_ids": ["hapa_turns"], "grain": "month", "trailing_count": 12, "trailing_unit": "month", "limit": 12}),
    )
    step("metrics_summary", lambda: metrics_summary({"trailing_count": 12, "trailing_unit": "month"}))
    step("metrics_sources", metrics_sources)
    step("metrics_freshness", lambda: metrics_freshness({"metric_ids": ["hapa_turns"]}))
    step("metrics_export_json", lambda: metrics_export_json({"metric_ids": ["hapa_turns"], "limit": 3}))
    step("metrics_export_csv", lambda: {"ok": metrics_export_csv({"metric_ids": ["hapa_turns"], "limit": 3}).get("ok")})
    def metrics_publication_boundary_check():
        payloads = {
            "catalog": metrics_catalog(),
            "query": metrics_query({"metric_ids": ["hapa_turns"], "limit": 3}),
            "summary": metrics_summary({"metric_ids": ["hapa_turns"]}),
            "sources": metrics_sources({"include_private_refs": "true"}),
            "freshness": metrics_freshness({"metric_ids": ["hapa_turns"]}),
            "json_export": metrics_export_json({"metric_ids": ["hapa_turns"], "limit": 3}),
            "csv_export": metrics_export_csv({"metric_ids": ["hapa_turns"], "limit": 3}),
            "live": productivity_metrics_live(count=3),
            "search": productivity_metric_search("turns per node", limit=3),
            "shapes": productivity_metric_shapes(limit=10),
            "bundle": metrics_bundle({"metric_ids": ["hapa_turns", "turns_per_node"], "grain": "month", "trailing_count": 12, "trailing_unit": "month"}),
            "definition_cards": metrics_definition_cards({"metric_ids": ["hapa_turns", "turns_per_node"]}),
            "health": metrics_health(),
        }
        leaks = [name for name, payload in payloads.items() if contains_private_ref(payload)]
        sources_publication = payloads["sources"].get("publication") or {}
        return {
            "ok": not leaks and sources_publication.get("private_refs_included") is False,
            "checked_surfaces": list(payloads),
            "leak_surfaces": leaks,
            "private_opt_in_denied_without_authorization": sources_publication.get("private_refs_included") is False,
            "policy": "Aggregate metrics APIs and exports redact local paths; private source refs require explicit authorized access.",
        }

    step("metrics_publication_boundary", metrics_publication_boundary_check)
    def publication_boundary_check():
        probes = {
            "dev_projection_turns": search("Overwind Hapa Turns", types=["hapa_turn"], limit=5),
            "es_turns": lineage_candidates("Overwind Hapa Turns", types=["hapa_turn"], limit=5),
            "es_private_path_probe": lineage_candidates("/Users/calderwong /var/folders file://", types=["hapa_turn"], limit=5),
            "content_private_path_probe": content_candidates("/Users/calderwong /var/folders file://", types=["content_item", "content_chunk", "wiki_article"], limit=5),
        }
        leaks = []
        for probe_name, payload in probes.items():
            for hit in payload.get("hits") or []:
                public_fields = {key: hit.get(key) for key in ["id", "type", "title", "summary", "source_id", "source_local_id"]}
                if contains_private_ref(public_fields):
                    leaks.append({"probe": probe_name, "hit": public_fields})
        return {
            "ok": not leaks,
            "checked_probes": list(probes),
            "leak_count": len(leaks),
            "leaks": leaks[:5],
            "policy": "Overwind public candidate hits may include compact refs/excerpts, but not raw local filesystem paths or file:// URIs.",
        }

    step("publication_boundary", publication_boundary_check)
    def attach_pack_blue_summary():
        pack = attach_pack("avatar", "blue", preload=True)
        return {"ok": pack.get("ok", False), "source": pack.get("source"), "cache_state": pack.get("cache_state"), "entity": pack.get("entity"), "counts": pack.get("counts")}

    step("attach_pack_blue", attach_pack_blue_summary)
    step("postgres_status", lambda: service_status("postgres"))
    step("elasticsearch_status", lambda: service_status("elasticsearch"))
    step("redis_status", lambda: service_status("redis"))
    step("card_read_search_sort_facets", lambda: search_cards_authoritative(filters={"sources": "hapa-anvil-node"}, sort="source,card_id", limit=3))
    ok = all(s["ok"] for s in steps)
    return {
        "ok": ok,
        "run_id": f"overwind-smoke-{int(start * 1000)}",
        "duration_seconds": round(perf_counter() - start, 3),
        "steps_results": steps,
        "tasks": [],
        "downloads": [],
        "provenance": {"runtime_note": "Native Homebrew Postgres/Elasticsearch/Redis status is checked live; native-sync writes typed Second Brain Hapa Turns and content corpus mirrors to Postgres, indexes compact turn/content docs in Elasticsearch, and caches turn hot keys in Redis. Generic entity/media outbox subscribers remain pending."},
    }


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="hapa_overwind")
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("health")
    sub.add_parser("readiness")
    sub.add_parser("capabilities")
    sync_p = sub.add_parser("sync")
    sync_p.add_argument("--dry-run", action="store_true")
    search_p = sub.add_parser("search")
    search_p.add_argument("query")
    search_p.add_argument("--type", dest="types", action="append", default=[])
    search_p.add_argument("--limit", type=int, default=20)
    candidates_p = sub.add_parser("lineage-candidates")
    candidates_p.add_argument("query")
    candidates_p.add_argument("--type", dest="types", action="append", default=[])
    candidates_p.add_argument("--limit", type=int, default=20)
    batch_p = sub.add_parser("lineage-candidates-batch")
    batch_p.add_argument("--input", required=True, help="JSON file containing a request list or {'requests': [...]}.")
    batch_p.add_argument("--type", dest="types", action="append", default=[])
    batch_p.add_argument("--limit", type=int, default=5)
    content_p = sub.add_parser("content-candidates")
    content_p.add_argument("query")
    content_p.add_argument("--type", dest="types", action="append", default=[])
    content_p.add_argument("--source-system", dest="source_systems", action="append", default=[])
    content_p.add_argument("--limit", type=int, default=20)
    content_batch_p = sub.add_parser("content-candidates-batch")
    content_batch_p.add_argument("--input", required=True, help="JSON file containing a request list or {'requests': [...]}.")
    content_batch_p.add_argument("--type", dest="types", action="append", default=[])
    content_batch_p.add_argument("--source-system", dest="source_systems", action="append", default=[])
    content_batch_p.add_argument("--limit", type=int, default=5)
    card_append_p = sub.add_parser("card-append-event", help="Durably append one Universal Hapa Card event.")
    card_append_p.add_argument("--input", required=True, help="JSON file containing an event or {'event': {...}}.")
    card_append_p.add_argument("--origin", action="append", default=[], help="Authenticated origin node; repeat to authorize more than one.")
    card_batch_p = sub.add_parser("card-append-batch", help="Durably append a batch of Universal Hapa Card events.")
    card_batch_p.add_argument("--input", required=True, help="JSON file containing an event list or {'events': [...]}.")
    card_batch_p.add_argument("--origin", action="append", default=[], help="Authenticated origin node; repeat to authorize more than one.")
    def card_client_args(p, *, origin=False, admin=False):
        p.add_argument("--base-url", default=os.environ.get("HAPA_OVERWIND_URL", "http://127.0.0.1:8788"))
        p.add_argument("--token", default=os.environ.get("HAPA_OVERWIND_TOKEN", ""))
        if origin:p.add_argument("--origin-node", default=os.environ.get("HAPA_OVERWIND_ORIGIN_NODE", ""))
        if admin:p.add_argument("--admin", action="store_true", help="Send the scoped Card admin authorization header.")
    card_get_p=sub.add_parser("card-get");card_get_p.add_argument("card_id");card_client_args(card_get_p)
    card_search_p=sub.add_parser("card-search");card_search_p.add_argument("query",nargs="?",default="");card_search_p.add_argument("--sources",default="");card_search_p.add_argument("--limit",type=int,default=25);card_client_args(card_search_p)
    card_history_p=sub.add_parser("card-history");card_history_p.add_argument("card_id");card_history_p.add_argument("--limit",type=int,default=100);card_client_args(card_history_p)
    card_comments_p=sub.add_parser("card-comments");card_comments_p.add_argument("card_id");card_client_args(card_comments_p)
    card_lineage_p=sub.add_parser("card-lineage");card_lineage_p.add_argument("card_id");card_lineage_p.add_argument("--include-inactive",action="store_true");card_client_args(card_lineage_p)
    card_observability_p=sub.add_parser("card-observability");card_client_args(card_observability_p)
    card_mutate_p=sub.add_parser("card-mutate");card_mutate_p.add_argument("operation",choices=["create","revise","tombstone","restore","comment","comment_moderate","relationship","relationship_tombstone"]);card_mutate_p.add_argument("--card-id",default="");card_mutate_p.add_argument("--input",required=True);card_mutate_p.add_argument("--confirm",action="store_true");card_client_args(card_mutate_p,origin=True)
    card_admin_status_p=sub.add_parser("card-admin-status");card_client_args(card_admin_status_p,admin=True)
    card_admin_repair_p=sub.add_parser("card-admin-repair");card_admin_repair_p.add_argument("--input",required=True);card_admin_repair_p.add_argument("--confirm",action="store_true");card_client_args(card_admin_repair_p,admin=True)
    sub.add_parser("card-mcp-serve")
    attach_p = sub.add_parser("attach-pack")
    attach_p.add_argument("entity_type", choices=["avatar", "scene"])
    attach_p.add_argument("ref")
    attach_p.add_argument("--preload", action="store_true")
    native_p = sub.add_parser("native-sync")
    native_p.add_argument("--limit", type=int, default=0)
    metrics_p = sub.add_parser("metrics-import")
    metrics_p.add_argument("--input", default=None, help="Path to consolidated_metrics.csv. Defaults to HAPA_PRODUCTIVITY_METRICS_CSV.")
    metrics_p.add_argument("--limit", type=int, default=0)
    metrics_refresh_p = sub.add_parser("metrics-refresh")
    metrics_refresh_p.add_argument("--dashboard-root", default=None, help="Dashboard repo/root containing scripts/build_metrics.py.")
    metrics_refresh_p.add_argument("--skip-build", action="store_true", help="Only import the existing consolidated_metrics.csv.")
    metrics_refresh_p.add_argument("--limit", type=int, default=0)
    sub.add_parser("metrics-sync-turns", help="Load canonical Second Brain turn metrics and reconcile the Overwind turn mirror.")
    sub.add_parser("metrics-sync-sources", help="Refresh all implemented direct productivity metric sources.")
    sub.add_parser("metrics-index-files", help="Rebuild the declared Hapa root/file index and derived filesystem metrics.")
    metrics_live_p = sub.add_parser("metrics-sync-live", help="Relay pending Postgres metric outbox events to bounded Redis hot views.")
    metrics_live_p.add_argument("--limit", type=int, default=100)
    sub.add_parser("metrics-sync-search", help="Rebuild Elasticsearch metric definition and source-shape indexes.")
    metrics_search_p = sub.add_parser("metrics-search", help="Search productivity metric definitions through Elasticsearch.")
    metrics_search_p.add_argument("query")
    metrics_search_p.add_argument("--limit", type=int, default=20)
    metrics_shapes_p = sub.add_parser("metrics-shapes", help="Inspect indexed metric coverage, source shapes, and size gaps.")
    metrics_shapes_p.add_argument("--issues-only", action="store_true")
    metrics_shapes_p.add_argument("--limit", type=int, default=200)
    metrics_bundle_p = sub.add_parser("metrics-bundle", help="Prepare a Postgres-backed metric bundle for agents or Hapa apps.")
    metrics_bundle_p.add_argument("--metric-id", dest="metric_ids", action="append", default=[])
    metrics_bundle_p.add_argument("--grain", choices=["day", "week", "month", "year"], default="month")
    metrics_bundle_p.add_argument("--start", default=None)
    metrics_bundle_p.add_argument("--end", default=None)
    metrics_cards_p = sub.add_parser("metrics-cards", help="List durable metric definition Card records.")
    metrics_cards_p.add_argument("--metric-id", dest="metric_ids", action="append", default=[])
    metrics_health_p = sub.add_parser("metrics-health", help="Evaluate source refresh age, completeness, divergence, and errors.")
    metrics_health_p.add_argument("--stale-after-seconds", type=int, default=129600)
    sub.add_parser("status")
    sub.add_parser("smoke")
    serve_p = sub.add_parser("serve")
    serve_p.add_argument("--host", default=None)
    serve_p.add_argument("--port", type=int, default=None)
    args = parser.parse_args(argv)

    if args.cmd == "health":
        print_json(liveness())
    if args.cmd == "readiness":
        report = readiness()
        print_json(report, code=0 if report.get("ok") else 1)
    if args.cmd == "capabilities":
        print_json(capabilities())
    if args.cmd == "sync":
        print_json(sync(dry_run=args.dry_run))
    if args.cmd == "search":
        print_json(search(args.query, types=args.types, limit=args.limit))
    if args.cmd == "lineage-candidates":
        print_json(lineage_candidates(args.query, types=args.types, limit=args.limit))
    if args.cmd == "lineage-candidates-batch":
        with open(args.input, "r", encoding="utf-8") as handle:
            data = json.load(handle)
        requests = data.get("requests", data) if isinstance(data, dict) else data
        print_json(lineage_candidates_batch(requests, default_types=args.types, default_limit=args.limit))
    if args.cmd == "content-candidates":
        print_json(content_candidates(args.query, types=args.types, source_systems=args.source_systems, limit=args.limit))
    if args.cmd == "content-candidates-batch":
        with open(args.input, "r", encoding="utf-8") as handle:
            data = json.load(handle)
        requests = data.get("requests", data) if isinstance(data, dict) else data
        print_json(
            content_candidates_batch(
                requests,
                default_types=args.types,
                default_source_systems=args.source_systems,
                default_limit=args.limit,
            )
        )
    if args.cmd == "card-append-event":
        with open(args.input, "r", encoding="utf-8") as handle:
            data = json.load(handle)
        event = data.get("event", data) if isinstance(data, dict) else data
        origins = args.origin or ([event.get("origin", {}).get("node")] if isinstance(event, dict) else [])
        result = append_ingress_event(event, authenticated_origins=origins)
        status = int(result.pop("http_status", 500))
        print_json(result, code=0 if result.get("ok") else 1)
    if args.cmd == "card-append-batch":
        with open(args.input, "r", encoding="utf-8") as handle:
            data = json.load(handle)
        events = data.get("events", data) if isinstance(data, dict) else data
        inferred = sorted({event.get("origin", {}).get("node") for event in events if isinstance(event, dict) and event.get("origin", {}).get("node")}) if isinstance(events, list) else []
        result = append_ingress_batch(events, authenticated_origins=args.origin or inferred)
        status = int(result.pop("http_status", 500))
        print_json(result, code=0 if result.get("ok") else 1)
    if args.cmd == "card-mcp-serve":
        from .mcp_server import run
        run();return
    if args.cmd.startswith("card-") and args.cmd not in {"card-append-event","card-append-batch","card-mcp-serve"}:
        client=HapaCardClient(args.base_url,args.token,getattr(args,"origin_node",""),admin=getattr(args,"admin",False))
        if args.cmd=="card-get":print_json(client.get(args.card_id))
        if args.cmd=="card-search":print_json(client.search(args.query,sources=args.sources,limit=args.limit))
        if args.cmd=="card-history":print_json(client.history(args.card_id,limit=args.limit))
        if args.cmd=="card-comments":print_json(client.comments(args.card_id))
        if args.cmd=="card-lineage":print_json(client.lineage(args.card_id,include_inactive=str(args.include_inactive).lower()))
        if args.cmd=="card-observability":print_json(client.observability())
        if args.cmd=="card-mutate":
            with open(args.input,"r",encoding="utf-8") as handle:data=json.load(handle)
            print_json(client.mutate(args.operation,data,args.card_id,confirm=args.confirm))
        if args.cmd=="card-admin-status":print_json(client.admin_status())
        if args.cmd=="card-admin-repair":
            with open(args.input,"r",encoding="utf-8") as handle:data=json.load(handle)
            print_json(client.admin_repair(data,confirm=args.confirm))
    if args.cmd == "attach-pack":
        print_json(attach_pack(args.entity_type, args.ref, preload=args.preload), code=0)
    if args.cmd == "native-sync":
        print_json(native_sync(limit=args.limit))
    if args.cmd == "metrics-import":
        print_json(import_productivity_metrics_csv(args.input, limit=args.limit))
    if args.cmd == "metrics-refresh":
        print_json(refresh_productivity_metrics(dashboard_root=args.dashboard_root, skip_build=args.skip_build, limit=args.limit))
    if args.cmd == "metrics-sync-turns":
        print_json(sync_second_brain_turn_metrics())
    if args.cmd == "metrics-sync-sources":
        print_json(sync_direct_productivity_sources())
    if args.cmd == "metrics-index-files":
        print_json(sync_metric_file_index())
    if args.cmd == "metrics-sync-live":
        print_json(sync_redis_productivity_metrics(limit=args.limit))
    if args.cmd == "metrics-sync-search":
        print_json(sync_elasticsearch_productivity_metrics())
    if args.cmd == "metrics-search":
        print_json(productivity_metric_search(args.query, limit=args.limit))
    if args.cmd == "metrics-shapes":
        print_json(productivity_metric_shapes(issues_only=args.issues_only, limit=args.limit))
    if args.cmd == "metrics-bundle":
        print_json(metrics_bundle({"metric_ids": args.metric_ids, "grain": args.grain, "start": args.start, "end": args.end}))
    if args.cmd == "metrics-cards":
        print_json(metrics_definition_cards({"metric_ids": args.metric_ids}))
    if args.cmd == "metrics-health":
        print_json(metrics_health({"stale_after_seconds": args.stale_after_seconds}))
    if args.cmd == "status":
        print_json(status())
    if args.cmd == "smoke":
        report = run_smoke()
        print_json(report, code=0 if report["ok"] else 1)
    if args.cmd == "serve":
        serve(host=args.host or "127.0.0.1", port=args.port or 8788)


if __name__ == "__main__":
    main()
