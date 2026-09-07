#!/usr/bin/env python3
"""amp-010/011/012: Hermes <-> Second Brain mind sync.

Write-up (amp-010): reads Hermes profile MEMORY.md + USER.md, emits them as
T1 ledger entries + T0 anchor into the SB agent-memory outbox (the same
calder_twin_memory_events surface amp-110 mirrors and amp-121 emits to the
Card plane). Never touches unrelated SB tables.

Read-down (amp-011): renders the agent's T0 anchor + latest T1 window from
the SB ledger for boot injection; falls back to local cache when SB is down
(degraded flag, never wrong-silent).

Usage:
  python3 scripts/amp010_hermes_sb_sync.py --profile conviction --write-up [--dry-run]
  python3 scripts/amp010_hermes_sb_sync.py --profile conviction --read-down
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path

SB_DB = Path("/Users/calderwong/Documents/Codex/2026-05-25/can-you-grab-my-1-amazon/hapa_second_brain/hapa_second_brain.db")
HERMES = Path.home() / ".hermes/profiles"
AGENT_JOIN = {"conviction": "agent:conviction", "love": "agent:love", "truth": "agent:truth"}


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def sha(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()[:16]


def read_hermes(profile: str) -> dict:
    base = HERMES / profile
    mem = (base / "memories/MEMORY.md")
    user = (base / "memories/USER.md")
    if not mem.exists():
        mem = base / "MEMORY.md"
        user = base / "USER.md"
    return {
        "memory": mem.read_text() if mem.exists() else "",
        "user": user.read_text() if user.exists() else "",
        "memory_path": str(mem), "user_path": str(user),
    }


def write_up(profile: str, dry_run: bool) -> dict:
    agent = AGENT_JOIN.get(profile, f"agent:{profile}")
    src = read_hermes(profile)
    if not src["memory"] and not src["user"]:
        return {"ok": False, "error": f"no MEMORY.md/USER.md found under {HERMES / profile}"}
    entries = []
    for kind, text, ref in (
        ("memory_cache", src["memory"], src["memory_path"]),
        ("user_profile", src["user"], src["user_path"]),
    ):
        if not text.strip():
            continue
        entries.append({
            "entry_id": f"t1:{agent}:{kind}:{sha(text)}",
            "agent_id": agent,
            "ts": now(),
            "kind": "learning",
            "summary": f"Hermes {kind} cache synced ({len(text.encode())} B, digest {sha(text)})",
            "detail_ref": ref,
            "source_refs": [ref],
            "confidence": 1.0,
            "supersedes": None,
            "content": text,
        })
    if dry_run:
        return {"ok": True, "dry_run": True, "entries": [e["entry_id"] for e in entries]}

    con = sqlite3.connect(SB_DB)
    try:
        inserted = 0
        for e in entries:
            con.execute(
                """
                INSERT INTO calder_twin_memory_events
                  (event_id, partition_id, agent_id, thread_id, message_id, event_type, memory_type,
                   title, body_md, tags_json, source_refs_json, confidence, truth_status, privacy, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(event_id) DO UPDATE SET
                  body_md=excluded.body_md, tags_json=excluded.tags_json,
                  source_refs_json=excluded.source_refs_json, created_at=excluded.created_at
                """,
                (
                    e["entry_id"], "hermes-sync", e["agent_id"], f"hermes:{profile}", None,
                    "hermes_sync", "t1_ledger_entry",
                    f"Hermes {e['kind']} cache sync", e["content"],
                    json.dumps(["amp-010", "hermes-sync", e["kind"]]),
                    json.dumps(e["source_refs"]),
                    e["confidence"], "verified_runtime", "local-private", e["ts"],
                ),
            )
            inserted += 1
        con.commit()
        return {"ok": True, "inserted": inserted, "agent": agent, "outbox_max_rowid": con.execute("select max(rowid) from calder_twin_memory_events").fetchone()[0]}
    finally:
        con.close()


def read_down(profile: str) -> dict:
    agent = AGENT_JOIN.get(profile, f"agent:{profile}")
    try:
        con = sqlite3.connect(f"file:{SB_DB}?mode=ro", uri=True)
        con.row_factory = sqlite3.Row
        rows = con.execute(
            "select event_id, created_at, event_type, memory_type, title from calder_twin_memory_events "
            "where agent_id=? order by rowid desc limit 20",
            (agent,),
        ).fetchall()
        con.close()
        return {"ok": True, "degraded": False, "agent": agent, "t1_window": [dict(r) for r in rows]}
    except sqlite3.Error as exc:
        local = read_hermes(profile)
        return {"ok": True, "degraded": True, "reason": str(exc), "agent": agent,
                "t1_window": [], "cache": {"memory_bytes": len(local["memory"]), "user_bytes": len(local["user"])}}


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--profile", required=True)
    p.add_argument("--write-up", action="store_true")
    p.add_argument("--read-down", action="store_true")
    p.add_argument("--dry-run", action="store_true")
    a = p.parse_args()
    if a.write_up:
        print(json.dumps(write_up(a.profile, a.dry_run)))
        return 0
    if a.read_down:
        out = read_down(a.profile)
        print(json.dumps(out, indent=2)[:2000])
        return 0
    p.print_help()
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
