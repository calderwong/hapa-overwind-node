from __future__ import annotations

import json
import os
import platform
import re
import shutil
import socket
import subprocess
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List
from urllib.request import urlopen

PG_BIN = "/opt/homebrew/opt/postgresql@16/bin/psql"
REDIS_CLI = "/opt/homebrew/bin/redis-cli"
OVERWATCH_ROOT = Path("/Users/calderwong/Documents/Codex/2026-05-27/can-you-generate-me-some-concept/hapa-overwatch-kanban")
OVERWIND_PROJECTION = Path.home() / ".hapa-overwind/projection.json"


def _now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _run(args: List[str], timeout: int = 5) -> tuple[int, str]:
    try:
        proc = subprocess.run(args, text=True, capture_output=True, timeout=timeout, check=False)
        return proc.returncode, (proc.stdout or proc.stderr).strip()
    except Exception as exc:  # noqa: BLE001
        return 999, str(exc)


def _json_file(path: Path) -> Dict[str, Any]:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return {}


def _bytes(n: int) -> Dict[str, Any]:
    units = ["B", "KB", "MB", "GB", "TB"]
    value = float(n or 0)
    unit = units[0]
    for unit in units:
        if abs(value) < 1024 or unit == units[-1]:
            break
        value /= 1024
    return {"bytes": int(n or 0), "human": f"{value:.1f} {unit}"}


def cpu_memory() -> Dict[str, Any]:
    logical = os.cpu_count() or 0
    code, mem_raw = _run(["sysctl", "-n", "hw.memsize"])
    total_mem = int(mem_raw) if code == 0 and mem_raw.isdigit() else 0
    vm_code, vm = _run(["vm_stat"])
    pages = {}
    page_size = 4096
    if vm_code == 0:
        first = vm.splitlines()[0] if vm.splitlines() else ""
        m = re.search(r"page size of (\d+) bytes", first)
        if m:
            page_size = int(m.group(1))
        for line in vm.splitlines()[1:]:
            if ":" not in line:
                continue
            key, val = line.split(":", 1)
            digits = re.sub(r"[^0-9]", "", val)
            if digits:
                pages[key.strip()] = int(digits)
    free_pages = pages.get("Pages free", 0) + pages.get("Pages inactive", 0) + pages.get("Pages speculative", 0)
    free = free_pages * page_size
    used = max(0, total_mem - free) if total_mem else 0
    top_code, top = _run(["/usr/bin/top", "-l", "1", "-n", "0", "-s", "0"], timeout=8)
    cpu_line = next((line for line in top.splitlines() if "CPU usage" in line), "") if top_code == 0 else ""
    cpu = {"line": cpu_line, "user_pct": None, "system_pct": None, "idle_pct": None}
    m = re.search(r"([\d.]+)% user, ([\d.]+)% sys, ([\d.]+)% idle", cpu_line)
    if m:
        cpu.update({"user_pct": float(m.group(1)), "system_pct": float(m.group(2)), "idle_pct": float(m.group(3))})
    return {
        "host": socket.gethostname(),
        "platform": platform.platform(),
        "cores": {"logical": logical},
        "load_average": os.getloadavg() if hasattr(os, "getloadavg") else [],
        "cpu": cpu,
        "memory": {"total": _bytes(total_mem), "used": _bytes(used), "free_estimate": _bytes(free), "vm_pages": pages},
    }


def gpu() -> Dict[str, Any]:
    code, out = _run(["system_profiler", "SPDisplaysDataType", "-json"], timeout=15)
    if code != 0:
        return {"ok": False, "error": out, "utilization": "unavailable_without_powermetrics"}
    try:
        data = json.loads(out)
    except json.JSONDecodeError:
        return {"ok": False, "error": "invalid system_profiler json", "utilization": "unavailable_without_powermetrics"}
    displays = data.get("SPDisplaysDataType") or []
    devices = []
    for item in displays:
        devices.append({
            "name": item.get("sppci_model") or item.get("_name") or "GPU",
            "vendor": item.get("spdisplays_vendor"),
            "vram": item.get("spdisplays_vram"),
            "metal": item.get("spdisplays_metal"),
        })
    return {"ok": True, "devices": devices, "utilization": "unavailable_without_sudo_powermetrics"}


def storage(paths: List[str] | None = None) -> Dict[str, Any]:
    paths = paths or ["/", "/opt/homebrew", str(Path.home()), "/Users/calderwong/Desktop"]
    out = []
    seen = set()
    for raw in paths:
        path = Path(raw)
        try:
            usage = shutil.disk_usage(path)
        except OSError:
            continue
        key = str(path.resolve()) if path.exists() else str(path)
        if key in seen:
            continue
        seen.add(key)
        out.append({"path": str(path), "total": _bytes(usage.total), "used": _bytes(usage.used), "free": _bytes(usage.free), "used_pct": round(usage.used / usage.total * 100, 2) if usage.total else 0})
    return {"volumes": out}


