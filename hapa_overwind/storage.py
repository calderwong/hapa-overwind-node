from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any, Dict, List, Optional

from . import settings
from .adapters import collect_all, now_iso, stable_id

REDIS_CLI = "/opt/homebrew/bin/redis-cli"

# Process-local cache of the dev projection, keyed by (path, mtime, size).
# The 700MB projection.json previously re-read from disk on every request.
_projection_cache: Dict[str, Any] = {"key": None, "data": None}


def empty_projection() -> Dict[str, Any]:
    return {
        "schemaVersion": "hapa.overwind.projection.dev.v1",
        "updated_at": "",
        "sync_runs": [],
        "sources": [],
        "entities": [],
        "edges": [],
        "media": [],
        "outbox": [],
    }


def load_projection(path: Path = settings.PROJECTION_PATH) -> Dict[str, Any]:
    try:
        stat = path.stat()
        cache_key = (str(path), stat.st_mtime_ns, stat.st_size)
        if _projection_cache["key"] == cache_key and _projection_cache["data"] is not None:
            return _projection_cache["data"]
        data = json.loads(path.read_text(encoding="utf-8"))
        _projection_cache["key"] = cache_key
        _projection_cache["data"] = data
        return data
    except (OSError, json.JSONDecodeError):
        return empty_projection()


