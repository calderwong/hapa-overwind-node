from __future__ import annotations

import json
import hmac
import os
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, unquote, urlparse
from urllib.request import urlopen

from . import VERSION
from . import settings
from .metrics import (
    metrics_catalog,
    metrics_bundle,
    metrics_definition_cards,
    metrics_export_csv,
    metrics_export_json,
    metrics_freshness,
    metrics_health,
    metrics_query,
    metrics_sources,
    metrics_summary,
)
from .card_ingress import append_ingress_batch, append_ingress_event, parse_authenticated_origins
from .card_ledger import CardLedgerError
from .card_mutations import CardMutationError, mutate_card
from .card_history import as_of as card_as_of, comments as card_comments, history as card_history
from .card_lineage import lineage as card_lineage
from .card_admin import CardAdminError, repair as card_admin_repair, sync_status as card_admin_sync_status
from .card_observability import observe_request as observe_card_request, status as card_observability_status
from .card_reads import get_card as get_universal_card, search_cards_authoritative
from .card_subscriptions import (
    SubscriptionError, acknowledge as acknowledge_card_subscription, deltas as card_subscription_deltas,
    register_subscriber as register_card_subscription, repair_range as repair_card_subscription_range,
    snapshot as card_subscription_snapshot, subscription_status as card_subscription_status,
)
from .native import productivity_metric_search, productivity_metric_shapes, productivity_metrics_live
from .retrieval import content_candidates, content_candidates_batch, lineage_candidates, lineage_candidates_batch
from .storage import attach_pack, record_preload, search, status, sync, load_projection
from .telemetry import collect as collect_telemetry
from .card_security import RateLimiter, actor_allowed, authenticate, authorized_origins, has_scope, subscriber_allowed


PUBLIC_LOOPBACK_METRICS_GET_PATHS = {
    "/v1/metrics/catalog", "/v1/metrics/query", "/v1/metrics/summary", "/v1/metrics/sources",
    "/v1/metrics/freshness", "/v1/metrics/health", "/v1/metrics/live", "/v1/metrics/search",
    "/v1/metrics/shapes", "/v1/metrics/bundle", "/v1/metrics/cards",
    "/v1/metrics/exports/dashboard-data.json", "/v1/metrics/exports/consolidated_metrics.csv",
}


PROCESS_STARTED_MONOTONIC = time.monotonic()
CARD_RATE_LIMITER = RateLimiter()


def liveness() -> dict:
    return {
        "ok": True,
        "node": "hapa-overwind-node",
        "service": "overwind",
        "display_name": "Hapa Overwind",
        "version": VERSION,
        "contract": "hapa.overwind.service.v1",
        "pid": os.getpid(),
        "uptime_seconds": round(time.monotonic() - PROCESS_STARTED_MONOTONIC, 3),
        "auth_configured": bool(settings.TOKEN or settings.CARD_IDENTITY_REGISTRY.exists()),
    }


def projection_readiness() -> dict:
    try:
        stat = settings.PROJECTION_PATH.stat()
        return {
            "ok": stat.st_size > 0,
            "service": "dev_projection",
            "status": "available" if stat.st_size > 0 else "empty",
            "path": str(settings.PROJECTION_PATH),
            "bytes": stat.st_size,
            "modified_at_epoch": stat.st_mtime,
        }
    except OSError as exc:
        return {
            "ok": False,
            "service": "dev_projection",
            "status": "unavailable",
            "path": str(settings.PROJECTION_PATH),
            "error": str(exc),
        }


def readiness() -> dict:
    started = time.perf_counter()
    names = ["postgres", "redis", "elasticsearch"]
    with ThreadPoolExecutor(max_workers=len(names)) as pool:
        services = dict(zip(names, pool.map(service_status, names)))
    projection = projection_readiness()
    ready = projection["ok"] and all(item.get("ok") for item in services.values())
    return {
        "ok": ready,
        "node": "hapa-overwind-node",
        "service": "overwind",
        "status": "ready" if ready else "degraded",
        "contract": "hapa.overwind.readiness.v1",
        "duration_ms": round((time.perf_counter() - started) * 1000, 3),
        "projection": projection,
        "services": services,
    }


