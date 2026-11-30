#!/usr/bin/env python3
"""Atomically archive one PostgreSQL WAL file into private local storage."""
from __future__ import annotations

import filecmp
import os
import re
import shutil
import sys
from pathlib import Path

ARCHIVE_ROOT = Path.home() / ".hapa-overwind/backups/postgres-wal"
WAL_NAME = re.compile(r"^[0-9A-F]{24}(?:\.[A-Za-z0-9.-]+)?$")


def fail(message: str) -> int:
    print(message, file=sys.stderr)
    return 1


def main() -> int:
    if len(sys.argv) != 3:
        return fail("usage: archive_postgres_wal.py SOURCE WAL_NAME")
    source = Path(sys.argv[1])
    name = sys.argv[2]
    if Path(name).name != name or not WAL_NAME.fullmatch(name):
        return fail(f"refusing invalid WAL name: {name!r}")
    if not source.is_file():
        return fail(f"WAL source is not a file: {source}")

    ARCHIVE_ROOT.mkdir(parents=True, exist_ok=True, mode=0o700)
    os.chmod(ARCHIVE_ROOT, 0o700)
    destination = ARCHIVE_ROOT / name
    if destination.exists():
        if filecmp.cmp(source, destination, shallow=False):
            return 0
        return fail(f"archived WAL exists with different content: {destination}")

    temporary = ARCHIVE_ROOT / f".{name}.{os.getpid()}.tmp"
    try:
        with source.open("rb") as reader, temporary.open("xb") as writer:
            shutil.copyfileobj(reader, writer, length=1024 * 1024)
            writer.flush()
            os.fsync(writer.fileno())
        os.chmod(temporary, 0o600)
        if destination.exists():
            temporary.unlink(missing_ok=True)
            return 0 if filecmp.cmp(source, destination, shallow=False) else 1
        os.replace(temporary, destination)
        directory_fd = os.open(ARCHIVE_ROOT, os.O_RDONLY)
        try:
            os.fsync(directory_fd)
        finally:
            os.close(directory_fd)
    except Exception as exc:
        temporary.unlink(missing_ok=True)
        return fail(f"failed to archive {name}: {exc}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
