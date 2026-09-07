#!/usr/bin/env python3
"""amp-001/012: bind stable join keys (agent:conviction/love/truth) onto SB agent_profiles.

The registry refresh rewrites agent_profiles rows with stable_id-keyed agent_ids
and wipes extra profile_links. This script re-applies the durable join keys after
each refresh, so Hermes profiles, SB ledger, and the Card plane all resolve via
the same `agent:<name>` key. Non-destructive: merges into existing profile_links_json.

Usage: python3 scripts/amp001_join_key_binding.py [--dry-run]
"""
from __future__ import annotations

import argparse
import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

SB_DB = Path("/Users/calderwong/Documents/Codex/2026-05-25/can-you-grab-my-1-amazon/hapa_second_brain/hapa_second_brain.db")

TRIO = {
    "Conviction": "agent:conviction",
    "Love": "agent:love",
    "Truth": "agent:truth",
}
HERMES_PROFILES = {"Conviction": "conviction", "Love": "love", "Truth": "truth"}


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--dry-run", action="store_true")
    a = p.parse_args()

    con = sqlite3.connect(f"file:{SB_DB}?mode=ro", uri=True)
    con.row_factory = sqlite3.Row
    rows = con.execute(
        "select agent_id, label, profile_links_json, memory_policy_json from agent_profiles"
    ).fetchall()
    con.close()

    updates = []
    for r in rows:
        if r["label"] not in TRIO:
            continue
        links = json.loads(r["profile_links_json"] or "{}")
        if not isinstance(links, dict):
            links = {}
        before = json.dumps(links, sort_keys=True)
        links["join_key"] = TRIO[r["label"]]
        links["hermes_profile"] = HERMES_PROFILES[r["label"]]
        links["parity_protocol"] = "agent-mind-parity-v1"
        if json.dumps(links, sort_keys=True) != before:
            updates.append((r["agent_id"], r["label"], json.dumps(links, ensure_ascii=False)))

    if not a.dry_run and updates:
        con = sqlite3.connect(SB_DB)
        for agent_id, _label, links in updates:
            con.execute(
                "update agent_profiles set profile_links_json=?, updated_at=? where agent_id=?",
                (links, now(), agent_id),
            )
        con.commit()
        con.close()

    print(json.dumps({
        "ok": True,
        "join_keys_bound": [lbl for _id, lbl, _l in updates],
        "already_bound": [r["label"] for r in rows if r["label"] in TRIO and "join_key" in (r["profile_links_json"] or "")],
        "dry_run": a.dry_run,
    }, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