def capabilities() -> dict:
    return {
        "ok": True,
        "node": "hapa-overwind-node",
        "service": "overwind",
        "display_name": "Hapa Overwind",
        "version": VERSION,
        "contract": "hapa.overwind.capabilities.v1",
        "endpoints": {
            "liveness": "/health",
            "readiness": "/ready",
            "capabilities": "/capabilities",
            "sync_status": "/v1/sync/status",
        },
        "capabilities": [
            "contract/universal-card-envelope-v1",
            "contract/universal-card-event-lineage-v1",
            "source-adapter/avatar-dashboard",
            "source-adapter/avatar-builder",
            "source-adapter/avatar-agent-contract",
            "source-adapter/second-brain-hapa-turns",
            "source-adapter/second-brain-turn-metrics",
            "source-adapter/ai-spend-metrics",
            "source-adapter/second-brain-registry-metrics",
            "source-adapter/hapa-skill-registry-metrics",
            "source-adapter/avatar-registry-metrics",
            "source-adapter/productivity-ratio-metrics",
            "source-adapter/indexed-file-metrics",
            "source-adapter/second-brain-content-corpus",
            "projection/dev-json",
            "projection/hapa-turns-compact-mirror",
            "api/attach-pack",
            "api/lineage-candidates",
            "api/lineage-candidates-batch",
            "api/content-candidates",
            "api/content-candidates-batch",
            "api/metrics-catalog",
            "api/metrics-query",
            "api/metrics-summary",
            "api/metrics-freshness",
            "api/metrics-exports",
            "api/metrics-search",
            "api/metrics-shapes",
            "api/metrics-bundle",
            "api/metrics-definition-cards",
            "api/metrics-health",
            "api/preload-contract",
            "api/liveness",
            "api/readiness",
            "api/card-event-ingress",
            "api/card-event-ingress-batch",
            "api/card-snapshot-delta-subscriptions-v1",
            "api/card-read-search-sort-facets-v1",
            "api/card-create-revise-tombstone-restore-v1",
            "api/card-comments-history-asof-v1",
            "api/card-parent-child-lineage-v1",
            "api/card-sync-admin-repair-v1",
            "api/card-slo-drift-observability-v1",
            "sdk/card-http-client-v1",
            "cli/card-operator-v1",
            "ui/card-console-v1",
            "mcp/card-agent-tools-v1",
            "delivery/transactional-card-outbox-relay-v1",
            "redis/card-hot-stream-plane-v1",
            "elasticsearch/card-search-index-v1",
            "sdk/origin-card-outbox-adapter-v1",
            "source-adapter/dev-proto-atlas-cards-v1",
            "source-adapter/dev-proto-overlay-replay-parity-v1",
            "source-adapter/lance-card-plane-v1",
            "source-adapter/avatar-builder-card-origin-v1",
        "source-adapter/avatar-builder-service-identity-security-v1",
        "source-adapter/hapa-catalog-append-only-card-origin-v1",
        "source-adapter/fleet-anvil-lore-second-brain-agent-cards-v1",
        "migration/fleet-card-backfill-reconciliation-v1",
            "retrieval/elasticsearch-turn-candidates",
            "retrieval/elasticsearch-turn-candidates-batch",
            "retrieval/elasticsearch-content-candidates",
            "retrieval/elasticsearch-content-candidates-batch",
            "search/dev-json-fallback",
            "postgres/schema-contract",
            "postgres/immutable-card-ledger-v1",
            "postgres/card-ledger-integrity-v1",
            "postgres/card-outbox-leases-retries-deadletters-v1",
            "postgres/second-brain-turn-mirror",
            "postgres/second-brain-content-corpus-mirror",
            "postgres/productivity-metrics-warehouse",
            "elasticsearch/subscriber-contract",
            "elasticsearch/card-versioned-alias-rebuild-v1",
            "elasticsearch/hapa-turns-v1",
            "elasticsearch/hapa-second-brain-content-v1",
            "elasticsearch/productivity-metrics-shape-index-contract",
            "redis/hot-pool-contract",
            "redis/card-consumer-groups-replay-v1",
            "redis/hapa-turn-hot-keys",
            "redis/productivity-metrics-live-stream-contract",
        ],
        "auth": {
            "health_public": True,
            "readiness_public": True,
            "bearer_required": True,
            "configured": bool(settings.TOKEN),
        },
    }


def service_status(name: str) -> dict:
    if name == "postgres":
        cmd = ["/opt/homebrew/opt/postgresql@16/bin/pg_isready", "-h", "127.0.0.1", "-p", "5432", "-d", "hapa_overwind"]
        proc = subprocess.run(cmd, text=True, capture_output=True, check=False)
        return {"ok": proc.returncode == 0, "service": name, "backend": "native-homebrew", "url": "postgresql://127.0.0.1:5432/hapa_overwind", "status": "healthy" if proc.returncode == 0 else "unavailable", "detail": (proc.stdout or proc.stderr).strip()}
    if name == "redis":
        ping = subprocess.run(["/opt/homebrew/bin/redis-cli", "-h", "127.0.0.1", "-p", "6379", "ping"], text=True, capture_output=True, check=False)
        config = subprocess.run(["/opt/homebrew/bin/redis-cli", "CONFIG", "GET", "maxmemory"], text=True, capture_output=True, check=False)
        return {"ok": ping.returncode == 0 and "PONG" in ping.stdout, "service": name, "backend": "native-homebrew", "url": "redis://127.0.0.1:6379/0", "status": "healthy" if ping.returncode == 0 else "unavailable", "detail": ping.stdout.strip() or ping.stderr.strip(), "maxmemory": config.stdout.strip().splitlines()[-1] if config.returncode == 0 and config.stdout.strip() else ""}
    if name == "elasticsearch":
        try:
            with urlopen("http://127.0.0.1:9200", timeout=2) as response:
                payload = json.loads(response.read().decode("utf-8"))
            return {"ok": True, "service": name, "backend": "native-homebrew", "url": "http://127.0.0.1:9200", "status": "healthy", "version": payload.get("version", {}).get("number"), "cluster_name": payload.get("cluster_name")}
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "service": name, "backend": "native-homebrew", "url": "http://127.0.0.1:9200", "status": "unavailable", "error": str(exc)}
    return {"ok": False, "service": name, "status": "unknown_service"}


