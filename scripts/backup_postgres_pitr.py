#!/usr/bin/env python3
"""Create, verify, inventory, and prune local PostgreSQL PITR backups."""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from hapa_overwind import settings  # noqa: E402

PG = settings.POSTGRES_PSQL.parent
DEFAULT_BASE_ROOT = Path.home() / ".hapa-overwind/backups/postgres-base"
DEFAULT_WAL_ROOT = Path.home() / ".hapa-overwind/backups/postgres-wal"
BASE_PREFIX = "postgres-base-"
WAL_NAME = re.compile(r"^[0-9A-F]{24}(?:\.[A-Za-z0-9.-]+)?$")


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def iso(value: datetime) -> str:
    return value.astimezone(timezone.utc).isoformat()


def parse_time(value: str) -> datetime:
    return datetime.fromisoformat(value).astimezone(timezone.utc)


def private_directory(path: Path) -> None:
    path.mkdir(parents=True, exist_ok=True, mode=0o700)
    os.chmod(path, 0o700)


def psql_value(sql: str) -> str:
    command = [
        str(settings.POSTGRES_PSQL), "-h", settings.POSTGRES_HOST,
        "-p", str(settings.POSTGRES_PORT), "-U", settings.POSTGRES_USER,
        "-d", settings.POSTGRES_DB, "-Atc", sql,
    ]
    completed = subprocess.run(command, text=True, capture_output=True, check=False)
    if completed.returncode:
        raise RuntimeError(completed.stderr.strip() or "psql failed")
    return completed.stdout.strip()


def manifests(base_root: Path) -> list[tuple[Path, dict]]:
    found = []
    if not base_root.exists():
        return found
    for directory in base_root.glob(f"{BASE_PREFIX}*"):
        manifest_path = directory / "manifest.json"
        if not directory.is_dir() or not manifest_path.is_file():
            continue
        try:
            found.append((directory, json.loads(manifest_path.read_text())))
        except (OSError, json.JSONDecodeError):
            continue
    return sorted(found, key=lambda item: item[1].get("completed_at", ""))


def allocated_bytes(path: Path) -> int:
    total = 0
    for current, directories, files in os.walk(path):
        for name in directories + files:
            try:
                total += (Path(current) / name).lstat().st_blocks * 512
            except FileNotFoundError:
                pass
    return total


def verify_backup(directory: Path) -> dict:
    data = directory / "data"
    completed = subprocess.run(
        [str(PG / "pg_verifybackup"), "--exit-on-error", str(data)],
        text=True, capture_output=True, check=False,
    )
    return {
        "ok": completed.returncode == 0,
        "backup": str(directory),
        "stdout": completed.stdout.strip(),
        "stderr": completed.stderr.strip(),
    }


def prune_bases(base_root: Path, retention_days: int, now: datetime) -> list[str]:
    cutoff = now - timedelta(days=max(1, retention_days))
    entries = manifests(base_root)
    removed = []
    newest = entries[-1][0] if entries else None
    for directory, manifest in entries:
        if directory == newest:
            continue
        try:
            completed_at = parse_time(manifest["completed_at"])
        except (KeyError, TypeError, ValueError):
            continue
        if completed_at >= cutoff:
            continue
        if directory.parent != base_root or not directory.name.startswith(BASE_PREFIX):
            raise RuntimeError(f"refusing unsafe base prune target: {directory}")
        shutil.rmtree(directory)
        removed.append(str(directory))
    return removed


def prune_wal(wal_root: Path, retention_hours: int, now: datetime, newest_base_started: datetime | None) -> list[str]:
    cutoff = now - timedelta(hours=max(1, retention_hours))
    if newest_base_started is not None:
        cutoff = min(cutoff, newest_base_started - timedelta(hours=1))
    removed = []
    if not wal_root.exists():
        return removed
    for path in wal_root.iterdir():
        if not path.is_file() or not WAL_NAME.fullmatch(path.name):
            continue
        modified = datetime.fromtimestamp(path.stat().st_mtime, timezone.utc)
        if modified >= cutoff:
            continue
        if path.parent != wal_root:
            raise RuntimeError(f"refusing unsafe WAL prune target: {path}")
        path.unlink()
        removed.append(str(path))
    return removed


def prune(base_root: Path, wal_root: Path, base_retention_days: int, wal_retention_hours: int) -> dict:
    now = utcnow()
    removed_bases = prune_bases(base_root, base_retention_days, now)
    remaining = manifests(base_root)
    newest_started = parse_time(remaining[-1][1]["started_at"]) if remaining else None
    removed_wal = prune_wal(wal_root, wal_retention_hours, now, newest_started)
    return {
        "ok": True,
        "schema": "hapa.postgres.pitr-prune.v1",
        "removed_base_count": len(removed_bases),
        "removed_wal_count": len(removed_wal),
        "removed_bases": removed_bases,
    }


