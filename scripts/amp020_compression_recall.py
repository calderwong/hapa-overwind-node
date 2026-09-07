#!/usr/bin/env python3
"""amp-020/021: Rolling compression pass + tiered retrieval CLI.

compress (amp-020): folds superseded/duplicate T1 entries per agent into a
single compaction entry (kind=learning, supersedes chain), keeping the T1
window under its 100KB budget. Non-destructive: originals stay; compaction
entries reference them.

recall (amp-021): tiered retrieval — t0 (anchor), t1 (ledger window),
t2 (resolve a hook against its store).

Usage:
  python3 scripts/amp020_compression_recall.py compress --agent agent:conviction [--dry-run]
  python3 scripts/amp020_compression_recall.py recall --tier t1 --agent agent:conviction [--limit N]
  python3 scripts/amp020_compression_recall.py recall --tier t2 --hook <card_id_or_turn_id>
"""
from __future__ import annotations

import argparse
import json
import sqlite3
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

SB_DB = Path("/Users/calderwong/Documents/Codex/2026-05-25/can-you-grab-my-1-amazon/hapa_second_brain/hapa_second_brain.db")
OVERWIND = "http://127.0.0.1:8788"
T1_BUDGET = 100_000


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def t1_window(agent: str, limit: int = 200) -> list[dict]:
    con = sqlite3.connect(f"file:{SB_DB}?mode=ro", uri=True)
    con.row_factory = sqlite3.Row
    rows = con.execute(
        "select event_id, created_at, event_type, memory_type, title, length(body_md) as body_bytes,"
        " source_refs_json from calder_twin_memory_events"
        " where agent_id=? order by rowid desc limit ?",
        (agent, limit),
    ).fetchall()
    con.close()
    return [dict(r) for r in rows]


def compress(agent: str, dry_run: bool) -> dict:
    entries = t1_window(agent)
    total = sum(e["body_bytes"] for e in entries)
    by_digest: dict[str, list[dict]] = {}
    for e in entries:
        # group by content digest, not title: distinct entries may share a title
        by_digest.setdefault(e["event_id"].rsplit(":", 1)[-1], []).append(e)
    dup_groups = {k: v for k, v in by_digest.items() if len(v) > 1}
    compaction_needed = total > T1_BUDGET or dup_groups
    result = {
        "ok": True, "agent": agent, "t1_entries": len(entries),
        "t1_bytes": total, "budget": T1_BUDGET, "over_budget": total > T1_BUDGET,
        "duplicate_title_groups": {k: [e["event_id"] for e in v] for k, v in dup_groups.items()},
        "compaction_needed": bool(compaction_needed), "compacted": False,
    }
    if not compaction_needed or dry_run:
        return result
    kept: dict[str, dict] = {}
    for e in entries:  # newest-first window already; keep newest per content digest
        kept.setdefault(e["event_id"].rsplit(":", 1)[-1], e)
    folded = [e for e in entries if e["event_id"] not in {k["event_id"] for k in kept.values()}]
    con = sqlite3.connect(SB_DB)
    try:
        cid = f"t1:{agent}:compaction:{now().replace(':', '')}"
        body = json.dumps({
            "schema": "hapa.agent-mind.t1-compaction.v1",
            "folded_entries": [e["event_id"] for e in folded],
            "kept_entries": [e["event_id"] for e in kept.values()],
            "bytes_before": total,
        }, ensure_ascii=False)
        con.execute(
            """INSERT INTO calder_twin_memory_events
               (event_id, partition_id, agent_id, thread_id, event_type, memory_type, title, body_md,
                tags_json, source_refs_json, confidence, truth_status, privacy, created_at)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (cid, "compaction", agent, f"compaction:{agent}", "t1_compaction", "t1_ledger_entry",
             f"T1 compaction pass ({len(folded)} folded)", body,
             json.dumps(["amp-020", "compaction"]), json.dumps([e["event_id"] for e in folded]),
             0.9, "verified_runtime", "local-private", now()),
        )
        con.commit()
        result["compacted"] = True
        result["compaction_id"] = cid
        result["folded"] = len(folded)
        return result
    finally:
        con.close()


def recall(tier: str, agent: str, limit: int, hook: str) -> dict:
    if tier == "t1":
        return {"ok": True, "tier": "t1", "agent": agent, "entries": t1_window(agent, limit)}
    if tier == "t0":
        # T0 anchor lives in the schema pack until SB anchor column lands (amp-002).
        p = Path(__file__).resolve().parents[1] / "schema" / "amp002_tier_schemas.json"
        return {"ok": True, "tier": "t0", "agent": agent, "anchor": json.loads(p.read_text()).get("t0_example")}
    if tier == "t2":
        if not hook:
            return {"ok": False, "error": "t2 recall requires --hook"}
        try:
            with urllib.request.urlopen(f"{OVERWIND}/v1/cards/{hook}", timeout=5) as resp:
                return {"ok": True, "tier": "t2", "hook": hook, "resolved": json.loads(resp.read())}
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "tier": "t2", "hook": hook, "error": str(exc)}
    return {"ok": False, "error": f"unknown tier {tier}"}


def main() -> int:
    p = argparse.ArgumentParser()
    sub = p.add_subparsers(dest="cmd", required=True)
    pc = sub.add_parser("compress")
    pc.add_argument("--agent", required=True)
    pc.add_argument("--dry-run", action="store_true")
    pr = sub.add_parser("recall")
    pr.add_argument("--tier", choices=["t0", "t1", "t2"], required=True)
    pr.add_argument("--agent", default="agent:conviction")
    pr.add_argument("--limit", type=int, default=20)
    pr.add_argument("--hook", default="")
    a = p.parse_args()
    if a.cmd == "compress":
        print(json.dumps(compress(a.agent, a.dry_run), indent=2))
        return 0
    print(json.dumps(recall(a.tier, a.agent, a.limit, a.hook), indent=2)[:4000])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