def dashboard_html() -> str:
    st = status()
    counts = st.get("counts", {})
    panel_dir = Path(__file__).resolve().parents[1] / "admin_panel"
    try:
        panel_css = (panel_dir / "hapa-overwind-telemetry.css").read_text(encoding="utf-8")
        panel_js = (panel_dir / "hapa-overwind-telemetry.js").read_text(encoding="utf-8")
        card_console_js = (panel_dir / "hapa-card-console.js").read_text(encoding="utf-8")
    except OSError:
        panel_css = ""
        panel_js = ""
        card_console_js = ""
    return f"""<!doctype html>
<html lang=\"en\"><head><meta charset=\"utf-8\"><meta name=\"viewport\" content=\"width=device-width,initial-scale=1\">
<title>Hapa Overwind</title>
<style>
body{{margin:0;background:#02040a;color:#d8f6ff;font-family:-apple-system,BlinkMacSystemFont,Segoe UI,sans-serif}}
main{{max-width:1280px;margin:0 auto;padding:24px}}
.card{{border:1px solid #1f8cff66;background:#0c1b30;border-radius:18px;padding:18px;margin:14px 0;box-shadow:0 0 30px #006dff22}}
h1{{color:#73d7ff;margin-bottom:4px}} code{{color:#9fffb6}} .grid{{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:12px}}
.metric{{background:#071426;border:1px solid #2dd4bf55;border-radius:14px;padding:14px}}
.metric b{{display:block;font-size:28px;color:#9fffb6}}
.ok{{color:#39ff14}} .warn{{color:#ffd27a}} a{{color:#72e7ff}}
{panel_css}
</style></head><body><main>
<h1>Hapa Overwind</h1>
<p>Local Hapa data over-layer: app-local writers → Postgres contract → Elasticsearch subscriber → Redis hot pool.</p>
<div class=\"card\"><h2>Projection</h2><p>Updated: <code>{st.get('updated_at') or 'not synced'}</code></p><p>Path: <code>{st.get('projection_path')}</code></p><div class=\"grid\">
<div class=\"metric\">Sources<b>{counts.get('sources',0)}</b></div><div class=\"metric\">Entities<b>{counts.get('entities',0)}</b></div><div class=\"metric\">Edges<b>{counts.get('edges',0)}</b></div><div class=\"metric\">Media<b>{counts.get('media',0)}</b></div><div class=\"metric\">Outbox<b>{counts.get('outbox',0)}</b></div>
</div></div>
<div class=\"card\"><h2>Native runtime</h2><p class=\"ok\">Native Postgres, Redis, and Elasticsearch are installed; live status is shown below.</p></div>
<div class=\"card\" id=\"hapa-card-slo-dashboard\"><h2>Card convergence</h2><p data-card-slo-state>Provide an operator token to load live Card SLOs.</p><div class=\"grid\" data-card-slo-metrics></div><div data-card-slo-alerts></div></div>
<div id=\"overwind-admin-panel\" data-hapa-overwind-telemetry data-autoload=\"true\" data-endpoint=\"/v1/admin/telemetry\"></div>
<div id=\"hapa-card-console\"></div>
<div class=\"card\"><h2>Quick commands</h2><pre>python3 -m hapa_overwind sync
python3 -m hapa_overwind native-sync
python3 -m hapa_overwind search \"Blue systems architect\"
python3 -m hapa_overwind attach-pack avatar blue --preload
python3 -m hapa_overwind smoke</pre></div>
</main><script>{panel_js}</script><script>{card_console_js}</script><script>
const owToken=(window.__HAPA_OVERWIND__||{{}}).token||'';
if(window.HapaCardConsole)window.HapaCardConsole.render(document.getElementById('hapa-card-console'),{{token:owToken}});
(async()=>{{if(!owToken)return;const root=document.getElementById('hapa-card-slo-dashboard');try{{const r=await fetch('/v1/cards/observability',{{headers:{{Authorization:'Bearer '+owToken}}}});const d=await r.json();root.querySelector('[data-card-slo-state]').textContent=d.ok?'All convergence gates are healthy.':'Card convergence needs attention.';const values=[['Ledger head',d.ledger.head],['Subscribers',d.subscribers.length],['Redis lag',d.redis.lag],['Search lag',d.elasticsearch.lag],['Dead letters',d.dead_letters]];const grid=root.querySelector('[data-card-slo-metrics]');values.forEach(([label,value])=>{{const box=document.createElement('div');box.className='metric';const b=document.createElement('b');b.textContent=value;box.textContent=label;box.appendChild(b);grid.appendChild(box)}});root.querySelector('[data-card-slo-alerts]').textContent=d.failing_gates.length?d.failing_gates.map(x=>x.gate+': '+x.repair).join(' · '):'No active Card-plane alerts.'}}catch(e){{root.querySelector('[data-card-slo-state]').textContent='Card SLO data is temporarily unavailable.'}}}})();
</script></body></html>"""