def create(base_root: Path, wal_root: Path, base_retention_days: int, wal_retention_hours: int, minimum_age_hours: int) -> dict:
    private_directory(base_root)
    private_directory(wal_root)
    now = utcnow()
    existing = manifests(base_root)
    if existing and minimum_age_hours > 0:
        latest = parse_time(existing[-1][1]["completed_at"])
        if latest >= now - timedelta(hours=minimum_age_hours):
            return {
                "ok": True,
                "skipped": True,
                "reason": "recent_verified_base_exists",
                "latest_backup": str(existing[-1][0]),
                "latest_completed_at": iso(latest),
            }

    backup_id = now.strftime(f"{BASE_PREFIX}%Y%m%dT%H%M%S.%fZ") + f"-{os.getpid()}"
    temporary = base_root / f".{backup_id}.tmp"
    destination = base_root / backup_id
    if temporary.exists() or destination.exists():
        raise RuntimeError(f"backup path already exists: {destination}")
    temporary.mkdir(mode=0o700)
    data = temporary / "data"
    started = utcnow()
    start_lsn, start_wal, database_bytes = psql_value(
        "select pg_current_wal_lsn(), pg_walfile_name(pg_current_wal_lsn()), pg_database_size(current_database())"
    ).split("|")
    command = [
        str(PG / "pg_basebackup"), "-h", settings.POSTGRES_HOST,
        "-p", str(settings.POSTGRES_PORT), "-U", settings.POSTGRES_USER,
        "-D", str(data), "--format=plain", "--wal-method=stream",
        "--checkpoint=fast", "--manifest-checksums=SHA256",
        "--label", backup_id, "--no-password",
    ]
    try:
        completed = subprocess.run(command, text=True, capture_output=True, check=False)
        if completed.returncode:
            raise RuntimeError(completed.stderr.strip() or "pg_basebackup failed")
        verified = subprocess.run(
            [str(PG / "pg_verifybackup"), "--exit-on-error", str(data)],
            text=True, capture_output=True, check=False,
        )
        if verified.returncode:
            raise RuntimeError(verified.stderr.strip() or "pg_verifybackup failed")
        finished = utcnow()
        manifest = {
            "schema": "hapa.postgres.pitr-base-manifest.v1",
            "backup_id": backup_id,
            "started_at": iso(started),
            "completed_at": iso(finished),
            "duration_seconds": round((finished - started).total_seconds(), 3),
            "source_database": settings.POSTGRES_DB,
            "source_host": settings.POSTGRES_HOST,
            "start_lsn": start_lsn,
            "start_wal": start_wal,
            "database_bytes": int(database_bytes),
            "allocated_bytes": allocated_bytes(data),
            "verification": "pg_verifybackup",
            "privacy": "contains the private PostgreSQL cluster; directory 0700 and files remain private; never publish",
        }
        manifest_path = temporary / "manifest.json"
        manifest_path.write_text(json.dumps(manifest, indent=2) + "\n")
        os.chmod(manifest_path, 0o600)
        os.replace(temporary, destination)
    except Exception:
        if temporary.parent == base_root and temporary.name.startswith(f".{BASE_PREFIX}"):
            shutil.rmtree(temporary, ignore_errors=True)
        raise

    prune_result = prune(base_root, wal_root, base_retention_days, wal_retention_hours)
    result = {**manifest, "ok": True, "directory": str(destination)}
    result["allocated_bytes"] = allocated_bytes(destination)
    result["retained_base_count"] = len(manifests(base_root))
    result["prune"] = prune_result
    return result


def status(base_root: Path, wal_root: Path) -> dict:
    entries = manifests(base_root)
    wal_files = [path for path in wal_root.iterdir() if path.is_file() and WAL_NAME.fullmatch(path.name)] if wal_root.exists() else []
    return {
        "ok": True,
        "schema": "hapa.postgres.pitr-status.v1",
        "base_count": len(entries),
        "base_allocated_bytes": allocated_bytes(base_root) if base_root.exists() else 0,
        "oldest_base": entries[0][1].get("completed_at") if entries else None,
        "newest_base": entries[-1][1].get("completed_at") if entries else None,
        "wal_count": len(wal_files),
        "wal_bytes": sum(path.stat().st_size for path in wal_files),
        "wal_oldest": iso(datetime.fromtimestamp(min(path.stat().st_mtime for path in wal_files), timezone.utc)) if wal_files else None,
        "wal_newest": iso(datetime.fromtimestamp(max(path.stat().st_mtime for path in wal_files), timezone.utc)) if wal_files else None,
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=["create", "verify", "status", "prune"])
    parser.add_argument("--base-root", default=str(DEFAULT_BASE_ROOT))
    parser.add_argument("--wal-root", default=str(DEFAULT_WAL_ROOT))
    parser.add_argument("--backup")
    parser.add_argument("--base-retention-days", type=int, default=14)
    parser.add_argument("--wal-retention-hours", type=int, default=48)
    parser.add_argument("--minimum-age-hours", type=int, default=0)
    args = parser.parse_args()
    base_root = Path(args.base_root).expanduser().resolve()
    wal_root = Path(args.wal_root).expanduser().resolve()
    try:
        if args.command == "create":
            result = create(base_root, wal_root, args.base_retention_days, args.wal_retention_hours, args.minimum_age_hours)
        elif args.command == "verify":
            entries = manifests(base_root)
            directory = Path(args.backup).expanduser().resolve() if args.backup else (entries[-1][0] if entries else None)
            if directory is None:
                raise RuntimeError("no physical base backup found")
            result = verify_backup(directory)
        elif args.command == "prune":
            result = prune(base_root, wal_root, args.base_retention_days, args.wal_retention_hours)
        else:
            result = status(base_root, wal_root)
    except Exception as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, indent=2))
        return 1
    print(json.dumps(result, indent=2))
    return 0 if result.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