def redis() -> Dict[str, Any]:
    code, ping = _run([REDIS_CLI, "ping"])
    ok = code == 0 and "PONG" in ping
    info = {}
    if ok:
        _, raw = _run([REDIS_CLI, "INFO"], timeout=8)
        section = ""
        for line in raw.splitlines():
            if not line or line.startswith("#"):
                section = line[2:] if line.startswith("# ") else section
                continue
            if ":" in line:
                k, v = line.split(":", 1)
                info[k] = v
    def scan_count(pattern: str) -> int:
        c, out = _run([REDIS_CLI, "--scan", "--pattern", pattern], timeout=15)
        return len(out.splitlines()) if c == 0 and out else 0
    summary_raw = ""
    if ok:
        _, summary_raw = _run([REDIS_CLI, "GET", "overwind:pool:hapa-music-viz:summary"])
    summary = {}
    if summary_raw:
        try:
            summary = json.loads(summary_raw)
        except json.JSONDecodeError:
            summary = {"raw": summary_raw}
    return {
        "ok": ok,
        "ping": ping,
        "memory": {k: info.get(k) for k in ["used_memory", "used_memory_human", "used_memory_peak_human", "maxmemory", "maxmemory_human", "maxmemory_policy"]},
        "io": {k: info.get(k) for k in ["total_commands_processed", "instantaneous_ops_per_sec", "total_net_input_bytes", "total_net_output_bytes"]},
        "clients": {k: info.get(k) for k in ["connected_clients", "blocked_clients", "tracking_clients"]},
        "loaded": {
            "overwind_entity_keys": scan_count("overwind:entity:*") if ok else 0,
            "avatar_attach_packs": scan_count("overwind:attach-pack:avatar:*") if ok else 0,
            "scene_attach_packs": scan_count("overwind:attach-pack:scene:*") if ok else 0,
            "music_viz_pool_summary": summary,
        },
    }


def postgres() -> Dict[str, Any]:
    ready_code, ready = _run(["/opt/homebrew/opt/postgresql@16/bin/pg_isready", "-h", "127.0.0.1", "-p", "5432", "-d", "hapa_overwind"])
    ok = ready_code == 0
    out: Dict[str, Any] = {"ok": ok, "status": ready}
    if ok:
        q = "select json_build_object('tables',(select count(*) from information_schema.tables where table_schema='public' and table_name like 'hapa_%'),'entities',(select count(*) from hapa_entities),'edges',(select count(*) from hapa_edges),'media',(select count(*) from hapa_media_assets),'outbox',(select count(*) from hapa_outbox),'database_size',pg_database_size(current_database()))::text;"
        code, raw = _run([PG_BIN, "-h", "127.0.0.1", "-p", "5432", "-d", "hapa_overwind", "-Atc", q], timeout=10)
        if code == 0 and raw:
            try:
                out["counts"] = json.loads(raw)
                out["counts"]["database_size_human"] = _bytes(int(out["counts"].get("database_size") or 0))["human"]
            except json.JSONDecodeError:
                out["counts_raw"] = raw
        stat_q = "select json_build_object('commits',sum(xact_commit),'rollbacks',sum(xact_rollback),'blocks_read',sum(blks_read),'blocks_hit',sum(blks_hit),'tuples_returned',sum(tup_returned),'tuples_fetched',sum(tup_fetched),'tuples_inserted',sum(tup_inserted),'tuples_updated',sum(tup_updated),'tuples_deleted',sum(tup_deleted))::text from pg_stat_database;"
        code, raw = _run([PG_BIN, "-h", "127.0.0.1", "-p", "5432", "-d", "hapa_overwind", "-Atc", stat_q], timeout=10)
        if code == 0 and raw:
            try:
                out["io"] = json.loads(raw)
            except json.JSONDecodeError:
                pass
    return out


def elasticsearch() -> Dict[str, Any]:
    try:
        root = json.loads(urlopen("http://127.0.0.1:9200", timeout=3).read().decode("utf-8"))
        count_entities = json.loads(urlopen("http://127.0.0.1:9200/hapa_entities_v1/_count", timeout=5).read().decode("utf-8")).get("count", 0)
        count_media = json.loads(urlopen("http://127.0.0.1:9200/hapa_media_v1/_count", timeout=5).read().decode("utf-8")).get("count", 0)
        return {"ok": True, "cluster": root.get("cluster_name"), "version": root.get("version", {}).get("number"), "counts": {"hapa_entities_v1": count_entities, "hapa_media_v1": count_media}}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": str(exc)}


def overwatch() -> Dict[str, Any]:
    projects_dir = OVERWATCH_ROOT / "config/projects"
    data_dir = OVERWATCH_ROOT / "data"
    projects = []
    if not projects_dir.is_dir():
        return {"ok": False, "error": "overwatch project dir missing"}
    for cfg_path in sorted(projects_dir.glob("*.json")):
        cfg = _json_file(cfg_path)
        pid = cfg.get("id") or cfg_path.stem
        event_path = data_dir / pid / "events.ndjson"
        event_count = 0
        task_created = 0
        blocked = 0
        try:
            for line in event_path.read_text(encoding="utf-8").splitlines():
                if not line.strip():
                    continue
                event_count += 1
                if '"task_created"' in line:
                    task_created += 1
                if '"task_blocked"' in line:
                    blocked += 1
        except OSError:
            pass
        projects.append({"id": pid, "name": cfg.get("name") or pid, "events": event_count, "task_created_events": task_created, "block_events": blocked})
    return {"ok": True, "project_count": len(projects), "projects": projects[:80]}


def projection() -> Dict[str, Any]:
    data = _json_file(OVERWIND_PROJECTION)
    return {"path": str(OVERWIND_PROJECTION), "updated_at": data.get("updated_at"), "counts": {k: len(data.get(k, [])) for k in ["sources", "entities", "edges", "media", "outbox"]}}


def collect() -> Dict[str, Any]:
    started = time.time()
    redis_state = redis()
    return {
        "ok": True,
        "schemaVersion": "hapa.overwind.telemetry.v1",
        "generatedAt": _now(),
        "durationMs": round((time.time() - started) * 1000, 2),
        "system": cpu_memory(),
        "gpu": gpu(),
        "storage": storage(),
        "services": {"postgres": postgres(), "redis": redis_state, "elasticsearch": elasticsearch()},
        "overwind": {"projection": projection(), "memoryLoaded": redis_state.get("loaded", {})},
        "hapa": {"overwatch": overwatch()},
    }


if __name__ == "__main__":
    print(json.dumps(collect(), indent=2))
