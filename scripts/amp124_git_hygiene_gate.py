#!/usr/bin/env python3
"""amp-124: Git hygiene gate for live-serving repos.

Reports dirty-file counts and last-commit anchors for repos whose data or
code serves live traffic, and asserts the amp-124 completion contract:
  1. every live-serving repo's dirty count is reported,
  2. repos whose live-authority data files changed must have a git anchor
     (a commit touching that file within the audit window, or be explicitly
     labeled as an accepted exception),
  3. exit code 0 only when no unanchored authority-data drift remains.

Usage:
  python3 scripts/amp124_git_hygiene_gate.py [--json] [--window-days N]
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

# Repos whose data/code serves live traffic on this machine.
LIVE_SERVING_REPOS: dict[str, dict] = {
    "/Users/calderwong/Desktop/hapa-overwind-node": {
        "role": "Overwind hot read plane (:8788)",
        "authority_data": [],
    },
    "/Users/calderwong/Desktop/hapa-avatar-builder": {
        "role": "Avatar Builder lore authority (:8797)",
        "authority_data": ["data/avatar-store.json"],
    },
    "/Users/calderwong/Desktop/hapa-quest-keeper": {
        "role": "Quest Keeper boards (:8768/:5181)",
        "authority_data": [],
    },
    "/Users/calderwong/Desktop/hapa-wisdom-studio": {
        "role": "Wisdom Studio (:8800)",
        "authority_data": [],
    },
    "/Users/calderwong/Desktop/.Overwatch": {
        "role": "Overwatch ecosystem index",
        "authority_data": ["ecosystem/STATUS_BOARD.md"],
    },
}


def git(repo: str, *args: str) -> str:
    proc = subprocess.run(
        ["git", "-C", repo, *args],
        capture_output=True, text=True, timeout=30,
    )
    return proc.stdout.strip()


def audit_repo(repo: str, spec: dict, window_days: int) -> dict:
    dirty = [ln for ln in git(repo, "status", "--porcelain").splitlines() if ln.strip()]
    last = git(repo, "log", "-1", "--format=%H|%cI|%s")
    last_hash, last_ts, last_subject = (last.split("|", 2) + ["", ""])[:3] if last else ("", "", "NO COMMITS")
    report = {
        "repo": repo,
        "role": spec["role"],
        "dirty_count": len(dirty),
        "dirty_sample": dirty[:10],
        "last_commit": {"hash": last_hash[:12], "ts": last_ts, "subject": last_subject[:80]},
        "authority_data": {},
    }
    for rel in spec["authority_data"]:
        changed = [ln for ln in dirty if rel in ln]
        anchored_by = git(repo, "log", f"--since={window_days} days ago", "--format=%H|%cI", "--", rel)
        report["authority_data"][rel] = {
            "dirty": bool(changed),
            "recent_commits": [c.split("|")[0][:12] for c in anchored_by.splitlines() if c.strip()],
            "anchored": bool(anchored_by.strip()) or not changed,
        }
    return report


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--window-days", type=int, default=30)
    args = parser.parse_args()

    reports = [audit_repo(r, s, args.window_days) for r, s in LIVE_SERVING_REPOS.items()]
    total_dirty = sum(r["dirty_count"] for r in reports)
    unanchored = [
        f"{r['repo']}::{rel}"
        for r in reports
        for rel, a in r["authority_data"].items()
        if a["dirty"] and not a["anchored"]
    ]
    result = {
        "ok": not unanchored,
        "schema": "hapa.ecosystem.git-hygiene-gate.v1",
        "checked_at": datetime.now(timezone.utc).isoformat(),
        "window_days": args.window_days,
        "total_dirty_files": total_dirty,
        "unanchored_authority_data": unanchored,
        "repos": reports,
    }
    print(json.dumps(result, indent=2) if args.json else json.dumps({
        "ok": result["ok"], "total_dirty_files": total_dirty,
        "per_repo": {Path(r["repo"]).name: r["dirty_count"] for r in reports},
        "unanchored_authority_data": unanchored,
    }))
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