def save_projection(projection: Dict[str, Any], path: Path = settings.PROJECTION_PATH) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(projection, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    # Invalidate the process cache so the next load sees fresh data.
    if _projection_cache["key"] is not None and _projection_cache["key"][0] == str(path):
        _projection_cache["key"] = None
        _projection_cache["data"] = None


def sync(*, dry_run: bool = False) -> Dict[str, Any]:
    collected = collect_all()
    run_id = stable_id("sync", collected.get("generated_at"), collected.get("summary"))
    report = {
        "ok": True,
        "run_id": run_id,
        "dry_run": dry_run,
        "generated_at": collected["generated_at"],
        "summary": collected["summary"],
        "projection_path": str(settings.PROJECTION_PATH),
    }
    if dry_run:
        return report
    previous = load_projection()
    previous_entity_ids = {item.get("id") for item in previous.get("entities", [])}
    previous_edge_ids = {item.get("id") for item in previous.get("edges", [])}
    previous_media_ids = {item.get("id") for item in previous.get("media", [])}
    outbox = []
    for item in collected["entities"]:
        outbox.append({"type": "entity_upsert" if item["id"] in previous_entity_ids else "entity_create", "entity_id": item["id"], "payload": item, "created_at": now_iso()})
    for item in collected["edges"]:
        outbox.append({"type": "edge_upsert" if item["id"] in previous_edge_ids else "edge_create", "edge_id": item["id"], "payload": item, "created_at": now_iso()})
    for item in collected["media"]:
        outbox.append({"type": "media_upsert" if item["id"] in previous_media_ids else "media_create", "media_id": item["id"], "payload": item, "created_at": now_iso()})
    projection = empty_projection()
    projection.update({
        "updated_at": now_iso(),
        "sync_runs": (previous.get("sync_runs", [])[-19:] + [report]),
        "sources": collected["sources"],
        "entities": collected["entities"],
        "edges": collected["edges"],
        "media": collected["media"],
        "outbox": (previous.get("outbox", [])[-5000:] + outbox)[-10000:],
    })
    save_projection(projection)
    report["outbox_events"] = len(outbox)
    return report


def status() -> Dict[str, Any]:
    projection = load_projection()
    return {
        "ok": bool(projection.get("updated_at")),
        "projection_path": str(settings.PROJECTION_PATH),
        "updated_at": projection.get("updated_at", ""),
        "counts": {key: len(projection.get(key, [])) for key in ["sources", "entities", "edges", "media", "outbox"]},
        "last_sync": (projection.get("sync_runs") or [None])[-1],
    }


def search(query: str, *, types: List[str] | None = None, limit: int = 20) -> Dict[str, Any]:
    projection = load_projection()
    terms = [t.lower() for t in query.split() if t.strip()]
    type_set = {t for t in (types or []) if t}
    hits = []
    for item in projection.get("entities", []):
        if type_set and item.get("entity_type") not in type_set:
            continue
        haystack = " ".join(str(item.get(k, "")) for k in ["id", "entity_type", "title", "summary", "search_text"]).lower()
        score = sum(1 for term in terms if term in haystack)
        if not terms or score:
            hits.append({"id": item["id"], "type": item.get("entity_type"), "title": item.get("title"), "summary": item.get("summary", "")[:240], "score": score, "source_id": item.get("source_id"), "provenance": item.get("provenance", {})})
    hits.sort(key=lambda h: (-h["score"], h["title"] or ""))
    return {"ok": True, "query": query, "search_backend": "dev-json-projection", "hits": hits[:limit], "total": len(hits)}


def find_entity(ref: str, entity_type: str = "") -> Dict[str, Any] | None:
    projection = load_projection()
    ref_lower = ref.lower()
    for item in projection.get("entities", []):
        if entity_type and item.get("entity_type") != entity_type:
            continue
        if item.get("id") == ref or item.get("source_local_id") == ref or str(item.get("title", "")).lower() == ref_lower:
            return item
    for item in projection.get("entities", []):
        if entity_type and item.get("entity_type") != entity_type:
            continue
        if ref_lower in str(item.get("title", "")).lower() or ref_lower in str(item.get("source_local_id", "")).lower():
            return item
    return None


def attach_pack(entity_type: str, ref: str, *, preload: bool = False) -> Dict[str, Any]:
    # amp-112: Redis-first hot path. A cached pack answers without touching
    # the 700MB dev projection on disk.
    cache_key = f"overwind:attach-pack:{entity_type}:{ref}"
    if not preload:
        cached = _redis_get_json(cache_key)
        if cached is not None and cached.get("ok"):
            cached = dict(cached)
            cached["cache_state"] = "hot"
            return cached

    projection = load_projection()
    ent = find_entity(ref, entity_type)
    if not ent:
        return {"ok": False, "error": f"{entity_type} not found", "ref": ref, "source": "dev-json-projection"}
    media_ids = set()
    edge_types = {"avatar": "avatar_has_media", "scene": "scene_has_media"}
    for e in projection.get("edges", []):
        if e.get("from_entity_id") == ent["id"] and e.get("edge_type") == edge_types.get(entity_type):
            media_ids.add(e.get("to_entity_id"))
    media_entities = [m for m in projection.get("entities", []) if m.get("id") in media_ids]
    media_assets = [m for m in projection.get("media", []) if m.get("entity_id") == ent["id"] or m.get("id") in media_ids]
    pack = {
        "ok": True,
        "source": "dev-json-projection",
        "cache_state": "hot" if preload else "warm",
        "entity": {k: ent.get(k) for k in ["id", "entity_type", "source_local_id", "title", "summary", "source_id", "provenance"]},
        "mediaEntities": media_entities[:200],
        "mediaAssets": media_assets[:200],
        "counts": {"mediaEntities": len(media_entities), "mediaAssets": len(media_assets)},
        "provenance": {"projection_path": str(settings.PROJECTION_PATH), "cache_authority": "redis hot cache, projection origin"},
    }
    # amp-112: always seed the Redis hot key (24h TTL) so subsequent reads
    # never pay the projection cost again.
    _redis_set_json(cache_key, pack, ttl_seconds=86400)
    if preload:
        record_preload({"avatarIds": [ref] if entity_type == "avatar" else [], "sceneIds": [ref] if entity_type == "scene" else [], "resolvedEntityId": ent["id"], "packCounts": pack["counts"]})
    return pack


def _redis_get_json(key: str) -> Optional[Dict[str, Any]]:
    try:
        proc = subprocess.run([REDIS_CLI, "GET", key], text=True, capture_output=True, check=False, timeout=5)
        if proc.returncode != 0 or not proc.stdout.strip():
            return None
        parsed = json.loads(proc.stdout)
        if isinstance(parsed, str):
            parsed = json.loads(parsed)
        return parsed if isinstance(parsed, dict) else None
    except (OSError, ValueError, subprocess.SubprocessError):
        return None


def _redis_set_json(key: str, payload: Dict[str, Any], *, ttl_seconds: int = 86400) -> bool:
    try:
        proc = subprocess.run(
            [REDIS_CLI, "SET", key, json.dumps(payload, separators=(",", ":")), "EX", str(ttl_seconds)],
            text=True, capture_output=True, check=False, timeout=5,
        )
        return proc.returncode == 0 and "OK" in (proc.stdout or "")
    except (OSError, subprocess.SubprocessError):
        return False


def load_preloads() -> List[Dict[str, Any]]:
    try:
        return json.loads(settings.PRELOAD_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return []


def save_preloads(rows: List[Dict[str, Any]]) -> None:
    settings.PRELOAD_PATH.parent.mkdir(parents=True, exist_ok=True)
    settings.PRELOAD_PATH.write_text(json.dumps(rows[-200:], indent=2) + "\n", encoding="utf-8")


def record_preload(payload: Dict[str, Any]) -> Dict[str, Any]:
    rows = load_preloads()
    job = {"id": stable_id("preload", now_iso(), payload), "created_at": now_iso(), "status": "completed", "cache_backend": "dev-file-record", "payload": payload}
    rows.append(job)
    save_preloads(rows)
    return job
