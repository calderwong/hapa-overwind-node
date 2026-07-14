"""Postgres client helpers for the immutable Universal Hapa Card ledger."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any, Dict, Mapping, Optional

from . import settings
from .card_events import validate_card_event


ROOT = Path(__file__).resolve().parents[1]
SCHEMA_PATH = ROOT / "schema" / "postgres.sql"


class CardLedgerError(RuntimeError):
    pass


def _sql_literal(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def psql(sql: str, *, database: Optional[str] = None, tuples_only: bool = True) -> subprocess.CompletedProcess[str]:
    args = [
        str(settings.POSTGRES_PSQL),
        "-h", settings.POSTGRES_HOST,
        "-d", database or settings.POSTGRES_DB,
        "-v", "ON_ERROR_STOP=1",
        "-q",
    ]
    if tuples_only:
        args.extend(["-A", "-t"])
    args.extend(["-c", sql])
    return subprocess.run(args, text=True, capture_output=True, check=False)


def apply_card_ledger_schema(*, database: Optional[str] = None) -> Dict[str, Any]:
    proc = subprocess.run(
        [
            str(settings.POSTGRES_PSQL), "-h", settings.POSTGRES_HOST,
            "-d", database or settings.POSTGRES_DB,
            "-v", "ON_ERROR_STOP=1", "-q", "-f", str(SCHEMA_PATH),
        ],
        text=True,
        capture_output=True,
        check=False,
    )
    if proc.returncode != 0:
        raise CardLedgerError(f"schema apply failed: {proc.stderr.strip()}")
    return {"ok": True, "database": database or settings.POSTGRES_DB, "schema": str(SCHEMA_PATH)}


def append_card_event(event: Mapping[str, Any], *, database: Optional[str] = None) -> Dict[str, Any]:
    validate_card_event(event)
    raw = json.dumps(event, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    proc = psql(f"SELECT hapa_append_card_event({_sql_literal(raw)}::jsonb)::text;", database=database)
    if proc.returncode != 0:
        raise CardLedgerError(proc.stderr.strip() or "Card event append failed")
    line = next((line.strip() for line in proc.stdout.splitlines() if line.strip()), "")
    if not line:
        raise CardLedgerError("Card event append returned no acknowledgement")
    return json.loads(line)


def rebuild_card_projections(*, database: Optional[str] = None) -> Dict[str, Any]:
    proc = psql("SELECT hapa_rebuild_card_projections()::text;", database=database)
    if proc.returncode != 0:
        raise CardLedgerError(proc.stderr.strip() or "Card projection rebuild failed")
    line = next((line.strip() for line in proc.stdout.splitlines() if line.strip()), "")
    return json.loads(line)


def card_ledger_snapshot(*, database: Optional[str] = None) -> Dict[str, Any]:
    sql = """
    SELECT jsonb_build_object(
      'events', COALESCE((SELECT jsonb_agg(to_jsonb(t) ORDER BY ledger_position) FROM hapa_card_events t), '[]'::jsonb),
      'heads', COALESCE((SELECT jsonb_agg(to_jsonb(t) ORDER BY card_id) FROM hapa_card_heads t), '[]'::jsonb),
      'aliases', COALESCE((SELECT jsonb_agg(to_jsonb(t) ORDER BY alias) FROM hapa_card_aliases t), '[]'::jsonb),
      'comments', COALESCE((SELECT jsonb_agg(to_jsonb(t) ORDER BY card_id, comment_id) FROM hapa_card_comments t), '[]'::jsonb),
      'comment_events', COALESCE((SELECT jsonb_agg(to_jsonb(t) ORDER BY card_id, card_revision, event_id) FROM hapa_card_comment_events t), '[]'::jsonb),
      'relationship_events', COALESCE((SELECT jsonb_agg(to_jsonb(t) ORDER BY occurred_at, event_id) FROM hapa_card_relationship_events t), '[]'::jsonb),
      'relationships', COALESCE((SELECT jsonb_agg(to_jsonb(t) ORDER BY relationship_id) FROM hapa_card_relationships t), '[]'::jsonb),
      'receipts', COALESCE((SELECT jsonb_agg(to_jsonb(t) ORDER BY ledger_position) FROM hapa_card_receipts t), '[]'::jsonb),
      'producer_watermarks', COALESCE((SELECT jsonb_agg(to_jsonb(t) ORDER BY origin_node) FROM hapa_card_producer_watermarks t), '[]'::jsonb),
      'subscriber_checkpoints', COALESCE((SELECT jsonb_agg(to_jsonb(t) ORDER BY subscriber_id, stream_name) FROM hapa_card_subscriber_checkpoints t), '[]'::jsonb),
      'outbox', COALESCE((SELECT jsonb_agg(to_jsonb(t) ORDER BY outbox_id) FROM hapa_card_outbox t), '[]'::jsonb)
    )::text;
    """
    proc = psql(sql, database=database)
    if proc.returncode != 0:
        raise CardLedgerError(proc.stderr.strip() or "Card ledger snapshot failed")
    line = next((line.strip() for line in proc.stdout.splitlines() if line.strip()), "")
    return json.loads(line)
