from __future__ import annotations

import importlib.util
import json
import os
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("backup_postgres_pitr", ROOT / "scripts/backup_postgres_pitr.py")
MODULE = importlib.util.module_from_spec(SPEC)
assert SPEC.loader
SPEC.loader.exec_module(MODULE)


class BackupPostgresPitrTest(unittest.TestCase):
    def make_base(self, root: Path, name: str, when: datetime) -> Path:
        directory = root / name
        directory.mkdir()
        (directory / "manifest.json").write_text(json.dumps({
            "started_at": (when - timedelta(minutes=5)).isoformat(),
            "completed_at": when.isoformat(),
        }))
        return directory

    def test_base_prune_keeps_newest_even_if_all_are_old(self):
        now = datetime(2026, 9, 20, tzinfo=timezone.utc)
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            old = self.make_base(root, "postgres-base-old", now - timedelta(days=30))
            newest = self.make_base(root, "postgres-base-newest", now - timedelta(days=20))
            removed = MODULE.prune_bases(root, 14, now)
            self.assertEqual(removed, [str(old)])
            self.assertFalse(old.exists())
            self.assertTrue(newest.exists())

    def test_wal_prune_respects_retention_window(self):
        now = datetime(2026, 9, 20, tzinfo=timezone.utc)
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            old = root / "000000010000000000000001"
            recent = root / "000000010000000000000002"
            old.write_bytes(b"old")
            recent.write_bytes(b"recent")
            os.utime(old, (now.timestamp() - 72 * 3600,) * 2)
            os.utime(recent, (now.timestamp() - 2 * 3600,) * 2)
            removed = MODULE.prune_wal(root, 48, now, now - timedelta(hours=12))
            self.assertEqual(removed, [str(old)])
            self.assertFalse(old.exists())
            self.assertTrue(recent.exists())

    def test_wal_prune_extends_window_when_latest_base_is_stale(self):
        now = datetime(2026, 9, 20, tzinfo=timezone.utc)
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            before_base = root / "000000010000000000000001"
            after_base = root / "000000010000000000000002"
            before_base.write_bytes(b"old")
            after_base.write_bytes(b"needed")
            os.utime(before_base, (now.timestamp() - 12 * 24 * 3600,) * 2)
            os.utime(after_base, (now.timestamp() - 9 * 24 * 3600,) * 2)
            removed = MODULE.prune_wal(root, 48, now, now - timedelta(days=10))
            self.assertEqual(removed, [str(before_base)])
            self.assertFalse(before_base.exists())
            self.assertTrue(after_base.exists())

    def test_invalid_wal_names_are_never_removed(self):
        now = datetime(2026, 9, 20, tzinfo=timezone.utc)
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            unrelated = root / "notes.txt"
            unrelated.write_text("keep")
            os.utime(unrelated, (now.timestamp() - 30 * 24 * 3600,) * 2)
            self.assertEqual(MODULE.prune_wal(root, 1, now, None), [])
            self.assertTrue(unrelated.exists())


if __name__ == "__main__":
    unittest.main()
