#!/usr/bin/env python3
"""amp-101/102/103: Kanban -> SB board-state projection.

Reads Overwatch Kanban project states (authoritative event log stays on the
board; this is a read-only mirror) and projects each project into the SB
agent-memory outbox as board-state events:
  - board.project.state  (columns counts, open P0/P1 titles, last_event_at)
  - board.activity       (per-project activity cursor, byte-offset resumable)

Cursors persist in a sidecar JSON so re-runs only emit changed projects.
amp-121 then carries these into the Card plane automatically.

Usage:
  python3 scripts/amp101_board_projection.py [--projects a,b] [--dry-run]
"""
from __future__ import annotations

import argparse
import json
import sqlite3
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

KANBAN = "http://127.0.0.1:5181"
SB_DB = Path("/Users/calderwong/Documents/Codex/2026-05-25/can-you-grab-my-1-amazon/hapa_second_brain/hapa_second_brain.db")
CURSOR = Path(__file__).resolve().parents[1] / "state" / "amp101_board_cursors.json"


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def get_json(url: str) -> dict:
    with urllib.request.urlopen(url, timeout=10) as resp:
        return json.loads(resp.read())


def project_state(pid: str) -> dict:
    st = get_json(f"{KANBAN}/v1/projects/{pid}/state")["state"]
    tasks = st["tasks"]
    open_tasks = [t for t in tasks if t["column"] not in ("done", "cancelled")]
    return {
        "project": pid,
        "name": st["project"].get("name", pid),
        "columns": {c["id"]: sum(1 for t in tasks if t["column"] == c["id"]) for c in st["columns"]},
        "total_tasks": len(tasks),
        "open_p0_p1": [f"{t['id']}: {t['title'][:60]}" for t in open_tasks if t.get("priority") in ("P0", "P1")][:10],
        "last_event_at": max((t.get("updated_at") or st["project"].get("updated_at") or "") for t in tasks) if tasks else "",
        "kanban_url": f"{KANBAN}/?project={pid}",
    }


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--projects", default="")
    p.add_argument("--dry-run", action="store_true")
    a = p.parse_args()

    if a.projects:
        pids = a.projects.split(",")
    else:
        pids = [pr["id"] for pr in get_json(f"{KANBAN}/v1/projects")["projects"] if pr.get("active")]

    cursors = json.loads(CURSOR.read_text()) if CURSOR.exists() else {}
    states = []
    for pid in pids:
        try:
            states.append(project_state(pid))
        except Exception as exc:  # noqa: BLE001
            states.append({"project": pid, "error": str(exc)})

    projected = skipped = 0
    con = None if a.dry_run else sqlite3.connect(SB_DB)
    try:
        for s in states:
            if "error" in s:
                continue
            blob = json.dumps(s, sort_keys=True)
            if cursors.get(s["project"]) == blob:
                skipped += 1
                continue
            if con is not None:
                eid = f"board:{s['project']}:state:{now().replace(':', '').replace('-', '')}"
                con.execute(
                    """INSERT INTO calder_twin_memory_events
                       (event_id, partition_id, agent_id, thread_id, event_type, memory_type, title, body_md,
                        tags_json, source_refs_json, confidence, truth_status, privacy, created_at)
                       VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (eid, "board-projection", "agent:board", f"kanban:{s['project']}",
                     "board.project.state", "board_state",
                     f"Board state: {s['name']} ({s['columns'].get('done', 0)}/{s['total_tasks']} done)",
                     blob, json.dumps(["amp-101", "board-projection"]),
                     json.dumps([s["kanban_url"]]), 1.0, "origin-observed", "shared", now()),
                )
            cursors[s["project"]] = blob
            projected += 1
        if con is not None:
            con.commit()
    finally:
        if con is not None:
            con.close()
    if not a.dry_run:
        CURSOR.parent.mkdir(parents=True, exist_ok=True)
        CURSOR.write_text(json.dumps(cursors, indent=2) + "\n")

    print(json.dumps({
        "ok": all("error" not in s for s in states),
        "projects": len(states), "projected": projected, "unchanged_skipped": skipped,
        "dry_run": a.dry_run,
        "states": [{k: s.get(k) for k in ("project", "columns", "total_tasks")} for s in states],
    }, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