class Handler(BaseHTTPRequestHandler):
    server_version = "HapaOverwind/0.1"

    def do_OPTIONS(self) -> None:  # noqa: N802
        origin = self.headers.get("Origin", "")
        if origin not in settings.ALLOWED_ORIGINS:
            self.send_response(403)
            self.end_headers()
            return
        self.send_response(204)
        self.write_cors_headers(origin)
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Authorization, Content-Type, X-Hapa-Private-Access, X-Hapa-Origin-Node, X-Hapa-Admin")
        self.send_header("Access-Control-Max-Age", "600")
        self.end_headers()

    def do_GET(self) -> None:  # noqa: N802
        self._hapa_request_started = time.perf_counter()
        parsed = urlparse(self.path)
        path = parsed.path.rstrip("/") or "/"
        query = parse_qs(parsed.query)
        if path == "/" or path == "/dashboard":
            self.write_html(dashboard_html())
            return
        if path == "/health":
            self.write_json(liveness())
            return
        if path == "/ready":
            payload = readiness()
            self.write_json(payload, status_code=200 if payload.get("ok") else 503)
            return
        if not self.authed() and not self.public_loopback_metrics_read(path):
            self.write_json({"ok": False, "error": "unauthorized"}, status_code=401)
            return
        if self.authed() and (not has_scope(self.auth_claims(), "read") or not self.rate_allowed()):
            self.write_json({"ok":False,"error":"forbidden_or_rate_limited"},status_code=403 if has_scope(self.auth_claims(),"read") is False else 429);return
        if path.startswith("/v1/admin/cards/") and not self.admin_access_allowed():
            self.write_json({"ok":False,"error":"admin_authorization_required"},status_code=403)
            return
        if path == "/capabilities":
            self.write_json(capabilities())
        elif path == "/v1/readiness":
            payload = readiness()
            self.write_json(payload, status_code=200 if payload.get("ok") else 503)
        elif path == "/v1/sync/status":
            self.write_json(status())
        elif path == "/v1/cards/subscriptions/snapshot":
            try:
                sid=query.get("subscriber_id", [""])[0]
                if not subscriber_allowed(self.auth_claims(),sid):self.write_json({'ok':False,'error':'subscriber_identity_mismatch'},status_code=403);return
                self.write_json(self.authorize_subscription_payload(card_subscription_snapshot(sid, int(query.get("limit", ["100"])[0]), query.get("cursor", [""])[0])))
            except SubscriptionError as exc:
                self.write_json({"ok":False,"error":exc.code,"message":str(exc),**exc.detail},status_code=exc.status)
        elif path == "/v1/cards/subscriptions/deltas":
            try:
                sid=query.get("subscriber_id", [""])[0]
                if not subscriber_allowed(self.auth_claims(),sid):self.write_json({'ok':False,'error':'subscriber_identity_mismatch'},status_code=403);return
                payload=card_subscription_deltas(sid,int(query.get("after",["0"])[0]),int(query.get("limit",["100"])[0]))
                self.write_json(self.authorize_subscription_payload(payload))
            except SubscriptionError as exc:
                self.write_json({"ok":False,"error":exc.code,"message":str(exc),**exc.detail},status_code=exc.status)
        elif path == "/v1/cards/subscriptions/status":
            sid=query.get("subscriber_id", [""])[0]
            if not subscriber_allowed(self.auth_claims(),sid):self.write_json({'ok':False,'error':'subscriber_identity_mismatch'},status_code=403);return
            self.write_json(card_subscription_status(sid))
        elif path == "/v1/cards/subscriptions/repair":
            try:
                sid=query.get("subscriber_id", [""])[0]
                if not subscriber_allowed(self.auth_claims(),sid):self.write_json({'ok':False,'error':'subscriber_identity_mismatch'},status_code=403);return
                payload=repair_card_subscription_range(sid,int(query.get("start",["1"])[0]),int(query.get("end",["1"])[0]))
                self.write_json(self.authorize_subscription_payload(payload))
            except SubscriptionError as exc:
                self.write_json({"ok":False,"error":exc.code,"message":str(exc),**exc.detail},status_code=exc.status)
        elif path == "/v1/cards/observability":
            self.write_json(card_observability_status())
        elif path in {"/v1/cards", "/v1/cards/search"}:
            try:
                filters = {
                    "ids": query.get("ids", [""])[0], "types": query.get("types", [""])[0],
                    "sources": query.get("sources", [""])[0], "owners": query.get("owners", [""])[0],
                    "actors": query.get("actors", [""])[0], "statuses": query.get("statuses", [""])[0],
                    "tags": query.get("tags", [""])[0], "updated_from": query.get("updated_from", [""])[0],
                    "updated_to": query.get("updated_to", [""])[0], "parent_id": query.get("parent_id", [""])[0],
                    "ancestor_id": query.get("ancestor_id", [""])[0],
                }
                self.write_json(self.authorize_card_search(search_cards_authoritative(query.get("q", [""])[0], filters, query.get("sort", ["-updated_at,card_id"])[0], int(query.get("limit", ["25"])[0]), query.get("cursor", [""])[0], authorization=self.card_search_authorization())))
            except (ValueError, CardLedgerError) as exc:
                self.write_json({"ok":False,"error":"invalid_card_query","message":str(exc)},status_code=400)
        elif path.startswith("/v1/cards/") and path.endswith("/history"):
            try:
                card_id=unquote(path[len("/v1/cards/"):-len("/history")])
                if not self.card_id_allowed(card_id):self.write_json({'ok':False,'error':'card_visibility_forbidden'},status_code=403);return
                self.write_json(card_history(card_id,int(query.get('limit',['100'])[0]),query.get('cursor',[''])[0],query.get('event_id',[''])[0],query.get('at',[''])[0]))
            except (CardLedgerError,ValueError) as exc:self.write_json({'ok':False,'error':'history_query_error','message':str(exc)},status_code=400)
        elif path.startswith("/v1/cards/") and path.endswith("/revisions"):
            try:
                card_id=unquote(path[len("/v1/cards/"):-len("/revisions")])
                if not self.card_id_allowed(card_id):self.write_json({'ok':False,'error':'card_visibility_forbidden'},status_code=403);return
                self.write_json(card_history(card_id,int(query.get('limit',['100'])[0]),query.get('cursor',[''])[0],query.get('event_id',[''])[0],query.get('at',[''])[0]))
            except (CardLedgerError,ValueError) as exc:self.write_json({'ok':False,'error':'revision_query_error','message':str(exc)},status_code=400)
        elif path.startswith("/v1/cards/") and path.endswith("/comments"):
            try:
                card_id=unquote(path[len("/v1/cards/"):-len("/comments")])
                if not self.card_id_allowed(card_id):self.write_json({'ok':False,'error':'card_visibility_forbidden'},status_code=403);return
                self.write_json(card_comments(card_id,int(query.get('limit',['100'])[0]),query.get('cursor',[''])[0],query.get('event_id',[''])[0],query.get('at',[''])[0]))
            except (CardLedgerError,ValueError) as exc:self.write_json({'ok':False,'error':'comments_query_error','message':str(exc)},status_code=400)
        elif path.startswith("/v1/cards/") and path.endswith("/as-of"):
            try:
                card_id=unquote(path[len("/v1/cards/"):-len("/as-of")])
                if not self.card_id_allowed(card_id):self.write_json({'ok':False,'error':'card_visibility_forbidden'},status_code=403);return
                self.write_json(card_as_of(card_id,query.get('event_id',[''])[0],query.get('at',[''])[0]))
            except (CardLedgerError,ValueError) as exc:self.write_json({'ok':False,'error':'temporal_query_error','message':str(exc)},status_code=400)
        elif path.startswith("/v1/cards/") and path.endswith("/lineage"):
            try:
                card_id=unquote(path[len("/v1/cards/"):-len("/lineage")])
                if not self.card_id_allowed(card_id):self.write_json({'ok':False,'error':'card_visibility_forbidden'},status_code=403);return
                self.write_json(card_lineage(card_id,query.get('event_id',[''])[0],query.get('at',[''])[0],query.get('include_inactive',['false'])[0].lower() in {'1','true','yes'}))
            except (CardLedgerError,ValueError) as exc:self.write_json({'ok':False,'error':'lineage_query_error','message':str(exc)},status_code=400)
        elif path.startswith("/v1/cards/"):
            try:
                result=get_universal_card(unquote(path[len("/v1/cards/"):]))
                if not self.card_allowed(result.get('card') or {}):self.write_json({'ok':False,'error':'card_visibility_forbidden'},status_code=403);return
                self.write_json(result)
            except CardLedgerError as exc:
                self.write_json({"ok":False,"error":"card_not_found","message":str(exc)},status_code=404)
        elif path == "/v1/search":
            types = [t for raw in query.get("types", []) for t in raw.split(",") if t]
            self.write_json(search(query.get("q", [""])[0], types=types, limit=int(query.get("limit", ["20"])[0])))
        elif path == "/v1/lineage/candidates":
            types = [t for raw in query.get("types", []) for t in raw.split(",") if t]
            self.write_json(lineage_candidates(query.get("q", [""])[0], types=types, limit=int(query.get("limit", ["20"])[0])))
        elif path == "/v1/content/candidates":
            types = [t for raw in query.get("types", []) for t in raw.split(",") if t]
            source_systems = [t for raw in query.get("source_systems", []) + query.get("sources", []) for t in raw.split(",") if t]
            self.write_json(
                content_candidates(
                    query.get("q", [""])[0],
                    types=types,
                    source_systems=source_systems,
                    limit=int(query.get("limit", ["20"])[0]),
                )
            )
        elif path == "/v1/metrics/catalog":
            self.write_json(metrics_catalog(query))
        elif path == "/v1/metrics/query":
            self.write_json(metrics_query(query))
        elif path == "/v1/metrics/summary":
            self.write_json(metrics_summary(query))
        elif path == "/v1/metrics/sources":
            self.write_json(metrics_sources(query, allow_private_refs=self.private_access_allowed()))
        elif path == "/v1/metrics/freshness":
            self.write_json(metrics_freshness(query))
        elif path == "/v1/metrics/live":
            self.write_json(productivity_metrics_live(count=int(query.get("count", ["50"])[0])))
        elif path == "/v1/metrics/search":
            self.write_json(productivity_metric_search(query.get("q", [""])[0], limit=int(query.get("limit", ["20"])[0])))
        elif path == "/v1/metrics/shapes":
            self.write_json(productivity_metric_shapes(
                issues_only=query.get("issues_only", ["false"])[0].lower() in {"1", "true", "yes"},
                limit=int(query.get("limit", ["200"])[0]),
            ))
        elif path == "/v1/metrics/bundle":
            self.write_json(metrics_bundle(query))
        elif path == "/v1/metrics/cards":
            self.write_json(metrics_definition_cards(query))
        elif path == "/v1/metrics/health":
            self.write_json(metrics_health(query))
        elif path == "/v1/metrics/exports/dashboard-data.json":
            self.write_json(metrics_export_json(query))
        elif path == "/v1/metrics/exports/consolidated_metrics.csv":
            result = metrics_export_csv(query)
            if not result.get("ok"):
                self.write_json(result, status_code=500)
            else:
                self.write_text(result["csv"], content_type="text/csv; charset=utf-8")
        elif path.startswith("/v1/entities/"):
            entity_id = path.split("/", 3)[-1]
            projection = load_projection()
            found = next((e for e in projection.get("entities", []) if e.get("id") == entity_id), None)
            self.write_json({"ok": bool(found), "entity": found})
        elif path.startswith("/v1/avatars/") and path.endswith("/attach-pack"):
            ref = path.split("/")[3]
            self.write_json(attach_pack("avatar", ref))
        elif path.startswith("/v1/scenes/") and path.endswith("/attach-pack"):
            ref = path.split("/")[3]
            self.write_json(attach_pack("scene", ref))
        elif path == "/v1/postgres/status":
            self.write_json(service_status("postgres"))
        elif path == "/v1/elasticsearch/status":
            self.write_json(service_status("elasticsearch"))
        elif path == "/v1/redis/status":
            self.write_json(service_status("redis"))
        elif path == "/v1/admin/cards/sync":
            self.write_json(card_admin_sync_status())
        elif path == "/v1/admin/telemetry":
            self.write_json(collect_telemetry())
        else:
            self.write_json({"ok": False, "error": "not_found", "path": path}, status_code=404)

    def do_POST(self) -> None:  # noqa: N802
        self._hapa_request_started = time.perf_counter()
        parsed = urlparse(self.path)
        path = parsed.path.rstrip("/") or "/"
        if not self.authed():
            self.write_json({"ok": False, "error": "unauthorized"}, status_code=401)
            return
        if not self.rate_allowed():self.write_json({"ok":False,"error":"rate_limited"},status_code=429);return
        try:length=int(self.headers.get("Content-Length") or "0")
        except ValueError:self.write_json({"ok":False,"error":"invalid_content_length"},status_code=400);return
        if length>settings.MAX_REQUEST_BYTES:self.write_json({"ok":False,"error":"request_too_large","max_bytes":settings.MAX_REQUEST_BYTES},status_code=413);return
        body = self.read_body()
        if path.startswith("/v1/admin/cards/") and not self.admin_access_allowed():
            self.write_json({"ok":False,"error":"admin_authorization_required"},status_code=403)
            return
        mutation_operation = None
        mutation_card_id = ""
        if path == "/v1/cards": mutation_operation = "create"
        elif path.startswith("/v1/cards/") and path.endswith("/revisions"): mutation_operation="revise"; mutation_card_id=unquote(path[len("/v1/cards/"):-len("/revisions")])
        elif path.startswith("/v1/cards/") and path.endswith("/tombstone"): mutation_operation="tombstone"; mutation_card_id=unquote(path[len("/v1/cards/"):-len("/tombstone")])
        elif path.startswith("/v1/cards/") and path.endswith("/restore"): mutation_operation="restore"; mutation_card_id=unquote(path[len("/v1/cards/"):-len("/restore")])
        elif path.startswith("/v1/cards/") and path.endswith("/comments"):
            comment_operation=str(body.get('operation') or 'append')
            mutation_operation={'append':'comment_append','edit':'comment_edit','moderate':'comment_moderate','react':'comment_react'}.get(comment_operation,'unsupported_comment_operation')
            mutation_card_id=unquote(path[len("/v1/cards/"):-len("/comments")])
        elif path.startswith("/v1/cards/") and path.endswith("/relationships"):
            mutation_operation='relationship';mutation_card_id=unquote(path[len("/v1/cards/"):-len("/relationships")])
        if path == "/v1/admin/cards/repair":
            try:self.write_json(card_admin_repair(body))
            except CardAdminError as exc:self.write_json({'ok':False,'error':exc.code,'message':str(exc)},status_code=exc.status)
        elif mutation_operation:
            if not has_scope(self.auth_claims(),"write"):self.write_json({"ok":False,"error":"write_scope_required"},status_code=403);return
            if not actor_allowed(self.auth_claims(),str((body.get("actor") or {}).get("id") or "")):self.write_json({"ok":False,"error":"actor_identity_mismatch"},status_code=403);return
            if mutation_operation!='create' and mutation_card_id and not self.card_id_allowed(mutation_card_id):self.write_json({"ok":False,"error":"card_visibility_forbidden"},status_code=403);return
            try:
                result=mutate_card(mutation_operation,body,card_id=mutation_card_id,authenticated_origins=authorized_origins(self.auth_claims(),self.headers.get("X-Hapa-Origin-Node", "")))
                self.write_json({k:v for k,v in result.items() if k!='http_status'},status_code=int(result.get('http_status') or 500))
            except CardMutationError as exc:
                self.write_json({'ok':False,'error':exc.code,'message':str(exc),**exc.detail},status_code=exc.status)
        elif path == "/v1/cards/events":
            if not has_scope(self.auth_claims(),"write"):self.write_json({"ok":False,"error":"write_scope_required"},status_code=403);return
            event=body.get("event",body)
            if not actor_allowed(self.auth_claims(),str((event.get("actor") or {}).get("id") or "")):self.write_json({"ok":False,"error":"actor_identity_mismatch"},status_code=403);return
            result = append_ingress_event(
                event,
                authenticated_origins=authorized_origins(self.auth_claims(),self.headers.get("X-Hapa-Origin-Node", "")),
            )
            self.write_json({key: value for key, value in result.items() if key != "http_status"}, status_code=int(result.get("http_status") or 500))
        elif path == "/v1/cards/events/batch":
            if not has_scope(self.auth_claims(),"write"):self.write_json({"ok":False,"error":"write_scope_required"},status_code=403);return
            if any(not actor_allowed(self.auth_claims(),str((event.get("actor") or {}).get("id") or "")) for event in (body.get("events") or [])):self.write_json({"ok":False,"error":"actor_identity_mismatch"},status_code=403);return
            result = append_ingress_batch(
                body.get("events"),
                authenticated_origins=authorized_origins(self.auth_claims(),self.headers.get("X-Hapa-Origin-Node", "")),
            )
            self.write_json({key: value for key, value in result.items() if key != "http_status"}, status_code=int(result.get("http_status") or 500))
        elif path == "/v1/cards/subscriptions/register":
            if not has_scope(self.auth_claims(),"subscribe"):self.write_json({"ok":False,"error":"subscribe_scope_required"},status_code=403);return
            if not subscriber_allowed(self.auth_claims(),str(body.get('subscriber_id') or '')):self.write_json({"ok":False,"error":"subscriber_identity_mismatch"},status_code=403);return
            try:
                self.write_json(register_card_subscription(str(body.get("subscriber_id") or ""),int(body.get("max_batch") or 100),int(body.get("backpressure_threshold") or 5000),body.get("config") or {}))
            except SubscriptionError as exc:
                self.write_json({"ok":False,"error":exc.code,"message":str(exc),**exc.detail},status_code=exc.status)
        elif path == "/v1/cards/subscriptions/ack":
            if not has_scope(self.auth_claims(),"subscribe"):self.write_json({"ok":False,"error":"subscribe_scope_required"},status_code=403);return
            if not subscriber_allowed(self.auth_claims(),str(body.get('subscriber_id') or '')):self.write_json({"ok":False,"error":"subscriber_identity_mismatch"},status_code=403);return
            try:
                self.write_json(acknowledge_card_subscription(str(body.get("subscriber_id") or ""),int(body.get("cursor") or 0),str(body.get("event_id") or "")))
            except SubscriptionError as exc:
                self.write_json({"ok":False,"error":exc.code,"message":str(exc),**exc.detail},status_code=exc.status)
        elif path == "/v1/sync/run":
            self.write_json(sync(dry_run=bool(body.get("dryRun") or body.get("dry_run"))))
        elif path == "/v1/lineage/candidates/batch":
            requests = body.get("requests", [])
            default_types = body.get("types") or []
            if isinstance(default_types, str):
                default_types = [t for t in default_types.split(",") if t]
            self.write_json(lineage_candidates_batch(requests, default_types=default_types, default_limit=int(body.get("limit") or 5)))
        elif path == "/v1/content/candidates/batch":
            requests = body.get("requests", [])
            default_types = body.get("types") or []
            default_sources = body.get("source_systems") or body.get("sources") or []
            if isinstance(default_types, str):
                default_types = [t for t in default_types.split(",") if t]
            if isinstance(default_sources, str):
                default_sources = [t for t in default_sources.split(",") if t]
            self.write_json(
                content_candidates_batch(
                    requests,
                    default_types=default_types,
                    default_source_systems=default_sources,
                    default_limit=int(body.get("limit") or 5),
                )
            )
        elif path == "/v1/metrics/query":
            self.write_json(metrics_query(body))
        elif path == "/v1/metrics/summary":
            self.write_json(metrics_summary(body))
        elif path == "/v1/metrics/freshness":
            self.write_json(metrics_freshness(body))
        elif path == "/v1/metrics/bundle":
            self.write_json(metrics_bundle(body))
        elif path == "/v1/preload":
            self.write_json({"ok": True, "job": record_preload(body)})
        else:
            self.write_json({"ok": False, "error": "not_found", "path": path}, status_code=404)

    def authed(self) -> bool:
        return bool(self.auth_claims().get("authenticated"))

    def auth_claims(self) -> dict:
        cached=getattr(self,"_hapa_auth_claims",None)
        if cached is None:
            cached=authenticate(self.headers.get("Authorization", ""));self._hapa_auth_claims=cached
        return cached

    def rate_allowed(self) -> bool:
        claims=self.auth_claims();key=f"{claims.get('identity_id')}:{self.client_address[0] if self.client_address else ''}"
        return CARD_RATE_LIMITER.allow(key,settings.RATE_LIMIT_PER_MINUTE)

    def card_allowed(self,card:dict)->bool:
        visibility=str(card.get('visibility') or 'fleet');source=str(card.get('source') or '')
        claims=self.auth_claims();origins=set(claims.get('origins') or []);relay='relay' in claims.get('scopes',[]) and '*' in origins
        if has_scope(claims,'read_all_cards'):return True
        if visibility in {'public','fleet'}:return True
        if visibility=='private':return (relay or source in origins) and has_scope(claims,'private')
        if visibility=='node':return relay or source in origins
        if visibility=='organization':return relay or has_scope(claims,'organization')
        return False

    def card_search_authorization(self)->dict:
        claims=self.auth_claims()
        return {
            'read_all':has_scope(claims,'read_all_cards'),
            'origins':list(claims.get('origins') or []),
            'private':has_scope(claims,'private'),
            'organization':has_scope(claims,'organization'),
        }

    def card_id_allowed(self,card_id:str)->bool:
        try:return self.card_allowed(get_universal_card(card_id).get('card') or {})
        except Exception:return False

    def authorize_card_search(self,result:dict)->dict:
        original=list(result.get('items') or []);items=[item for item in original if self.card_allowed(item)]
        if len(items)==len(original):return result
        facets={key:{} for key in ('status','source','card_type','tags')}
        for item in items:
            for key,field in [('status','status'),('source','source'),('card_type','card_type')]:
                value=str(item.get(field) or '');facets[key][value]=facets[key].get(value,0)+1
            for tag in item.get('tags') or []:facets['tags'][str(tag)]=facets['tags'].get(str(tag),0)+1
        return{**result,'items':items,'count':len(items),'total':len(items),'facets':facets,'next_cursor':None,'authorization_filtered':True}

    def authorize_subscription_payload(self,result:dict)->dict:
        items=[]
        for item in result.get('items') or []:
            if result.get('kind')=='snapshot':
                allowed=self.card_allowed({'visibility':(item.get('card') or {}).get('visibility','fleet'),'source':item.get('origin_node','')})
                items.append(item if allowed else {**item,'title':'[private Card]','summary':'','card':{'redacted':True}})
                continue
            event=item.get('event') or {};origin=(event.get('origin') or {}).get('node','');visibility=event.get('visibility','fleet')
            if self.card_allowed({'visibility':visibility,'source':origin}):items.append(item);continue
            redacted={key:event.get(key) for key in ('schema','event_id','event_type','card_id','origin','causality','actor','revision','digests','occurred_at','received_at','visibility')}
            redacted['payload']={'redacted':True};items.append({**item,'event':redacted,'redacted':True})
        return{**result,'items':items,'privacy_filtered':any(x.get('redacted') or (x.get('card') or {}).get('redacted') for x in items)}

    def public_loopback_metrics_read(self, path: str) -> bool:
        client_host = str(self.client_address[0] if self.client_address else "")
        return path in PUBLIC_LOOPBACK_METRICS_GET_PATHS and client_host in {"127.0.0.1", "::1", "::ffff:127.0.0.1"}

    def private_access_allowed(self) -> bool:
        """Require configured bearer auth plus an explicit header for private refs."""
        requested = self.headers.get("X-Hapa-Private-Access", "").strip().lower()
        return self.authed() and has_scope(self.auth_claims(),"private") and requested in {"1", "true", "yes", "on"}

    def admin_access_allowed(self) -> bool:
        requested = self.headers.get("X-Hapa-Admin", "").strip().lower()
        return self.authed() and has_scope(self.auth_claims(),"admin") and requested in {"1", "true", "yes", "on"}

    def read_body(self) -> dict:
        length = int(self.headers.get("Content-Length") or "0")
        if not length:
            return {}
        try:
            return json.loads(self.rfile.read(length).decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            return {}

    def write_json(self, payload: dict, *, status_code: int = 200) -> None:
        if not getattr(self, "_hapa_observation_recorded", False):
            try:
                path = urlparse(self.path).path.rstrip("/") or "/"
                started = getattr(self, "_hapa_request_started", time.perf_counter())
                observe_card_request(self.command, path, (time.perf_counter() - started) * 1000, status_code, payload)
                self._hapa_observation_recorded = True
            except Exception:
                pass
        body = json.dumps(payload, indent=2).encode("utf-8")
        self.send_response(status_code)
        self.send_header("Content-Type", "application/json")
        self.write_cors_headers()
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def write_html(self, html: str, *, status_code: int = 200) -> None:
        body = html.encode("utf-8")
        self.send_response(status_code)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.write_cors_headers()
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def write_text(self, text: str, *, content_type: str = "text/plain; charset=utf-8", status_code: int = 200) -> None:
        body = text.encode("utf-8")
        self.send_response(status_code)
        self.send_header("Content-Type", content_type)
        self.write_cors_headers()
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def write_cors_headers(self, origin: str | None = None) -> None:
        request_origin = origin if origin is not None else self.headers.get("Origin", "")
        if request_origin in settings.ALLOWED_ORIGINS:
            self.send_header("Access-Control-Allow-Origin", request_origin)
            self.send_header("Vary", "Origin")

    def log_message(self, fmt: str, *args):  # type: ignore[override]
        return


def serve(host: str = settings.HOST, port: int = settings.PORT) -> None:
    if host not in {"127.0.0.1","::1","localhost"} and not settings.ALLOW_REMOTE:
        raise RuntimeError("remote binding denied; set HAPA_OVERWIND_ALLOW_REMOTE=1 only after network/TLS review")
    httpd = ThreadingHTTPServer((host, port), Handler)
    print(json.dumps({"ok": True, "node": "hapa-overwind-node", "url": f"http://{host}:{port}"}))
    httpd.serve_forever()
