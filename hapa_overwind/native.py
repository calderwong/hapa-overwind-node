from __future__ import annotations

import csv
import hashlib
import io
import json
import os
import re
import sqlite3
import subprocess
import sys
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from time import perf_counter
from typing import Any, Dict, Iterable, List, Tuple
from urllib.request import Request, urlopen

from . import settings
from .adapters import compact_text, file_fingerprint, parse_json_field, public_value, redact_private_refs, stable_id
from .storage import attach_pack, load_projection

ES_URL = "http://127.0.0.1:9200"
REDIS_CLI = "/opt/homebrew/bin/redis-cli"
TURN_ENTITY_TYPES = {"hapa_thread", "hapa_turn", "hapa_turn_card", "hapa_wisdom_card"}
CONTENT_CANDIDATE_TYPES = {"content_item", "content_chunk", "wiki_article"}
CONTENT_INDEX = "hapa_second_brain_content_v1"
PRODUCTIVITY_METRIC_INDEX = "hapa_productivity_metrics_v1"
PRODUCTIVITY_SHAPE_INDEX = "hapa_productivity_metric_shapes_v1"
WORD_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_'-]*")
TOKEN_ESTIMATE_CHARS_PER_TOKEN = 4
MIN_REASONABLE_METRIC_DATE = date(2000, 1, 1)
DIRECT_TURN_METRIC_IDS = {
    "hapa_turns",
    "turn_user_words",
    "turn_ai_words",
    "estimated_turn_tokens",
    "turns_per_time_period",
    "average_daily_turns_per_time_period",
}
DIRECT_SPEND_METRIC_IDS = {"ai_spend_usd"}
DIRECT_REGISTRY_METRIC_IDS = {
    "human_users",
    "hapa_avatar_count",
    "hapa_cards",
    "wiki_article_count",
    "skills_created",
    "capabilities_created",
    "nodes_created",
}
DIRECT_RATIO_METRIC_IDS = {"turns_per_node", "turns_per_card", "turns_per_skill", "turns_per_capability"}
DIRECT_FILE_METRIC_IDS = {
    "image_count",
    "video_count",
    "second_brain_size_bytes",
    "documentation_files",
    "documentation_word_count",
    "hapa_repo_lines_of_code",
    "hapa_repo_size_bytes",
    "hapa_repo_documentation_files",
    "hapa_repo_documentation_word_count",
    "hapa_repo_documentation_size_bytes",
    "supporting_documentation_files",
    "supporting_documentation_word_count",
    "supporting_documentation_size_bytes",
    "lines_of_code",
    "data_size_bytes",
    "media_size_bytes",
    "total_memory_footprint_bytes",
}
DIRECT_SOURCE_METRIC_IDS = DIRECT_TURN_METRIC_IDS | DIRECT_SPEND_METRIC_IDS | DIRECT_REGISTRY_METRIC_IDS | DIRECT_RATIO_METRIC_IDS | DIRECT_FILE_METRIC_IDS

DOC_EXTS = {".md", ".mdx", ".txt", ".rst", ".adoc", ".org", ".html", ".htm"}
CODE_EXTS = {".c", ".cc", ".cpp", ".cs", ".css", ".go", ".h", ".hpp", ".html", ".java", ".js", ".jsx", ".kt", ".m", ".mm", ".mjs", ".php", ".py", ".rb", ".rs", ".shader", ".sh", ".swift", ".tsx", ".ts", ".vue"}
IMAGE_EXTS = {".apng", ".avif", ".bmp", ".gif", ".heic", ".ico", ".jpeg", ".jpg", ".png", ".psd", ".svg", ".tif", ".tiff", ".webp"}
VIDEO_EXTS = {".avi", ".m4v", ".mkv", ".mov", ".mp4", ".mpeg", ".mpg", ".ogv", ".webm"}
AUDIO_EXTS = {".aac", ".aiff", ".flac", ".m4a", ".mp3", ".ogg", ".wav"}
MODEL_EXTS = {".blend", ".dae", ".fbx", ".glb", ".gltf", ".obj", ".ply", ".splat", ".stl", ".usdz"}
MEDIA_EXTS = IMAGE_EXTS | VIDEO_EXTS | AUDIO_EXTS | MODEL_EXTS


def _http(method: str, path: str, body: bytes | None = None, content_type: str = "application/json") -> Dict[str, Any]:
    req = Request(f"{ES_URL}{path}", data=body, method=method)
    if body is not None:
        req.add_header("Content-Type", content_type)
    with urlopen(req, timeout=30) as response:
        raw = response.read().decode("utf-8")
    return json.loads(raw) if raw else {"ok": True}


def _bulk(lines: List[str]) -> Dict[str, Any]:
    body = ("\n".join(lines) + "\n").encode("utf-8")
    return _http("POST", "/_bulk", body, "application/x-ndjson")


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _estimated_text_tokens(value: Any) -> int:
    """Return a transparent cross-provider text-token proxy.

    Provider tokenizers and hidden context differ, so this deliberately uses
    the common four-characters-per-token planning heuristic and rounds each
    message upward. It is an estimate, not a billing record.
    """
    text = str(value or "")
    return (len(text) + TOKEN_ESTIMATE_CHARS_PER_TOKEN - 1) // TOKEN_ESTIMATE_CHARS_PER_TOKEN if text else 0


def _json_cell(value: Any, default: Any) -> str:
    parsed = parse_json_field(value, default)
    return json.dumps(parsed, separators=(",", ":"), ensure_ascii=False)


def _public_json_cell(value: Any, default: Any) -> str:
    parsed = parse_json_field(value, default)
    return json.dumps(public_value(parsed), separators=(",", ":"), ensure_ascii=False)


def _mirror_text(value: Any, *, limit: int) -> str:
    text = compact_text(redact_private_refs(value), limit=limit)
    cleaned = "".join(" " if (ord(ch) < 32 or 0x7F <= ord(ch) <= 0x9F) else ch for ch in text)
    return " ".join(cleaned.split())


def _csv_rows(rows: Iterable[Iterable[Any]]) -> str:
    buf = io.StringIO(newline="")
    writer = csv.writer(buf, lineterminator="\n")
    for row in rows:
        writer.writerow(["" if value is None else value for value in row])
    return buf.getvalue()


def _psql_script(script: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [
            str(settings.POSTGRES_PSQL),
            "-h",
            settings.POSTGRES_HOST,
            "-d",
            settings.POSTGRES_DB,
            "-v",
            "ON_ERROR_STOP=1",
            "-q",
            "-f",
            "-",
        ],
        input=script,
        text=True,
        capture_output=True,
        check=False,
    )


def _psql_lines(sql: str) -> Dict[str, Any]:
    proc = subprocess.run(
        [
            str(settings.POSTGRES_PSQL),
            "-h",
            settings.POSTGRES_HOST,
            "-d",
            settings.POSTGRES_DB,
            "-X",
            "-q",
            "-At",
            "-c",
            sql,
        ],
        text=True,
        capture_output=True,
        check=False,
    )
    return {
        "ok": proc.returncode == 0,
        "lines": [line for line in proc.stdout.splitlines() if line.strip()],
        "stderr": proc.stderr.strip(),
    }


def _schema_path() -> Path:
    return Path(__file__).resolve().parents[1] / "schema" / "postgres.sql"


def ensure_postgres_schema() -> Dict[str, Any]:
    if not settings.POSTGRES_PSQL.is_file():
        return {"ok": False, "backend": "postgres", "error": "psql_not_found", "path": str(settings.POSTGRES_PSQL)}
    schema_path = _schema_path()
    try:
        schema_sql = schema_path.read_text(encoding="utf-8")
    except OSError as exc:
        return {"ok": False, "backend": "postgres", "error": "schema_read_failed", "path": str(schema_path), "detail": str(exc)}
    proc = _psql_script(schema_sql)
    return {
        "ok": proc.returncode == 0,
        "backend": "postgres",
        "schema_path": str(schema_path),
        "stdout": proc.stdout.strip(),
        "stderr": proc.stderr.strip(),
    }


def _copy_upsert(table: str, columns: List[str], pk_columns: List[str], rows: List[Tuple[Any, ...]]) -> Dict[str, Any]:
    temp_table = f"tmp_{table}"
    update_columns = [col for col in columns if col not in pk_columns]
    assignments = ", ".join(f"{col}=EXCLUDED.{col}" for col in update_columns)
    col_list = ", ".join(columns)
    pk_list = ", ".join(pk_columns)
    copy_data = _csv_rows(rows)
    script = f"""BEGIN;
CREATE TEMP TABLE {temp_table} (LIKE {table} INCLUDING DEFAULTS) ON COMMIT DROP;
COPY {temp_table} ({col_list}) FROM STDIN WITH (FORMAT csv);
{copy_data}\\.
INSERT INTO {table} ({col_list})
SELECT {col_list} FROM {temp_table}
ON CONFLICT ({pk_list}) DO UPDATE SET {assignments};
COMMIT;
"""
    proc = _psql_script(script)
    return {"ok": proc.returncode == 0, "table": table, "rows": len(rows), "stdout": proc.stdout.strip(), "stderr": proc.stderr.strip()}


def _json_stdout(stdout: str) -> Dict[str, Any]:
    for line in reversed(stdout.splitlines()):
        line = line.strip()
        if not line:
            continue
        try:
            parsed = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(parsed, dict):
            return parsed
    return {}


def _copy_upsert_with_changes(table: str, columns: List[str], pk_columns: List[str], rows: List[Tuple[Any, ...]]) -> Dict[str, Any]:
    temp_table = f"tmp_{table}"
    update_columns = [col for col in columns if col not in pk_columns]
    assignments = ", ".join(f"{col}=EXCLUDED.{col}" for col in update_columns)
    col_list = ", ".join(columns)
    pk_list = ", ".join(pk_columns)
    join_clause = " AND ".join(f"dest.{col}=src.{col}" for col in pk_columns)
    missing_clause = " AND ".join(f"dest.{col} IS NULL" for col in pk_columns)
    update_clause = " OR ".join(f"dest.{col} IS DISTINCT FROM src.{col}" for col in update_columns) or "FALSE"
    copy_data = _csv_rows(rows)
    script = f"""\\pset tuples_only on
\\pset format unaligned
BEGIN;
CREATE TEMP TABLE {temp_table} (LIKE {table} INCLUDING DEFAULTS) ON COMMIT DROP;
COPY {temp_table} ({col_list}) FROM STDIN WITH (FORMAT csv);
{copy_data}\\.
SELECT json_build_object(
  'rows', (SELECT COUNT(*) FROM {temp_table}),
  'inserted', (
    SELECT COUNT(*)
    FROM {temp_table} src
    LEFT JOIN {table} dest ON {join_clause}
    WHERE {missing_clause}
  ),
  'updated', (
    SELECT COUNT(*)
    FROM {temp_table} src
    JOIN {table} dest ON {join_clause}
    WHERE {update_clause}
  )
)::text;
INSERT INTO {table} ({col_list})
SELECT {col_list} FROM {temp_table}
ON CONFLICT ({pk_list}) DO UPDATE SET {assignments};
COMMIT;
"""
    proc = _psql_script(script)
    metrics = _json_stdout(proc.stdout)
    rows_total = int(metrics.get("rows") or len(rows))
    inserted = int(metrics.get("inserted") or 0)
    updated = int(metrics.get("updated") or 0)
    return {
        "ok": proc.returncode == 0,
        "table": table,
        "rows": len(rows),
        "inserted": inserted,
        "updated": updated,
        "unchanged": max(0, rows_total - inserted - updated),
        "stdout": proc.stdout.strip(),
        "stderr": proc.stderr.strip(),
    }


def _delete_stale_rows(table: str, columns: List[str], pk_columns: List[str], rows: List[Tuple[Any, ...]]) -> Dict[str, Any]:
    temp_table = f"tmp_stale_{table}"
    pk_indexes = [columns.index(col) for col in pk_columns]
    key_rows = [tuple(row[idx] for idx in pk_indexes) for row in rows]
    pk_list = ", ".join(pk_columns)
    copy_data = _csv_rows(key_rows)
    join_clause = " AND ".join(f"dest.{col}=src.{col}" for col in pk_columns)
    delete_join_clause = " AND ".join(f"dest.{col}=doomed.{col}" for col in pk_columns)
    script = f"""\\pset tuples_only on
\\pset format unaligned
BEGIN;
CREATE TEMP TABLE {temp_table} AS SELECT {pk_list} FROM {table} WITH NO DATA;
COPY {temp_table} ({pk_list}) FROM STDIN WITH (FORMAT csv);
{copy_data}\\.
SELECT json_build_object(
  'deleted', (
    SELECT COUNT(*)
    FROM {table} dest
    WHERE NOT EXISTS (
      SELECT 1
      FROM {temp_table} src
      WHERE {join_clause}
    )
  )
)::text;
WITH doomed AS (
  SELECT {", ".join(f"dest.{col}" for col in pk_columns)}
  FROM {table} dest
  WHERE NOT EXISTS (
    SELECT 1
    FROM {temp_table} src
    WHERE {join_clause}
  )
)
DELETE FROM {table} dest
USING doomed
WHERE {delete_join_clause};
COMMIT;
"""
    proc = _psql_script(script)
    metrics = _json_stdout(proc.stdout)
    return {
        "ok": proc.returncode == 0,
        "table": table,
        "deleted": int(metrics.get("deleted") or 0),
        "stdout": proc.stdout.strip(),
        "stderr": proc.stderr.strip(),
    }


def _parse_time(value: Any) -> datetime | None:
    if value is None:
        return None
    if isinstance(value, (int, float)):
        try:
            return datetime.fromtimestamp(float(value), tz=timezone.utc)
        except (OSError, OverflowError, ValueError):
            return None
    text = str(value).strip()
    if not text:
        return None
    if text.endswith("Z"):
        text = f"{text[:-1]}+00:00"
    # Python 3.9 rejects PostgreSQL JSON timestamps with short fractional seconds
    # such as `.2-07:00`; normalize them to six digits before parsing.
    fractional = re.search(r"\.(\d+)([+-]\d{2}:\d{2})$", text)
    if fractional and len(fractional.group(1)) < 6:
        padded = fractional.group(1).ljust(6, "0")
        text = f"{text[:fractional.start()]}.{padded}{fractional.group(2)}"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _second_brain_latest_source_at(rows: Dict[str, List[Tuple[Any, ...]]]) -> str | None:
    latest: datetime | None = None
    for key in ("threads", "turns", "cards", "result_links", "wisdom_cards"):
        for row in rows.get(key, []):
            parsed = _parse_time(row[-1] if row else None)
            if parsed and (latest is None or parsed > latest):
                latest = parsed
    return latest.isoformat().replace("+00:00", "Z") if latest else None


def _source_lag_seconds(latest_source_at: str | None, *, finished_at: str) -> float | None:
    latest = _parse_time(latest_source_at)
    finished = _parse_time(finished_at)
    if not latest or not finished:
        return None
    return max(0.0, round((finished - latest).total_seconds(), 3))


def _failed_table_results(results: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    failed = []
    for item in results:
        if item.get("ok"):
            continue
        failed.append(
            {
                "table": item.get("table"),
                "rows": item.get("rows"),
                "deleted": item.get("deleted"),
                "stderr": compact_text(item.get("stderr", ""), limit=1200),
            }
        )
    return failed


def _record_second_brain_mirror_run(
    *,
    run_id: str,
    db_path: Path,
    source_hash: str,
    counts: Dict[str, int],
    change_counts: Dict[str, Any],
    failed_rows: List[Dict[str, Any]],
    status: str,
    started_at: str,
    finished_at: str,
    duration_seconds: float,
    latest_source_at: str | None,
    source_lag_seconds: float | None,
) -> Dict[str, Any]:
    run_rows = [
        (
            run_id,
            str(db_path),
            source_hash,
            json.dumps(counts, separators=(",", ":")),
            json.dumps(change_counts, separators=(",", ":")),
            json.dumps(failed_rows, separators=(",", ":")),
            status,
            duration_seconds,
            source_lag_seconds,
            latest_source_at,
            started_at,
            finished_at,
        )
    ]
    return _copy_upsert(
        "hapa_second_brain_mirror_runs",
        [
            "run_id",
            "source_db_path",
            "source_hash",
            "counts_json",
            "change_counts_json",
            "failed_rows_json",
            "status",
            "duration_seconds",
            "source_lag_seconds",
            "latest_source_at",
            "started_at",
            "finished_at",
        ],
        ["run_id"],
        run_rows,
    )


def _date_iso(value: Any) -> str | None:
    text = str(value or "").strip()
    if not text:
        return None
    try:
        return date.fromisoformat(text).isoformat()
    except ValueError:
        return None


def _week_start(value: Any) -> str | None:
    text = str(value or "").strip()
    if not text:
        return None
    try:
        year_text, week_text = text.split("-W", 1)
        return date.fromisocalendar(int(year_text), int(week_text), 1).isoformat()
    except (ValueError, TypeError):
        return None


def _month_start(value: Any) -> str | None:
    text = str(value or "").strip()
    if not text:
        return None
    try:
        year_text, month_text = text.split("-", 1)
        return date(int(year_text), int(month_text), 1).isoformat()
    except (ValueError, TypeError):
        return None


def _year_start(value: Any) -> str | None:
    text = str(value or "").strip()
    if not text:
        return None
    try:
        return date(int(text), 1, 1).isoformat()
    except ValueError:
        return None


def _end_of_month(start_iso: str) -> str:
    start = date.fromisoformat(start_iso)
    if start.month == 12:
        next_month = date(start.year + 1, 1, 1)
    else:
        next_month = date(start.year, start.month + 1, 1)
    return (next_month - timedelta(days=1)).isoformat()


def _decimal_cell(value: Any, default: str = "0") -> str:
    text = str(value or "").strip()
    return text if text else default


def _metric_operation(metric_id: str) -> str:
    if metric_id.startswith("average_"):
        return "average"
    if "_per_" in metric_id or metric_id.endswith("_ratio"):
        return "ratio"
    if metric_id.endswith("_share") or "share" in metric_id:
        return "share"
    if metric_id.endswith("_index") or "index" in metric_id:
        return "index"
    return "sum"


def _metric_source_id(source: str) -> str:
    return stable_id("metric-source", source or "unknown")


def _sql_literal(value: Any) -> str:
    return "'" + str(value).replace("'", "''") + "'"


def _replace_metric_source_facts(
    source_id: str,
    superseded_source_ids: List[str],
    metric_ids: List[str],
    columns: List[str],
    rows: List[Tuple[Any, ...]],
) -> Dict[str, Any]:
    temp_table = "tmp_hapa_metric_direct_facts"
    col_list = ", ".join(columns)
    assignments = ", ".join(f"{col}=EXCLUDED.{col}" for col in columns if col != "fact_id")
    copy_data = _csv_rows(rows)
    metric_list = ", ".join(_sql_literal(metric_id) for metric_id in metric_ids)
    superseded_list = ", ".join(_sql_literal(item) for item in superseded_source_ids)
    superseded_delete = ""
    if superseded_source_ids:
        superseded_delete = f"""
DELETE FROM hapa_metric_facts WHERE source_id IN ({superseded_list}) AND metric_id IN ({metric_list});
DELETE FROM hapa_metric_freshness WHERE source_id IN ({superseded_list}) AND metric_id IN ({metric_list});
"""
    script = f"""BEGIN;
CREATE TEMP TABLE {temp_table} (LIKE hapa_metric_facts INCLUDING DEFAULTS) ON COMMIT DROP;
COPY {temp_table} ({col_list}) FROM STDIN WITH (FORMAT csv);
{copy_data}\.
DELETE FROM hapa_metric_facts WHERE source_id = {_sql_literal(source_id)} AND metric_id IN ({metric_list});
{superseded_delete}
INSERT INTO hapa_metric_facts ({col_list})
SELECT {col_list} FROM {temp_table}
ON CONFLICT (fact_id) DO UPDATE SET {assignments};
COMMIT;
"""
    proc = _psql_script(script)
    return {
        "ok": proc.returncode == 0,
        "table": "hapa_metric_facts",
        "rows": len(rows),
        "source_id": source_id,
        "superseded_source_ids": superseded_source_ids,
        "metric_ids": metric_ids,
        "stdout": proc.stdout.strip(),
        "stderr": proc.stderr.strip(),
    }


def _activate_only_metric_definition(metric_ids: List[str], version: str) -> Dict[str, Any]:
    metric_list = ", ".join(_sql_literal(metric_id) for metric_id in metric_ids)
    proc = _psql_script(
        f"""UPDATE hapa_metric_definitions
SET active = (version = {_sql_literal(version)}), updated_at = now()
WHERE metric_id IN ({metric_list});
"""
    )
    return {
        "ok": proc.returncode == 0,
        "table": "hapa_metric_definitions",
        "metric_ids": metric_ids,
        "active_version": version,
        "stdout": proc.stdout.strip(),
        "stderr": proc.stderr.strip(),
    }


def _write_direct_metric_aggregates(
    *,
    source_id: str,
    source_system: str,
    source_type: str,
    source_ref: str,
    source_hash: str,
    adapter_name: str,
    adapter_version: str,
    privacy_level: str,
    declaration: Dict[str, Any],
    metric_specs: Dict[str, Dict[str, str]],
    aggregates: Dict[Tuple[str, str, str], Dict[str, Any]],
    rows_scanned: int,
    latest_source_at: str | None,
    started_at: str,
    finished_at: str,
) -> Dict[str, Any]:
    """Persist one direct aggregate source and make it the sole owner of its metrics."""
    metric_ids = list(metric_specs)
    definition_version = f"v2-direct-{adapter_version}"
    source_row = (
        source_id,
        source_system,
        source_type,
        source_ref,
        adapter_name,
        adapter_version,
        privacy_level,
        source_hash,
        json.dumps(declaration, separators=(",", ":"), ensure_ascii=False),
        finished_at,
        started_at,
        finished_at,
    )
    catalog_rows: List[Tuple[Any, ...]] = []
    definition_rows: List[Tuple[Any, ...]] = []
    for metric_id, spec in metric_specs.items():
        catalog_rows.append(
            (
                metric_id,
                spec["label"],
                spec["group"],
                spec["persona"],
                spec["entity"],
                spec["unit"],
                spec.get("operation", "sum"),
                "time_series",
                "hapa-overwind-node",
                spec["description"],
                None,
                "true",
                json.dumps({"source_adapter": adapter_name, "atomic_grain": "day"}, separators=(",", ":")),
                json.dumps({"source_id": source_id, "privacy": privacy_level}, separators=(",", ":")),
                started_at,
                finished_at,
            )
        )
        definition_rows.append(
            (
                f"{metric_id}-{definition_version}",
                metric_id,
                definition_version,
                spec.get("operation", "sum"),
                spec["description"],
                None,
                None,
                "daily_source_aggregate",
                "running_total",
                None,
                "canonical_source",
                json.dumps(declaration, separators=(",", ":"), ensure_ascii=False),
                "true",
                None,
                None,
            )
        )

    bucket_rows: Dict[str, Tuple[Any, ...]] = {}
    fact_rows: List[Tuple[Any, ...]] = []
    cumulative: Dict[Tuple[str, str], Decimal] = defaultdict(Decimal)
    latest_by_metric: Dict[str, str] = {}
    for (metric_id, observed_date, segment), aggregate in sorted(
        aggregates.items(), key=lambda item: (item[0][0], item[0][2], item[0][1])
    ):
        spec = metric_specs[metric_id]
        day = date.fromisoformat(observed_date)
        value = Decimal(str(aggregate.get("value") or 0))
        operation = spec.get("operation", "sum")
        if operation == "sum":
            cumulative[(metric_id, segment)] += value
        else:
            cumulative[(metric_id, segment)] = value
        confidence_count = max(1, int(aggregate.get("confidence_count") or 1))
        confidence = Decimal(str(aggregate.get("confidence_sum") or confidence_count)) / confidence_count
        week_start = (day - timedelta(days=day.weekday())).isoformat()
        month_start = day.replace(day=1).isoformat()
        bucket_id = f"metric-bucket-day-{observed_date}"
        bucket_rows[bucket_id] = (
            bucket_id,
            "day",
            observed_date,
            observed_date,
            observed_date,
            week_start,
            month_start,
            day.year,
            None,
            None,
            observed_date,
        )
        fact_rows.append(
            (
                stable_id("metric-fact", source_id, metric_id, observed_date, segment),
                metric_id,
                bucket_id,
                observed_date,
                "day",
                observed_date,
                week_start,
                month_start,
                day.year,
                spec["persona"],
                spec["entity"],
                None if segment == "total" else segment,
                segment,
                str(value),
                str(cumulative[(metric_id, segment)]),
                spec["unit"],
                operation,
                source_id,
                f"aggregate:{observed_date}:{segment}",
                str(round(confidence, 6)),
                "Canonical direct source aggregate.",
                json.dumps({"adapter": adapter_name, "raw_records_persisted": False}, separators=(",", ":")),
                f"{observed_date}T00:00:00Z",
            )
        )
        latest_by_metric[metric_id] = max(latest_by_metric.get(metric_id, observed_date), observed_date)

    freshness_rows = []
    for metric_id in metric_ids:
        latest = latest_by_metric.get(metric_id)
        latest_ts = f"{latest}T00:00:00Z" if latest else latest_source_at
        freshness_rows.append(
            (
                stable_id("metric-freshness", metric_id, source_id),
                metric_id,
                source_id,
                latest_ts,
                finished_at,
                _source_lag_seconds(latest_ts, finished_at=finished_at),
                "1.0",
                "false",
                "none",
                "current",
                json.dumps({"adapter": adapter_name, "rows_scanned": rows_scanned, "fact_count": sum(1 for fact in fact_rows if fact[1] == metric_id)}, separators=(",", ":")),
                finished_at,
            )
        )
    watermark_row = (
        stable_id("metric-watermark", source_id, adapter_name),
        source_id,
        adapter_name,
        json.dumps({"latest_source_at": latest_source_at, "source_hash": source_hash, "rows_scanned": rows_scanned}, separators=(",", ":")),
        started_at,
        finished_at,
        latest_source_at,
        rows_scanned,
        len(fact_rows),
        "completed",
        "none",
        finished_at,
    )
    outbox_row = (
        "direct_metric_source_refreshed",
        metric_ids[0] if metric_ids else None,
        None,
        json.dumps({"source_id": source_id, "adapter": adapter_name, "metrics": metric_ids, "facts": len(fact_rows), "generated_at": finished_at}, separators=(",", ":")),
        finished_at,
    )
    table_results = [
        _copy_upsert("hapa_metric_sources", [
            "source_id", "source_system", "source_type", "source_ref", "adapter_name", "adapter_version",
            "privacy_level", "source_hash", "source_metadata_json", "last_seen_at", "created_at", "updated_at",
        ], ["source_id"], [source_row]),
        _copy_upsert("hapa_metric_catalog", [
            "metric_id", "label", "metric_group", "persona_type", "entity_type", "unit", "default_operation",
            "chart_family", "owner", "description", "accent", "active", "definition_json", "source_policy_json",
            "created_at", "updated_at",
        ], ["metric_id"], catalog_rows),
        _copy_upsert("hapa_metric_definitions", [
            "definition_id", "metric_id", "version", "operation", "formula_text", "numerator_metric_id",
            "denominator_metric_id", "grain_strategy", "cumulative_strategy", "index_base_strategy", "confidence",
            "definition_json", "active", "effective_from", "effective_to",
        ], ["definition_id"], definition_rows),
        _activate_only_metric_definition(metric_ids, definition_version),
        _copy_upsert("hapa_metric_time_buckets", [
            "bucket_id", "grain", "bucket_start_date", "bucket_end_date", "period_day", "period_week",
            "period_month", "period_year", "trailing_unit", "trailing_count", "label",
        ], ["bucket_id"], list(bucket_rows.values())),
        _replace_metric_source_facts(source_id, ["hapa-productivity-dashboard-csv"], metric_ids, [
            "fact_id", "metric_id", "bucket_id", "observed_date", "bucket_grain", "period_day", "period_week",
            "period_month", "period_year", "persona_type", "entity_type", "entity_id", "segment", "value",
            "cumulative_value", "unit", "operation", "source_id", "source_row_ref", "confidence", "notes",
            "metadata_json", "observed_at",
        ], fact_rows),
        _copy_upsert("hapa_metric_watermarks", [
            "watermark_id", "source_id", "adapter_name", "cursor_json", "last_attempted_at", "last_success_at",
            "latest_source_at", "rows_scanned", "rows_changed", "status", "error_summary", "updated_at",
        ], ["watermark_id"], [watermark_row]),
        _copy_upsert("hapa_metric_freshness", [
            "freshness_id", "metric_id", "source_id", "last_value_at", "last_refresh_at", "lag_seconds",
            "completeness", "divergence_flag", "divergence_summary", "status", "evidence_json", "updated_at",
        ], ["freshness_id"], freshness_rows),
        _copy_upsert("hapa_metric_outbox", ["event_type", "metric_id", "fact_id", "payload", "created_at"], ["id"], [outbox_row]),
    ]
    return {
        "ok": all(result.get("ok") for result in table_results),
        "source_id": source_id,
        "adapter": adapter_name,
        "metrics": metric_ids,
        "rows_scanned": rows_scanned,
        "facts": len(fact_rows),
        "buckets": len(bucket_rows),
        "latest_source_at": latest_source_at,
        "tables": table_results,
    }


def _add_direct_aggregate(
    aggregates: Dict[Tuple[str, str, str], Dict[str, Any]],
    metric_id: str,
    observed_date: str | None,
    segment: str,
    value: Any,
    confidence: Any = 1,
) -> None:
    if not observed_date:
        return
    key = (metric_id, observed_date, str(segment or "total").strip() or "total")
    bucket = aggregates.setdefault(key, {"value": Decimal("0"), "confidence_sum": Decimal("0"), "confidence_count": 0})
    bucket["value"] += Decimal(str(value or 0))
    bucket["confidence_sum"] += Decimal(str(confidence or 0))
    bucket["confidence_count"] += 1


def _metric_event_date(value: Any) -> str | None:
    parsed = _parse_time(value)
    if not parsed:
        return None
    observed = parsed.date()
    today = date.today()
    if observed < MIN_REASONABLE_METRIC_DATE or observed > today + timedelta(days=1):
        return today.isoformat()
    return observed.isoformat()


def _max_iso_timestamp(current: str | None, value: Any) -> str | None:
    parsed = _parse_time(value)
    if not parsed:
        return current
    normalized = parsed.isoformat().replace("+00:00", "Z")
    return normalized if current is None or normalized > current else current


def sync_ai_spend_metrics(db_path: Path | str | None = None) -> Dict[str, Any]:
    started_at = _now_iso()
    path = Path(db_path) if db_path else settings.DEFAULT_AI_SPEND_DB
    if not path.is_file():
        return {"ok": False, "error": "ai_spend_db_not_found", "path": str(path)}
    schema = ensure_postgres_schema()
    if not schema.get("ok"):
        return {"ok": False, "error": "schema_apply_failed", "schema": schema}
    conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    try:
        rows = list(conn.execute("SELECT id, date, vendor, amount_usd, amount, confidence FROM transactions ORDER BY date, id"))
    finally:
        conn.close()
    confidence_map = {"high": Decimal("1"), "medium": Decimal("0.8"), "low": Decimal("0.6")}
    aggregates: Dict[Tuple[str, str, str], Dict[str, Any]] = {}
    latest_source_at: str | None = None
    for row in rows:
        observed_date = _metric_event_date(row["date"])
        amount = row["amount_usd"] if row["amount_usd"] is not None else row["amount"]
        confidence = confidence_map.get(str(row["confidence"] or "").lower(), Decimal("0.6"))
        _add_direct_aggregate(aggregates, "ai_spend_usd", observed_date, row["vendor"] or "unknown_vendor", amount, confidence)
        latest_source_at = _max_iso_timestamp(latest_source_at, row["date"])
    declaration = {
        "canonical_source": "AI Spend Ledger SQLite table transactions",
        "canonical_table": "transactions",
        "cursor_strategy": "date plus stable transaction id; idempotent daily vendor aggregate replacement",
        "watermark_fields": ["date", "id"],
        "confidence": "transaction confidence mapped high=1.0, medium=0.8, low=0.6",
        "redaction_boundary": "Receipt ids, Gmail message ids, notes, and raw receipt content never enter Overwind metrics.",
        "supersedes": ["hapa-productivity-dashboard-csv"],
    }
    fp = file_fingerprint(path, bytes_limit=1024 * 1024)
    return _write_direct_metric_aggregates(
        source_id="ai-spend-ledger-transactions",
        source_system="ai-spend-ledger",
        source_type="sqlite_table",
        source_ref=f"{path}#transactions",
        source_hash=fp.get("sha256", ""),
        adapter_name="ai-spend-ledger-metrics",
        adapter_version="spend-v1",
        privacy_level="private_financial_aggregate_publishable",
        declaration=declaration,
        metric_specs={
            "ai_spend_usd": {
                "label": "Amount Spent on Hapa/AI",
                "group": "Investment",
                "persona": "Human",
                "entity": "spend",
                "unit": "USD",
                "operation": "sum",
                "description": "Canonical AI Spend Ledger transaction amount in USD, aggregated daily by vendor.",
            }
        },
        aggregates=aggregates,
        rows_scanned=len(rows),
        latest_source_at=latest_source_at,
        started_at=started_at,
        finished_at=_now_iso(),
    )


def sync_second_brain_registry_metrics(db_path: Path | str | None = None) -> Dict[str, Any]:
    started_at = _now_iso()
    path = Path(db_path) if db_path else settings.DEFAULT_SECOND_BRAIN_DB
    if not path.is_file():
        return {"ok": False, "error": "second_brain_db_not_found", "path": str(path)}
    schema = ensure_postgres_schema()
    if not schema.get("ok"):
        return {"ok": False, "error": "schema_apply_failed", "schema": schema}
    conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    aggregates: Dict[Tuple[str, str, str], Dict[str, Any]] = {}
    rows_scanned = 0
    latest_source_at: str | None = None
    try:
        queries = [
            ("human_users", "SELECT actor_type AS segment, created_at AS event_at, updated_at FROM information_actors WHERE lower(actor_type)='human'", 1),
            ("hapa_cards", "SELECT kind AS segment, COALESCE(first_seen_at, created_at) AS event_at, updated_at FROM content_items WHERE source_system='hapa_cards'", 0.95),
            ("hapa_cards", "SELECT card_type AS segment, created_at AS event_at, updated_at FROM hapa_turn_cards", 1),
            ("hapa_cards", "SELECT card_type AS segment, created_at AS event_at, updated_at FROM turn_wisdom_cards", 1),
            ("wiki_article_count", "SELECT kind AS segment, COALESCE(first_seen_at, created_at) AS event_at, updated_at FROM content_items WHERE source_system='hapa_wiki'", 0.95),
            ("wiki_article_count", "SELECT article_type AS segment, created_at AS event_at, updated_at FROM wiki_articles", 1),
            ("nodes_created", "SELECT node_type AS segment, created_at AS event_at, updated_at FROM hapa_nodes", 1),
        ]
        for metric_id, sql, confidence in queries:
            for row in conn.execute(sql):
                rows_scanned += 1
                _add_direct_aggregate(aggregates, metric_id, _metric_event_date(row["event_at"]), row["segment"] or "unknown", 1, confidence)
                latest_source_at = _max_iso_timestamp(latest_source_at, row["updated_at"])
    finally:
        conn.close()
    declaration = {
        "canonical_source": "Second Brain registry tables",
        "canonical_tables": ["information_actors", "content_items", "hapa_turn_cards", "turn_wisdom_cards", "wiki_articles", "hapa_nodes"],
        "cursor_strategy": "maximum updated_at plus stable primary ids; idempotent daily aggregate replacement",
        "watermark_fields": ["updated_at", "primary_id"],
        "confidence": "1.0 for typed registries; 0.95 for indexed content_items",
        "redaction_boundary": "Only dates, types, and counts enter metrics; titles, bodies, source paths, and private content remain in Second Brain.",
        "supersedes": ["hapa-productivity-dashboard-csv"],
    }
    fp = file_fingerprint(path, bytes_limit=1024 * 1024)
    return _write_direct_metric_aggregates(
        source_id="second-brain-productivity-registries",
        source_system="hapa-second-brain",
        source_type="sqlite_registry_tables",
        source_ref=f"{path}#information_actors,content_items,hapa_turn_cards,turn_wisdom_cards,wiki_articles,hapa_nodes",
        source_hash=fp.get("sha256", ""),
        adapter_name="second-brain-registry-metrics",
        adapter_version="registry-v1",
        privacy_level="private_registry_aggregate_publishable",
        declaration=declaration,
        metric_specs={
            "human_users": {"label": "Human Users", "group": "People", "persona": "Human", "entity": "human_user", "unit": "users", "operation": "sum", "description": "Typed human actors in the canonical Second Brain actor registry."},
            "hapa_cards": {"label": "Hapa Cards", "group": "Knowledge Objects", "persona": "Hapa App", "entity": "card", "unit": "cards", "operation": "sum", "description": "Canonical indexed Hapa cards, turn cards, and wisdom cards by card type."},
            "wiki_article_count": {"label": "Wiki-article Count", "group": "Knowledge Objects", "persona": "Hapa App", "entity": "wiki_article", "unit": "articles", "operation": "sum", "description": "Canonical indexed wiki content and curated Second Brain wiki articles by type."},
            "nodes_created": {"label": "Nodes Created", "group": "Capability System", "persona": "Hapa App", "entity": "node", "unit": "nodes", "operation": "sum", "description": "Canonical typed Hapa nodes from the Second Brain node registry."},
        },
        aggregates=aggregates,
        rows_scanned=rows_scanned,
        latest_source_at=latest_source_at,
        started_at=started_at,
        finished_at=_now_iso(),
    )


def _skill_manifest_date(path: Path) -> str:
    try:
        head = path.read_text(encoding="utf-8", errors="ignore")[:5000]
    except OSError:
        head = ""
    for key in ("generated_at", "created_at", "created", "updated"):
        match = re.search(rf"(?m)^{key}:\s*[\"']?([^\"'\n]+)", head)
        if match:
            parsed = _metric_event_date(match.group(1).strip())
            if parsed:
                return parsed
    try:
        stat = path.stat()
        timestamp = getattr(stat, "st_birthtime", None) or stat.st_mtime
        return datetime.fromtimestamp(timestamp, tz=timezone.utc).date().isoformat()
    except OSError:
        return date.today().isoformat()


def sync_hapa_skill_registry_metrics(skill_roots: Iterable[Path] | None = None) -> Dict[str, Any]:
    started_at = _now_iso()
    roots = tuple(skill_roots or settings.DEFAULT_HAPA_SKILL_ROOTS)
    schema = ensure_postgres_schema()
    if not schema.get("ok"):
        return {"ok": False, "error": "schema_apply_failed", "schema": schema}
    manifests: Dict[str, Path] = {}
    for root in roots:
        if not root.is_dir():
            continue
        for path in sorted(root.glob("hapa-*/SKILL.md")):
            manifests.setdefault(path.parent.name, path)
    aggregates: Dict[Tuple[str, str, str], Dict[str, Any]] = {}
    digest = hashlib.sha256()
    latest_source_at: str | None = None
    skill_count = 0
    capability_count = 0
    for name, path in sorted(manifests.items()):
        metric_id = "capabilities_created" if name.startswith("hapa-capability-") else "skills_created"
        if metric_id == "capabilities_created":
            capability_count += 1
            segment = "capability_manifest"
        else:
            skill_count += 1
            segment = "agent_skill_manifest"
        _add_direct_aggregate(aggregates, metric_id, _skill_manifest_date(path), segment, 1, 1)
        try:
            stat = path.stat()
            latest_source_at = _max_iso_timestamp(latest_source_at, stat.st_mtime)
            digest.update(name.encode("utf-8"))
            digest.update(path.read_bytes())
        except OSError:
            continue
    declaration = {
        "canonical_source": "Installed Hapa Agent Skill manifests",
        "canonical_roots": [str(root) for root in roots],
        "canonical_record": "hapa-*/SKILL.md, deduplicated by skill directory name with .agents precedence",
        "cursor_strategy": "manifest mtime plus content hash; idempotent daily aggregate replacement",
        "watermark_fields": ["manifest_mtime", "content_hash", "skill_name"],
        "confidence": "1.0 for installed manifests",
        "redaction_boundary": "Only manifest identity class and date enter metrics; body text and local paths are not published.",
        "classification": "hapa-capability-* manifests count as capabilities; all other hapa-* manifests count as skills",
        "supersedes": ["hapa-productivity-dashboard-csv"],
    }
    result = _write_direct_metric_aggregates(
        source_id="installed-hapa-skill-manifests",
        source_system="hapa-agent-skills",
        source_type="filesystem_manifest_registry",
        source_ref=":".join(str(root) for root in roots),
        source_hash=digest.hexdigest(),
        adapter_name="hapa-skill-registry-metrics",
        adapter_version="skills-v1",
        privacy_level="private_paths_aggregate_publishable",
        declaration=declaration,
        metric_specs={
            "skills_created": {"label": "Skills Created", "group": "Capability System", "persona": "Agent", "entity": "skill", "unit": "skills", "operation": "sum", "description": "Installed reusable Hapa Agent Skill manifests, excluding capability route manifests."},
            "capabilities_created": {"label": "Capabilities Created", "group": "Capability System", "persona": "Agent", "entity": "capability", "unit": "capabilities", "operation": "sum", "description": "Installed canonical hapa-capability-* route manifests."},
        },
        aggregates=aggregates,
        rows_scanned=len(manifests),
        latest_source_at=latest_source_at,
        started_at=started_at,
        finished_at=_now_iso(),
    )
    result["skill_count"] = skill_count
    result["capability_count"] = capability_count
    return result


def sync_avatar_registry_metrics(index_path: Path | str | None = None) -> Dict[str, Any]:
    started_at = _now_iso()
    path = Path(index_path) if index_path else settings.DEFAULT_AVATAR_DASHBOARD_INDEX
    if not path.is_file():
        return {"ok": False, "error": "avatar_index_not_found", "path": str(path)}
    schema = ensure_postgres_schema()
    if not schema.get("ok"):
        return {"ok": False, "error": "schema_apply_failed", "schema": schema}
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        return {"ok": False, "error": "avatar_index_invalid", "detail": str(exc)}
    avatars = payload.get("avatars", []) if isinstance(payload, dict) else []
    avatars = avatars if isinstance(avatars, list) else []
    generated_at = payload.get("generatedAt") if isinstance(payload, dict) else None
    aggregates: Dict[Tuple[str, str, str], Dict[str, Any]] = {}
    latest_source_at: str | None = _max_iso_timestamp(None, generated_at)

    def timestamps(value: Any) -> Iterable[str]:
        if isinstance(value, dict):
            for key, nested in value.items():
                if key in {"createdAt", "modifiedAt", "latestModifiedAt"} and isinstance(nested, str):
                    yield nested
                else:
                    yield from timestamps(nested)
        elif isinstance(value, list):
            for nested in value:
                yield from timestamps(nested)

    for avatar in avatars:
        candidates = [parsed for value in timestamps(avatar) if (parsed := _parse_time(value))]
        created = min(candidates).date().isoformat() if candidates else _metric_event_date(generated_at) or date.today().isoformat()
        for candidate in candidates:
            latest_source_at = _max_iso_timestamp(latest_source_at, candidate.isoformat())
        segment = str(avatar.get("avatarType") or avatar.get("type") or "visual_avatar") if isinstance(avatar, dict) else "visual_avatar"
        _add_direct_aggregate(aggregates, "hapa_avatar_count", created, segment, 1, 1)
    declaration = {
        "canonical_source": "Hapa Avatar Dashboard avatar-index.json",
        "canonical_collection": "avatars",
        "cursor_strategy": "generatedAt plus file hash; idempotent per-avatar aggregate replacement",
        "watermark_fields": ["generatedAt", "file_hash", "avatar_id"],
        "confidence": "1.0 for indexed visual avatar records",
        "redaction_boundary": "Only avatar type and inferred first-asset date enter metrics; names, OCR, media paths, and dossier text are excluded.",
        "supersedes": ["hapa-productivity-dashboard-csv"],
    }
    fp = file_fingerprint(path, bytes_limit=1024 * 1024)
    return _write_direct_metric_aggregates(
        source_id="avatar-dashboard-productivity-registry",
        source_system="hapa-avatar-dashboard",
        source_type="json_registry",
        source_ref=f"{path}#avatars",
        source_hash=fp.get("sha256", ""),
        adapter_name="avatar-dashboard-registry-metrics",
        adapter_version="avatars-v1",
        privacy_level="private_media_index_aggregate_publishable",
        declaration=declaration,
        metric_specs={
            "hapa_avatar_count": {"label": "Hapa Avatar Count", "group": "People", "persona": "Avatar", "entity": "avatar", "unit": "avatars", "operation": "sum", "description": "Indexed visual Hapa avatars in Avatar Dashboard."}
        },
        aggregates=aggregates,
        rows_scanned=len(avatars),
        latest_source_at=latest_source_at,
        started_at=started_at,
        finished_at=_now_iso(),
    )


def sync_productivity_ratio_metrics() -> Dict[str, Any]:
    started_at = _now_iso()
    schema = ensure_postgres_schema()
    if not schema.get("ok"):
        return {"ok": False, "error": "schema_apply_failed", "schema": schema}
    base_metrics = ["hapa_turns", "nodes_created", "hapa_cards", "skills_created", "capabilities_created"]
    metric_list = ", ".join(_sql_literal(metric_id) for metric_id in base_metrics)
    query = _psql_lines(
        f"""
        SELECT row_to_json(metric_row)::text
        FROM (
          SELECT observed_date, metric_id, SUM(value)::text AS value
          FROM hapa_metric_facts
          WHERE metric_id IN ({metric_list})
            AND source_id <> 'hapa-productivity-dashboard-csv'
          GROUP BY observed_date, metric_id
          ORDER BY observed_date, metric_id
        ) metric_row
        """
    )
    if not query.get("ok"):
        return {"ok": False, "error": "ratio_source_query_failed", "stderr": query.get("stderr")}
    daily: Dict[str, Dict[str, Decimal]] = defaultdict(dict)
    for line in query["lines"]:
        row = json.loads(line)
        daily[str(row["observed_date"])][str(row["metric_id"])] = Decimal(str(row["value"]))
    running = {metric_id: Decimal("0") for metric_id in base_metrics}
    denominator_map = {
        "turns_per_node": "nodes_created",
        "turns_per_card": "hapa_cards",
        "turns_per_skill": "skills_created",
        "turns_per_capability": "capabilities_created",
    }
    aggregates: Dict[Tuple[str, str, str], Dict[str, Any]] = {}
    for observed_date in sorted(daily):
        for metric_id, value in daily[observed_date].items():
            running[metric_id] += value
        turns = running["hapa_turns"]
        for ratio_metric, denominator_metric in denominator_map.items():
            denominator = running[denominator_metric]
            if turns > 0 and denominator > 0:
                _add_direct_aggregate(aggregates, ratio_metric, observed_date, "total", turns / denominator, 1)
    digest = hashlib.sha256(json.dumps({day: {key: str(value) for key, value in values.items()} for day, values in sorted(daily.items())}, sort_keys=True).encode("utf-8")).hexdigest()
    latest_date = max(daily) if daily else None
    declaration = {
        "canonical_source": "Overwind direct metric facts derived from canonical source adapters",
        "canonical_metrics": base_metrics,
        "formula": "cumulative hapa_turns divided by cumulative denominator at each source-change date",
        "cursor_strategy": "source metric watermarks and deterministic source-fact hash",
        "watermark_fields": ["base_metric_latest_date", "source_fact_hash"],
        "confidence": "1.0 when all base facts are direct canonical aggregates",
        "redaction_boundary": "Derived aggregate ratios contain no raw source records or private paths.",
        "supersedes": ["hapa-productivity-dashboard-csv"],
    }
    specs = {
        "turns_per_node": {"label": "Hapa Turns / Node", "group": "Productivity Ratios", "persona": "Hapa App", "entity": "turn_density_node", "unit": "turns/node", "operation": "ratio", "description": "Cumulative canonical Hapa Turns divided by cumulative canonical Hapa nodes."},
        "turns_per_card": {"label": "Hapa Turns / Card", "group": "Productivity Ratios", "persona": "Hapa App", "entity": "turn_density_card", "unit": "turns/card", "operation": "ratio", "description": "Cumulative canonical Hapa Turns divided by cumulative canonical Hapa Cards."},
        "turns_per_skill": {"label": "Hapa Turns / Skill", "group": "Productivity Ratios", "persona": "Agent", "entity": "turn_density_skill", "unit": "turns/skill", "operation": "ratio", "description": "Cumulative canonical Hapa Turns divided by cumulative installed Hapa skills."},
        "turns_per_capability": {"label": "Hapa Turns / Capability", "group": "Productivity Ratios", "persona": "Agent", "entity": "turn_density_capability", "unit": "turns/capability", "operation": "ratio", "description": "Cumulative canonical Hapa Turns divided by cumulative installed Hapa capability routes."},
    }
    return _write_direct_metric_aggregates(
        source_id="overwind-productivity-ratios",
        source_system="hapa-overwind-node",
        source_type="derived_postgres_metrics",
        source_ref="postgres:hapa_metric_facts#direct-productivity-ratios",
        source_hash=digest,
        adapter_name="overwind-productivity-ratio-metrics",
        adapter_version="ratios-v1",
        privacy_level="aggregate_publishable",
        declaration=declaration,
        metric_specs=specs,
        aggregates=aggregates,
        rows_scanned=len(query["lines"]),
        latest_source_at=f"{latest_date}T00:00:00Z" if latest_date else None,
        started_at=started_at,
        finished_at=_now_iso(),
    )


def _discover_metric_file_roots(config: Dict[str, Any]) -> List[Dict[str, Any]]:
    roots: List[Dict[str, Any]] = []
    seen: set[str] = set()

    def add_root(label: str, path_value: Any, scope: str, method: str) -> None:
        path = Path(str(path_value)).expanduser()
        if not path.is_dir():
            return
        try:
            resolved = str(path.resolve())
        except OSError:
            resolved = str(path)
        if resolved in seen:
            return
        seen.add(resolved)
        roots.append({"label": label or path.name, "path": path, "resolved": resolved, "scope": scope, "method": method})

    for row in config.get("explicit_roots", []):
        if isinstance(row, dict):
            add_root(str(row.get("label") or ""), row.get("path"), str(row.get("scope") or "ecosystem_repo"), "explicit_config")
    discovery = config.get("repository_discovery") or {}
    parent = Path(str(discovery.get("parent") or "")).expanduser()
    contains = str(discovery.get("name_contains") or "hapa").lower()
    markers = [str(value) for value in discovery.get("required_markers", [])]
    suffixes = tuple(str(value).lower() for value in config.get("exclude_root_suffixes", []))
    if parent.is_dir():
        for path in sorted(parent.iterdir(), key=lambda item: item.name.lower()):
            if not path.is_dir() or contains not in path.name.lower() or path.name.lower().endswith(suffixes):
                continue
            if markers and not any((path / marker).exists() for marker in markers):
                continue
            add_root(path.name, path, str(discovery.get("scope") or "ecosystem_repo"), "desktop_marker_discovery")
    return roots


def sync_metric_file_index(config_path: Path | str | None = None) -> Dict[str, Any]:
    started_perf = perf_counter()
    started_at = _now_iso()
    path = Path(config_path) if config_path else settings.DEFAULT_PRODUCTIVITY_METRIC_ROOT_CONFIG
    if not path.is_file():
        return {"ok": False, "error": "metric_root_config_not_found", "path": str(path)}
    try:
        config = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        return {"ok": False, "error": "metric_root_config_invalid", "detail": str(exc)}
    schema = ensure_postgres_schema()
    if not schema.get("ok"):
        return {"ok": False, "error": "schema_apply_failed", "schema": schema}
    roots = _discover_metric_file_roots(config)
    exclude_names = set(str(value) for value in config.get("exclude_directory_names", []))
    exclude_suffixes = tuple(str(value).lower() for value in config.get("exclude_root_suffixes", []))
    max_text_bytes = int(config.get("max_text_file_bytes") or 4 * 1024 * 1024)
    source_id = "hapa-indexed-file-roots"
    adapter_name = "hapa-indexed-file-metrics"
    config_fp = file_fingerprint(path, bytes_limit=1024 * 1024)
    declaration = {
        "canonical_source": "Declared Hapa filesystem root registry and indexed file metadata",
        "root_config": str(path),
        "root_discovery": config.get("repository_discovery"),
        "cursor_strategy": "root registry plus per-file relative path, size, mtime, and text hash; idempotent full index replacement",
        "watermark_fields": ["root_registry_hash", "relative_path", "source_modified_at", "byte_size", "content_hash"],
        "confidence": "1.0 for file counts and byte sizes; 0.95 for text line/word classification",
        "redaction_boundary": "Root paths and relative paths stay in private Postgres index; dashboard facts contain root labels and aggregate statistics only.",
        "exclusions": sorted(exclude_names),
        "supersedes": ["hapa-productivity-dashboard-csv"],
    }
    source_row = (
        source_id,
        "hapa-filesystem-index",
        "indexed_root_registry",
        str(path),
        adapter_name,
        "files-v1",
        "private_paths_aggregate_publishable",
        config_fp.get("sha256", ""),
        json.dumps(declaration, separators=(",", ":"), ensure_ascii=False),
        started_at,
        started_at,
        started_at,
    )
    source_result = _copy_upsert("hapa_metric_sources", [
        "source_id", "source_system", "source_type", "source_ref", "adapter_name", "adapter_version",
        "privacy_level", "source_hash", "source_metadata_json", "last_seen_at", "created_at", "updated_at",
    ], ["source_id"], [source_row])
    if not source_result.get("ok"):
        return {"ok": False, "error": "file_index_source_write_failed", "source": source_result}

    root_rows: List[Tuple[Any, ...]] = []
    file_rows: List[Tuple[Any, ...]] = []
    aggregates: Dict[Tuple[str, str, str], Dict[str, Any]] = {}
    latest_source_at: str | None = None
    scan_errors: List[Dict[str, str]] = []
    for root in roots:
        root_path: Path = root["path"]
        root_id = stable_id("metric-root", root["resolved"])
        root_file_count = 0
        root_total_bytes = 0
        root_latest: str | None = None
        for dirpath, dirnames, filenames in os.walk(root_path, topdown=True, followlinks=False):
            dirnames[:] = [
                name for name in dirnames
                if name not in exclude_names and not name.lower().endswith(exclude_suffixes)
            ]
            current = Path(dirpath)
            for filename in filenames:
                file_path = current / filename
                try:
                    if file_path.is_symlink() or not file_path.is_file():
                        continue
                    stat = file_path.stat()
                    relative = str(file_path.relative_to(root_path))
                except OSError as exc:
                    scan_errors.append({"root": root["label"], "file": filename, "error": str(exc)})
                    continue
                extension = file_path.suffix.lower()
                is_document = extension in DOC_EXTS
                is_code = extension in CODE_EXTS
                is_media = extension in MEDIA_EXTS
                if is_media:
                    file_kind = "media"
                    media_kind = "image" if extension in IMAGE_EXTS else "video" if extension in VIDEO_EXTS else "audio" if extension in AUDIO_EXTS else "model"
                elif is_code:
                    file_kind = "code"
                    media_kind = None
                elif is_document:
                    file_kind = "document"
                    media_kind = None
                else:
                    file_kind = "data"
                    media_kind = None
                line_count = 0
                word_count = 0
                content_hash = ""
                if (is_document or is_code) and stat.st_size <= max_text_bytes:
                    try:
                        raw = file_path.read_bytes()
                        content_hash = hashlib.sha256(raw).hexdigest()
                        text = raw.decode("utf-8", errors="ignore")
                        line_count = len(text.splitlines())
                        word_count = len(WORD_RE.findall(text))
                    except OSError as exc:
                        scan_errors.append({"root": root["label"], "file": relative, "error": str(exc)})
                created_ts = getattr(stat, "st_birthtime", None) or stat.st_mtime
                created_at = datetime.fromtimestamp(created_ts, tz=timezone.utc).isoformat().replace("+00:00", "Z")
                modified_at = datetime.fromtimestamp(stat.st_mtime, tz=timezone.utc).isoformat().replace("+00:00", "Z")
                event_date = _metric_event_date(created_at)
                root_file_count += 1
                root_total_bytes += stat.st_size
                root_latest = _max_iso_timestamp(root_latest, modified_at)
                latest_source_at = _max_iso_timestamp(latest_source_at, modified_at)
                file_rows.append(
                    (
                        stable_id("metric-file", root_id, relative), root_id, relative, extension, file_kind,
                        "true" if is_document else "false", "true" if is_code else "false", "true" if is_media else "false",
                        media_kind, stat.st_size, line_count, word_count, created_at, modified_at, content_hash or None,
                        json.dumps({"root_scope": root["scope"]}, separators=(",", ":")), started_at,
                    )
                )
                segment = root["label"]
                _add_direct_aggregate(aggregates, "total_memory_footprint_bytes", event_date, segment, stat.st_size, 1)
                if is_media:
                    _add_direct_aggregate(aggregates, "media_size_bytes", event_date, segment, stat.st_size, 1)
                    if media_kind == "image":
                        _add_direct_aggregate(aggregates, "image_count", event_date, segment, 1, 1)
                    elif media_kind == "video":
                        _add_direct_aggregate(aggregates, "video_count", event_date, segment, 1, 1)
                else:
                    _add_direct_aggregate(aggregates, "data_size_bytes", event_date, segment, stat.st_size, 1)
                if is_code:
                    _add_direct_aggregate(aggregates, "lines_of_code", event_date, segment, line_count, 0.95)
                if is_document:
                    _add_direct_aggregate(aggregates, "documentation_files", event_date, segment, 1, 0.95)
                    _add_direct_aggregate(aggregates, "documentation_word_count", event_date, segment, word_count, 0.95)
                if root["scope"] == "hapa_repo":
                    _add_direct_aggregate(aggregates, "hapa_repo_size_bytes", event_date, "hapa", stat.st_size, 1)
                    if is_code:
                        _add_direct_aggregate(aggregates, "hapa_repo_lines_of_code", event_date, "hapa", line_count, 0.95)
                    if is_document:
                        _add_direct_aggregate(aggregates, "hapa_repo_documentation_files", event_date, "hapa", 1, 0.95)
                        _add_direct_aggregate(aggregates, "hapa_repo_documentation_word_count", event_date, "hapa", word_count, 0.95)
                        _add_direct_aggregate(aggregates, "hapa_repo_documentation_size_bytes", event_date, "hapa", stat.st_size, 1)
                if root["scope"] == "supporting_docs" and is_document:
                    _add_direct_aggregate(aggregates, "supporting_documentation_files", event_date, segment, 1, 0.95)
                    _add_direct_aggregate(aggregates, "supporting_documentation_word_count", event_date, segment, word_count, 0.95)
                    _add_direct_aggregate(aggregates, "supporting_documentation_size_bytes", event_date, segment, stat.st_size, 1)
                if root["scope"] == "second_brain":
                    _add_direct_aggregate(aggregates, "second_brain_size_bytes", event_date, "Hapa Second Brain", stat.st_size, 1)
        root_rows.append(
            (
                root_id, source_id, root["label"], str(root_path), root["scope"], root["method"],
                json.dumps(sorted(exclude_names), separators=(",", ":")), root_file_count, root_total_bytes,
                root_latest, "indexed", json.dumps({"resolved_path_hash": hashlib.sha256(root["resolved"].encode("utf-8")).hexdigest()}, separators=(",", ":")),
                started_at, started_at, started_at,
            )
        )

    delete_result = _psql_script(f"DELETE FROM hapa_metric_file_roots WHERE source_id={_sql_literal(source_id)};")
    root_result = _copy_upsert("hapa_metric_file_roots", [
        "root_id", "source_id", "root_label", "root_path", "root_scope", "discovery_method", "exclude_names_json",
        "file_count", "total_bytes", "latest_file_at", "status", "metadata_json", "last_indexed_at", "created_at", "updated_at",
    ], ["root_id"], root_rows)
    file_result = _copy_upsert_batched("hapa_metric_file_index", [
        "file_id", "root_id", "relative_path", "extension", "file_kind", "is_document", "is_code", "is_media",
        "media_kind", "byte_size", "line_count", "word_count", "source_created_at", "source_modified_at", "content_hash",
        "metadata_json", "indexed_at",
    ], ["file_id"], file_rows, batch_size=10000)
    index_ok = delete_result.returncode == 0 and root_result.get("ok") and file_result.get("ok")
    if not index_ok:
        return {
            "ok": False,
            "error": "file_index_write_failed",
            "delete_stderr": delete_result.stderr.strip(),
            "roots": root_result,
            "files": file_result,
        }
    specs = {
        "image_count": {"label": "Image Count", "group": "Media", "persona": "Hapa App", "entity": "image_asset", "unit": "images", "operation": "sum", "description": "Indexed image files across declared Hapa roots."},
        "video_count": {"label": "Video Count", "group": "Media", "persona": "Hapa App", "entity": "video_asset", "unit": "videos", "operation": "sum", "description": "Indexed video files across declared Hapa roots."},
        "second_brain_size_bytes": {"label": "Second Brain Size", "group": "Memory Footprint", "persona": "Hapa App", "entity": "second_brain_storage", "unit": "bytes", "operation": "sum", "description": "Indexed byte size of the declared Hapa Second Brain root."},
        "documentation_files": {"label": "Hapa Documentation Files", "group": "Documentation", "persona": "Hapa App", "entity": "documentation", "unit": "files", "operation": "sum", "description": "Indexed documentation files across declared Hapa roots."},
        "documentation_word_count": {"label": "Hapa Documentation Wordcount", "group": "Documentation", "persona": "Hapa App", "entity": "documentation_words", "unit": "words", "operation": "sum", "description": "Deterministic word count of indexed documentation files."},
        "hapa_repo_lines_of_code": {"label": "Hapa Repository Lines of Code", "group": "Repository Shape", "persona": "Hapa App", "entity": "hapa_repo_code", "unit": "lines", "operation": "sum", "description": "Indexed source lines under the canonical Hapa front-door repository."},
        "hapa_repo_size_bytes": {"label": "Hapa Repository Size", "group": "Repository Shape", "persona": "Hapa App", "entity": "hapa_repo_storage", "unit": "bytes", "operation": "sum", "description": "Indexed byte size of the canonical Hapa front-door repository."},
        "hapa_repo_documentation_files": {"label": "Hapa Repository Documentation Count", "group": "Repository Shape", "persona": "Hapa App", "entity": "hapa_repo_documentation", "unit": "files", "operation": "sum", "description": "Indexed documentation file count in the canonical Hapa repository."},
        "hapa_repo_documentation_word_count": {"label": "Hapa Repository Documentation Wordcount", "group": "Repository Shape", "persona": "Hapa App", "entity": "hapa_repo_documentation_words", "unit": "words", "operation": "sum", "description": "Indexed documentation word count in the canonical Hapa repository."},
        "hapa_repo_documentation_size_bytes": {"label": "Hapa Repository Documentation Size", "group": "Repository Shape", "persona": "Hapa App", "entity": "hapa_repo_documentation_storage", "unit": "bytes", "operation": "sum", "description": "Indexed documentation bytes in the canonical Hapa repository."},
        "supporting_documentation_files": {"label": "Supporting Documentation Count", "group": "Repository Shape", "persona": "Hapa App", "entity": "supporting_documentation", "unit": "files", "operation": "sum", "description": "Indexed supporting documentation files outside the canonical Hapa repository."},
        "supporting_documentation_word_count": {"label": "Supporting Documentation Wordcount", "group": "Repository Shape", "persona": "Hapa App", "entity": "supporting_documentation_words", "unit": "words", "operation": "sum", "description": "Indexed supporting documentation word count outside the canonical Hapa repository."},
        "supporting_documentation_size_bytes": {"label": "Supporting Documentation Size", "group": "Repository Shape", "persona": "Hapa App", "entity": "supporting_documentation_storage", "unit": "bytes", "operation": "sum", "description": "Indexed supporting documentation bytes outside the canonical Hapa repository."},
        "lines_of_code": {"label": "Lines of Code in Hapa Ecosystem", "group": "Code", "persona": "Hapa App", "entity": "code", "unit": "lines", "operation": "sum", "description": "Indexed source lines across declared Hapa ecosystem repositories."},
        "data_size_bytes": {"label": "Size of Hapa Data, excluding Media Assets", "group": "Memory Footprint", "persona": "Hapa App", "entity": "data_storage", "unit": "bytes", "operation": "sum", "description": "Indexed non-media bytes across declared Hapa roots."},
        "media_size_bytes": {"label": "Size of Hapa Media Assets", "group": "Memory Footprint", "persona": "Hapa App", "entity": "media_storage", "unit": "bytes", "operation": "sum", "description": "Indexed media bytes across declared Hapa roots."},
        "total_memory_footprint_bytes": {"label": "Total Size of Hapa Memory Footprint", "group": "Memory Footprint", "persona": "Hapa App", "entity": "total_storage", "unit": "bytes", "operation": "sum", "description": "Indexed total bytes across declared Hapa roots."},
    }
    metrics_result = _write_direct_metric_aggregates(
        source_id=source_id,
        source_system="hapa-filesystem-index",
        source_type="indexed_root_registry",
        source_ref=str(path),
        source_hash=config_fp.get("sha256", ""),
        adapter_name=adapter_name,
        adapter_version="files-v1",
        privacy_level="private_paths_aggregate_publishable",
        declaration=declaration,
        metric_specs=specs,
        aggregates=aggregates,
        rows_scanned=len(file_rows),
        latest_source_at=latest_source_at,
        started_at=started_at,
        finished_at=_now_iso(),
    )
    return {
        "ok": metrics_result.get("ok", False),
        "source_id": source_id,
        "root_config": str(path),
        "roots": len(root_rows),
        "files": len(file_rows),
        "bytes": sum(row[8] for row in root_rows),
        "scan_error_count": len(scan_errors),
        "scan_errors": scan_errors[:20],
        "index": {"source": source_result, "roots": root_result, "files": file_result},
        "metrics": metrics_result,
        "duration_seconds": round(perf_counter() - started_perf, 3),
    }


def sync_direct_productivity_sources() -> Dict[str, Any]:
    started_perf = perf_counter()
    started_at = _now_iso()
    results = {
        "turns": sync_second_brain_turn_metrics(),
        "spend": sync_ai_spend_metrics(),
        "second_brain_registries": sync_second_brain_registry_metrics(),
        "skill_registries": sync_hapa_skill_registry_metrics(),
        "avatar_registry": sync_avatar_registry_metrics(),
    }
    results["productivity_ratios"] = sync_productivity_ratio_metrics()
    results["file_index"] = sync_metric_file_index()
    results["definition_cards"] = sync_metric_definition_cards()
    report = {
        "ok": all(result.get("ok") for result in results.values()),
        "schema": "hapa.overwind.direct-productivity-sources.v1",
        "started_at": started_at,
        "finished_at": _now_iso(),
        "duration_seconds": round(perf_counter() - started_perf, 3),
        "sources": results,
    }
    report_dir = settings.DATA_DIR / "metrics-source-runs"
    try:
        report_dir.mkdir(parents=True, exist_ok=True)
        run_id = stable_id("metrics-source-run", started_at)
        report_path = report_dir / f"{run_id}.json"
        report_path.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        (report_dir / "latest.json").write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        report["run_id"] = run_id
        report["report_path"] = str(report_path)
        report["latest_report_path"] = str(report_dir / "latest.json")
    except OSError as exc:
        report["report_write_error"] = str(exc)
    return report


def sync_metric_definition_cards() -> Dict[str, Any]:
    """Mirror active metric definitions into durable, discoverable card-like records."""
    from .metrics import metrics_catalog

    schema = ensure_postgres_schema()
    if not schema.get("ok"):
        return schema
    metrics = metrics_catalog().get("metrics", [])
    now = _now_iso()
    rows = []
    for metric in metrics:
        metric_id = metric["metric_id"]
        source_id = str((metric.get("source_policy_json") or {}).get("source_id") or "") or None
        version = str(metric.get("definition_version") or "v1")
        content = public_value({
            "metric_id": metric_id, "label": metric.get("label"), "metric_group": metric.get("metric_group"),
            "persona_type": metric.get("persona_type"), "entity_type": metric.get("entity_type"), "unit": metric.get("unit"),
            "operation": metric.get("definition_operation") or metric.get("default_operation"),
            "chart_family": metric.get("chart_family"), "description": metric.get("description"),
            "formula_text": metric.get("formula_text"), "grain_strategy": metric.get("grain_strategy"),
            "cumulative_strategy": metric.get("cumulative_strategy"), "definition": metric.get("operation_definition_json") or {},
        })
        provenance = {"record_owner": "hapa-overwind-node", "canonical_backend": "postgres", "source_id": source_id,
                      "definition_version": version, "universal_card_plane_status": "card_like_pre_cutover"}
        rows.append((
            f"hapa-metric-definition-{metric_id}", metric_id, "metric_definition", metric.get("label") or metric_id,
            metric.get("description") or metric.get("formula_text") or "", metric.get("owner") or "hapa-overwind-node",
            "active", version, metric.get("unit") or "count",
            metric.get("definition_operation") or metric.get("default_operation") or "sum",
            metric.get("chart_family") or "time_series", source_id, metric.get("definition_confidence") or "derived",
            json.dumps(content, separators=(",", ":"), ensure_ascii=False), json.dumps(provenance, separators=(",", ":")), now, now,
        ))
    result = _copy_upsert("hapa_metric_definition_cards", [
        "card_id", "metric_id", "card_type", "title", "summary", "owner", "status", "version", "unit", "operation",
        "chart_family", "source_id", "confidence", "content_json", "provenance_json", "created_at", "updated_at",
    ], ["card_id"], rows)
    return {"ok": result.get("ok", False), "backend": "postgres", "schema": "hapa.metrics.definition-cards.v1",
            "cards": len(rows), "table": "hapa_metric_definition_cards", "write": result}


def import_productivity_metrics_csv(csv_path: Path | str | None = None, *, limit: int = 0) -> Dict[str, Any]:
    started_perf = perf_counter()
    path = Path(csv_path) if csv_path else settings.DEFAULT_PRODUCTIVITY_METRICS_CSV
    if not path.is_file():
        return {"ok": False, "backend": "postgres", "error": "productivity_metrics_csv_not_found", "path": str(path)}
    if not settings.POSTGRES_PSQL.is_file():
        return {"ok": False, "backend": "postgres", "error": "psql_not_found", "path": str(settings.POSTGRES_PSQL)}
    schema = ensure_postgres_schema()
    if not schema.get("ok"):
        return {"ok": False, "backend": "postgres", "error": "schema_apply_failed", "schema": schema}

    started_at = _now_iso()
    with path.open("r", encoding="utf-8", newline="") as handle:
        source_rows = list(csv.DictReader(handle))
    source_rows = [row for row in source_rows if str(row.get("metric_id") or "").strip() not in DIRECT_SOURCE_METRIC_IDS]
    if limit > 0:
        source_rows = source_rows[:limit]

    source_fp = file_fingerprint(path, bytes_limit=1024 * 1024)
    source_id = "hapa-productivity-dashboard-csv"
    source_row = (
        source_id,
        "hapa-productivity-metrics-dashboard",
        "compatibility_csv_export",
        str(path),
        "productivity-metrics-csv-import",
        "v1",
        "private",
        source_fp.get("sha256", ""),
        json.dumps(
            {
                "canonical_source": "Static dashboard compatibility CSV export",
                "cursor_strategy": "file mtime plus SHA-256 and row count",
                "confidence": "Inherited from each compatibility row; never preferred over direct adapters",
                "redaction_boundary": "Compatibility import excludes every metric with a direct owner; static export contains aggregate rows only.",
                "bytes": source_fp.get("bytes", 0),
                "mtime": source_fp.get("mtime"),
                "limit": limit,
            },
            separators=(",", ":"),
        ),
        started_at,
        started_at,
        started_at,
    )

    metric_seen: Dict[str, Dict[str, Any]] = {}
    bucket_rows: Dict[str, Tuple[Any, ...]] = {}
    fact_rows: List[Tuple[Any, ...]] = []
    latest_by_metric: Dict[str, str] = {}

    for index, row in enumerate(source_rows, start=1):
        metric_id = str(row.get("metric_id") or "").strip()
        observed_date = _date_iso(row.get("date"))
        if not metric_id or not observed_date:
            continue
        operation = _metric_operation(metric_id)
        metric_seen.setdefault(
            metric_id,
            {
                "metric_id": metric_id,
                "label": str(row.get("metric_label") or metric_id).strip(),
                "metric_group": str(row.get("metric_group") or "Uncategorized").strip(),
                "persona_type": str(row.get("persona_type") or "Hapa App").strip(),
                "entity_type": str(row.get("entity_type") or "metric").strip(),
                "unit": str(row.get("unit") or "count").strip(),
                "operation": operation,
                "source_fields": set(),
                "notes": set(),
            },
        )
        metric_seen[metric_id]["source_fields"].add(str(row.get("source") or "").strip())
        if row.get("notes"):
            metric_seen[metric_id]["notes"].add(str(row.get("notes")).strip())

        day_bucket_id = f"metric-bucket-day-{observed_date}"
        bucket_rows[day_bucket_id] = (
            day_bucket_id,
            "day",
            observed_date,
            observed_date,
            observed_date,
            _week_start(row.get("period_week")),
            _month_start(row.get("period_month")),
            int(row.get("period_year") or observed_date[:4]),
            None,
            None,
            observed_date,
        )

        week_start = _week_start(row.get("period_week"))
        if week_start:
            week_bucket_id = f"metric-bucket-week-{row.get('period_week')}"
            bucket_rows[week_bucket_id] = (
                week_bucket_id,
                "week",
                week_start,
                (date.fromisoformat(week_start) + timedelta(days=6)).isoformat(),
                None,
                week_start,
                _month_start(row.get("period_month")),
                int(row.get("period_year") or week_start[:4]),
                None,
                None,
                str(row.get("period_week") or ""),
            )

        month_start = _month_start(row.get("period_month"))
        if month_start:
            month_bucket_id = f"metric-bucket-month-{row.get('period_month')}"
            bucket_rows[month_bucket_id] = (
                month_bucket_id,
                "month",
                month_start,
                _end_of_month(month_start),
                None,
                None,
                month_start,
                int(row.get("period_year") or month_start[:4]),
                None,
                None,
                str(row.get("period_month") or ""),
            )

        year_start = _year_start(row.get("period_year"))
        if year_start:
            year_bucket_id = f"metric-bucket-year-{row.get('period_year')}"
            bucket_rows[year_bucket_id] = (
                year_bucket_id,
                "year",
                year_start,
                date(int(row.get("period_year") or year_start[:4]), 12, 31).isoformat(),
                None,
                None,
                None,
                int(row.get("period_year") or year_start[:4]),
                None,
                None,
                str(row.get("period_year") or ""),
            )

        segment = str(row.get("segment") or "all").strip() or "all"
        row_source = str(row.get("source") or "").strip()
        entity_id = segment if segment != "all" else None
        fact_id = stable_id(
            "metric-fact",
            source_id,
            metric_id,
            observed_date,
            row.get("period_day"),
            row.get("period_week"),
            row.get("period_month"),
            row.get("period_year"),
            row.get("persona_type"),
            row.get("entity_type"),
            segment,
            row_source,
        )
        metadata = {
            "csv_line": index + 1,
            "metric_label": row.get("metric_label"),
            "row_source": row_source,
            "compatibility_import": True,
        }
        fact_rows.append(
            (
                fact_id,
                metric_id,
                day_bucket_id,
                observed_date,
                "day",
                observed_date,
                week_start,
                month_start,
                int(row.get("period_year") or observed_date[:4]),
                str(row.get("persona_type") or "").strip(),
                str(row.get("entity_type") or "").strip(),
                entity_id,
                segment,
                _decimal_cell(row.get("value")),
                _decimal_cell(row.get("cumulative_value"), default=""),
                str(row.get("unit") or "").strip(),
                operation,
                source_id,
                f"csv:{index + 1}",
                _decimal_cell(row.get("confidence"), default="1"),
                str(row.get("notes") or "no notes").strip(),
                json.dumps(metadata, separators=(",", ":"), ensure_ascii=False),
                f"{observed_date}T00:00:00Z",
            )
        )
        latest_by_metric[metric_id] = max(latest_by_metric.get(metric_id, observed_date), observed_date)

    catalog_rows = []
    definition_rows = []
    freshness_rows = []
    for metric_id, info in sorted(metric_seen.items()):
        operation = info["operation"]
        notes = sorted(note for note in info["notes"] if note)
        row_sources = sorted(source for source in info["source_fields"] if source)
        catalog_rows.append(
            (
                metric_id,
                info["label"],
                info["metric_group"],
                info["persona_type"],
                info["entity_type"],
                info["unit"],
                operation,
                "time_series",
                "hapa-productivity-metrics-dashboard",
                notes[0] if notes else "Compatibility import from consolidated_metrics.csv.",
                None,
                "true",
                json.dumps({"compatibility_sources": row_sources[:20], "notes": notes[:5]}, separators=(",", ":"), ensure_ascii=False),
                json.dumps({"privacy_level": "aggregate_private", "source_id": source_id}, separators=(",", ":")),
                started_at,
                started_at,
            )
        )
        definition_rows.append(
            (
                f"{metric_id}-v1",
                metric_id,
                "v1",
                operation,
                f"Compatibility import from consolidated_metrics.csv; replace with direct Overwind source adapter formula for {metric_id}.",
                None,
                None,
                "precomputed_daily_fact",
                "precomputed_or_running_total",
                "base_100_when_indexed" if operation == "index" else None,
                "compatibility_import",
                json.dumps({"source_id": source_id, "row_sources": row_sources[:20]}, separators=(",", ":"), ensure_ascii=False),
                "true",
                None,
                None,
            )
        )
        latest = latest_by_metric.get(metric_id)
        latest_ts = f"{latest}T00:00:00Z" if latest else None
        freshness_rows.append(
            (
                stable_id("metric-freshness", metric_id, source_id),
                metric_id,
                source_id,
                latest_ts,
                started_at,
                _source_lag_seconds(latest_ts, finished_at=started_at) if latest_ts else None,
                "1.0",
                "false",
                "none",
                "snapshot_imported",
                json.dumps({"compatibility_import": True, "rows": sum(1 for fact in fact_rows if fact[1] == metric_id)}, separators=(",", ":")),
                started_at,
            )
        )

    export_id = stable_id("metric-export", source_id, source_fp.get("sha256", ""), len(source_rows))
    export_rows = [
        (
            export_id,
            "consolidated_metrics_csv",
            str(path),
            len(source_rows),
            source_fp.get("sha256", ""),
            json.dumps({"source_id": source_id, "limit": limit}, separators=(",", ":")),
            started_at,
            "completed",
            "none",
        )
    ]
    watermark_rows = [
        (
            stable_id("metric-watermark", source_id, "productivity-metrics-csv-import"),
            source_id,
            "productivity-metrics-csv-import",
            json.dumps({"path": str(path), "sha256": source_fp.get("sha256", ""), "rows": len(source_rows)}, separators=(",", ":")),
            started_at,
            started_at,
            max((f"{value}T00:00:00Z" for value in latest_by_metric.values()), default=None),
            len(source_rows),
            len(fact_rows),
            "completed",
            "none",
            started_at,
        )
    ]
    outbox_rows = [
        (
            "productivity_metrics_import_completed",
            None,
            None,
            json.dumps(
                {
                    "source_id": source_id,
                    "export_id": export_id,
                    "metric_count": len(catalog_rows),
                    "fact_count": len(fact_rows),
                    "bucket_count": len(bucket_rows),
                    "generated_at": started_at,
                },
                separators=(",", ":"),
            ),
            started_at,
        )
    ]

    table_results = [
        _copy_upsert(
            "hapa_metric_sources",
            [
                "source_id",
                "source_system",
                "source_type",
                "source_ref",
                "adapter_name",
                "adapter_version",
                "privacy_level",
                "source_hash",
                "source_metadata_json",
                "last_seen_at",
                "created_at",
                "updated_at",
            ],
            ["source_id"],
            [source_row],
        ),
        _copy_upsert(
            "hapa_metric_catalog",
            [
                "metric_id",
                "label",
                "metric_group",
                "persona_type",
                "entity_type",
                "unit",
                "default_operation",
                "chart_family",
                "owner",
                "description",
                "accent",
                "active",
                "definition_json",
                "source_policy_json",
                "created_at",
                "updated_at",
            ],
            ["metric_id"],
            catalog_rows,
        ),
        _copy_upsert(
            "hapa_metric_definitions",
            [
                "definition_id",
                "metric_id",
                "version",
                "operation",
                "formula_text",
                "numerator_metric_id",
                "denominator_metric_id",
                "grain_strategy",
                "cumulative_strategy",
                "index_base_strategy",
                "confidence",
                "definition_json",
                "active",
                "effective_from",
                "effective_to",
            ],
            ["definition_id"],
            definition_rows,
        ),
        _copy_upsert(
            "hapa_metric_time_buckets",
            [
                "bucket_id",
                "grain",
                "bucket_start_date",
                "bucket_end_date",
                "period_day",
                "period_week",
                "period_month",
                "period_year",
                "trailing_unit",
                "trailing_count",
                "label",
            ],
            ["bucket_id"],
            list(bucket_rows.values()),
        ),
        _copy_upsert_batched(
            "hapa_metric_facts",
            [
                "fact_id",
                "metric_id",
                "bucket_id",
                "observed_date",
                "bucket_grain",
                "period_day",
                "period_week",
                "period_month",
                "period_year",
                "persona_type",
                "entity_type",
                "entity_id",
                "segment",
                "value",
                "cumulative_value",
                "unit",
                "operation",
                "source_id",
                "source_row_ref",
                "confidence",
                "notes",
                "metadata_json",
                "observed_at",
            ],
            ["fact_id"],
            fact_rows,
        ),
        _copy_upsert(
            "hapa_metric_watermarks",
            [
                "watermark_id",
                "source_id",
                "adapter_name",
                "cursor_json",
                "last_attempted_at",
                "last_success_at",
                "latest_source_at",
                "rows_scanned",
                "rows_changed",
                "status",
                "error_summary",
                "updated_at",
            ],
            ["watermark_id"],
            watermark_rows,
        ),
        _copy_upsert(
            "hapa_metric_freshness",
            [
                "freshness_id",
                "metric_id",
                "source_id",
                "last_value_at",
                "last_refresh_at",
                "lag_seconds",
                "completeness",
                "divergence_flag",
                "divergence_summary",
                "status",
                "evidence_json",
                "updated_at",
            ],
            ["freshness_id"],
            freshness_rows,
        ),
        _copy_upsert(
            "hapa_metric_exports",
            [
                "export_id",
                "export_kind",
                "target_ref",
                "row_count",
                "file_hash",
                "source_query_json",
                "generated_at",
                "status",
                "error_summary",
            ],
            ["export_id"],
            export_rows,
        ),
        _copy_upsert(
            "hapa_metric_outbox",
            ["event_type", "metric_id", "fact_id", "payload", "created_at"],
            ["id"],
            outbox_rows,
        ),
    ]
    ok = all(result.get("ok") for result in table_results)
    return {
        "ok": ok,
        "backend": "postgres",
        "source_id": source_id,
        "path": str(path),
        "rows": len(source_rows),
        "metrics": len(catalog_rows),
        "facts": len(fact_rows),
        "buckets": len(bucket_rows),
        "duration_seconds": round(perf_counter() - started_perf, 3),
        "tables": table_results,
    }


def sync_second_brain_turn_metrics(
    db_path: Path | str | None = None,
    *,
    limit: int = 0,
) -> Dict[str, Any]:
    """Load canonical turn metrics and reconcile Second Brain with its Overwind mirror."""
    started_perf = perf_counter()
    started_at = _now_iso()
    path = Path(db_path) if db_path else settings.DEFAULT_SECOND_BRAIN_DB
    if not path.is_file():
        return {"ok": False, "backend": "postgres", "error": "second_brain_db_not_found", "path": str(path)}
    schema = ensure_postgres_schema()
    if not schema.get("ok"):
        return {"ok": False, "backend": "postgres", "error": "schema_apply_failed", "schema": schema}

    conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    try:
        sql = """
          SELECT turn_id, thread_id, platform, turn_index, model_slug,
                 turn_started_at, turn_completed_at, user_text, assistant_text,
                 created_at, updated_at
          FROM ai_chat_turns
          ORDER BY COALESCE(turn_started_at, turn_completed_at, updated_at), turn_id
        """
        if limit > 0:
            sql += f" LIMIT {max(1, int(limit))}"
        source_rows = list(conn.execute(sql))
    finally:
        conn.close()

    def normalized_time(value: Any) -> str:
        parsed = _parse_time(value)
        return parsed.isoformat().replace("+00:00", "Z") if parsed else ""

    source_turns: Dict[str, Tuple[Any, ...]] = {}
    aggregates: Dict[Tuple[str, str, str], int] = defaultdict(int)
    latest_source_at: str | None = None
    turn_days: set[date] = set()
    for row in source_rows:
        event_time = _parse_time(row["turn_started_at"] or row["turn_completed_at"] or row["updated_at"] or row["created_at"])
        if not event_time:
            continue
        event_day = event_time.date().isoformat()
        turn_days.add(event_time.date())
        platform = str(row["platform"] or "unknown").strip().lower() or "unknown"
        model = str(row["model_slug"] or platform).strip().lower() or platform
        aggregates[("hapa_turns", event_day, platform)] += 1
        aggregates[("turn_user_words", event_day, platform)] += len(WORD_RE.findall(str(row["user_text"] or "")))
        aggregates[("turn_ai_words", event_day, model)] += len(WORD_RE.findall(str(row["assistant_text"] or "")))
        aggregates[("estimated_turn_tokens", event_day, platform)] += (
            _estimated_text_tokens(row["user_text"]) + _estimated_text_tokens(row["assistant_text"])
        )
        aggregates[("turns_per_time_period", event_day, "total")] += 1
        aggregates[("average_daily_turns_per_time_period", event_day, "total")] += 1
        source_turns[str(row["turn_id"])] = (
            str(row["thread_id"] or ""),
            platform,
            int(row["turn_index"] or 0),
            str(row["model_slug"] or ""),
            normalized_time(row["turn_started_at"]),
            normalized_time(row["turn_completed_at"]),
            normalized_time(row["updated_at"]),
        )
        row_latest = normalized_time(row["updated_at"] or row["turn_completed_at"] or row["turn_started_at"])
        if row_latest and (latest_source_at is None or row_latest > latest_source_at):
            latest_source_at = row_latest

    if turn_days:
        cursor = min(turn_days)
        last_day = date.today()
        while cursor <= last_day:
            day_text = cursor.isoformat()
            aggregates.setdefault(("turns_per_time_period", day_text, "total"), 0)
            aggregates.setdefault(("average_daily_turns_per_time_period", day_text, "total"), 0)
            cursor += timedelta(days=1)

    mirror_query = _psql_lines(
        """
        SELECT row_to_json(mirror_row)::text
        FROM (
          SELECT turn_id, thread_id, platform, turn_index, model_slug,
                 source_started_at, source_completed_at, source_updated_at
          FROM hapa_second_brain_turns
          ORDER BY turn_id
        ) mirror_row
        """
    )
    if not mirror_query.get("ok"):
        return {
            "ok": False,
            "backend": "postgres",
            "error": "turn_mirror_query_failed",
            "stderr": mirror_query.get("stderr"),
        }
    mirror_turns: Dict[str, Tuple[Any, ...]] = {}
    for line in mirror_query["lines"]:
        row = json.loads(line)
        mirror_turns[str(row.get("turn_id") or "")] = (
            str(row.get("thread_id") or ""),
            str(row.get("platform") or "").strip().lower(),
            int(row.get("turn_index") or 0),
            str(row.get("model_slug") or ""),
            normalized_time(row.get("source_started_at")),
            normalized_time(row.get("source_completed_at")),
            normalized_time(row.get("source_updated_at")),
        )

    source_ids = set(source_turns)
    mirror_ids = set(mirror_turns)
    missing_in_mirror = sorted(source_ids - mirror_ids)
    extra_in_mirror = sorted(mirror_ids - source_ids)
    divergent = sorted(turn_id for turn_id in source_ids & mirror_ids if source_turns[turn_id] != mirror_turns[turn_id])
    matched_count = len(source_ids & mirror_ids) - len(divergent)
    completeness = matched_count / len(source_ids) if source_ids else 1.0
    reconciliation_status = "reconciled" if not missing_in_mirror and not extra_in_mirror and not divergent else "divergent"

    source_id = "second-brain-ai-chat-turn-metrics"
    adapter_name = "second-brain-turn-metrics"
    source_fp = file_fingerprint(path, bytes_limit=1024 * 1024)
    finished_at = _now_iso()
    run_id = stable_id("metric-reconciliation", source_id, started_at, len(source_rows))
    metric_specs = {
        "hapa_turns": ("Hapa Turns", "Turn Mining", "Model", "turn", "turns", "sum", "Count of canonical Second Brain Hapa turns by source platform."),
        "turn_user_words": ("Hapa Turn Word Count from Users", "Turn Mining", "Human", "turn_user_words", "words", "sum", "Word count of canonical user turn text by source platform."),
        "turn_ai_words": ("Hapa Turn Word Count responses from Hapa AIs", "Turn Mining", "Model", "turn_ai_words", "words", "sum", "Word count of canonical assistant turn text by model."),
        "estimated_turn_tokens": ("Estimated Tokens (Text Proxy)", "Investment Proxy", "Model", "turn_token_estimate", "estimated tokens", "sum", "Estimated input plus output text tokens: each message character count divided by four and rounded up; excludes hidden reasoning, tools, cached context, and non-text inputs."),
        "turns_per_time_period": ("Hapa Turns / Time Period", "Turn Mining", "Model", "turn_period_count", "turns/period", "sum", "Daily canonical turn count; larger periods sum their daily buckets."),
        "average_daily_turns_per_time_period": ("Average Daily Turns / Time Period", "Turn Mining", "Model", "turn_period_daily_average", "turns/day", "average", "Daily canonical turn count; larger periods average their daily buckets."),
    }
    source_declaration = {
        "canonical_source": "Second Brain SQLite table ai_chat_turns",
        "canonical_table": "ai_chat_turns",
        "cursor_strategy": "updated_at plus stable turn_id; full idempotent daily aggregate replacement until SQLite CDC is available",
        "watermark_fields": ["updated_at", "turn_id"],
        "confidence": "1.0 for canonical counts and text-derived word counts; 0.7 planning confidence for the four-characters-per-token proxy",
        "redaction_boundary": "Raw user_text and assistant_text remain in Second Brain; Overwind stores aggregate counts only.",
        "mirror_table": "hapa_second_brain_turns",
        "supersedes": ["hapa-productivity-dashboard-csv"],
    }
    source_row = (
        source_id,
        "hapa-second-brain",
        "sqlite_table",
        f"{path}#ai_chat_turns",
        adapter_name,
        "v1",
        "private_raw_aggregate_publishable",
        source_fp.get("sha256", ""),
        json.dumps(source_declaration, separators=(",", ":"), ensure_ascii=False),
        finished_at,
        started_at,
        finished_at,
    )

    catalog_rows = []
    definition_rows = []
    for metric_id, (label, group, persona, entity, unit, operation, description) in metric_specs.items():
        confidence = "estimated_0.7" if metric_id == "estimated_turn_tokens" else "canonical_source"
        catalog_rows.append(
            (
                metric_id, label, group, persona, entity, unit, operation, "time_series",
                "hapa-overwind-node", description, None, "true",
                json.dumps({"source_adapter": adapter_name, "atomic_grain": "day"}, separators=(",", ":")),
                json.dumps({"source_id": source_id, "privacy": "aggregate_publishable", "raw_text_owner": "hapa-second-brain"}, separators=(",", ":")),
                started_at, finished_at,
            )
        )
        definition_rows.append(
            (
                f"{metric_id}-v2-direct", metric_id, "v2-direct", operation, description,
                None, None, "daily_source_aggregate", "running_total" if operation == "sum" else "point_in_time",
                None, confidence, json.dumps(source_declaration, separators=(",", ":")),
                "true", None, None,
            )
        )

    bucket_rows: Dict[str, Tuple[Any, ...]] = {}
    fact_rows: List[Tuple[Any, ...]] = []
    cumulative: Dict[Tuple[str, str], int] = defaultdict(int)
    latest_by_metric: Dict[str, str] = {}
    for (metric_id, observed_date, segment), value in sorted(aggregates.items(), key=lambda item: (item[0][0], item[0][2], item[0][1])):
        spec = metric_specs[metric_id]
        operation = spec[5]
        confidence = "0.7" if metric_id == "estimated_turn_tokens" else "1.0"
        day = date.fromisoformat(observed_date)
        week_start = (day - timedelta(days=day.weekday())).isoformat()
        month_start = day.replace(day=1).isoformat()
        bucket_id = f"metric-bucket-day-{observed_date}"
        bucket_rows[bucket_id] = (
            bucket_id, "day", observed_date, observed_date, observed_date, week_start,
            month_start, day.year, None, None, observed_date,
        )
        key = (metric_id, segment)
        if operation == "sum":
            cumulative[key] += value
            cumulative_value = cumulative[key]
        else:
            cumulative_value = value
        fact_rows.append(
            (
                stable_id("metric-fact", source_id, metric_id, observed_date, segment),
                metric_id, bucket_id, observed_date, "day", observed_date, week_start, month_start,
                day.year, spec[2], spec[3], None if segment == "total" else segment, segment,
                str(value), str(cumulative_value), spec[4], operation, source_id,
                f"aggregate:{observed_date}:{segment}", confidence,
                "Four-characters-per-token text estimate; not provider billing usage." if metric_id == "estimated_turn_tokens" else "Canonical direct source aggregate.",
                json.dumps({"adapter": adapter_name, "raw_text_persisted": False, "estimated": metric_id == "estimated_turn_tokens"}, separators=(",", ":")),
                f"{observed_date}T00:00:00Z",
            )
        )
        latest_by_metric[metric_id] = max(latest_by_metric.get(metric_id, observed_date), observed_date)

    divergence_summary = (
        "none" if reconciliation_status == "reconciled"
        else f"missing_in_mirror={len(missing_in_mirror)}, extra_in_mirror={len(extra_in_mirror)}, divergent={len(divergent)}"
    )
    evidence = {
        "run_id": run_id,
        "source_count": len(source_turns),
        "mirror_count": len(mirror_turns),
        "matched_count": matched_count,
        "missing_in_mirror_count": len(missing_in_mirror),
        "extra_in_mirror_count": len(extra_in_mirror),
        "divergent_count": len(divergent),
        "missing_in_mirror_sample": missing_in_mirror[:20],
        "extra_in_mirror_sample": extra_in_mirror[:20],
        "divergent_sample": divergent[:20],
        "compared_fields": ["thread_id", "platform", "turn_index", "model_slug", "started_at", "completed_at", "updated_at"],
    }
    freshness_rows = []
    for metric_id in metric_specs:
        latest = latest_by_metric.get(metric_id)
        latest_ts = f"{latest}T00:00:00Z" if latest else latest_source_at
        freshness_rows.append(
            (
                stable_id("metric-freshness", metric_id, source_id), metric_id, source_id,
                latest_ts, finished_at, _source_lag_seconds(latest_ts, finished_at=finished_at),
                str(round(completeness, 8)), "true" if reconciliation_status != "reconciled" else "false",
                divergence_summary, "current" if reconciliation_status == "reconciled" else "divergent",
                json.dumps(evidence, separators=(",", ":")), finished_at,
            )
        )
    watermark_row = (
        stable_id("metric-watermark", source_id, adapter_name), source_id, adapter_name,
        json.dumps({"updated_at": latest_source_at, "turn_count": len(source_turns), "source_hash": source_fp.get("sha256", "")}, separators=(",", ":")),
        started_at, finished_at, latest_source_at, len(source_rows), len(fact_rows),
        "completed" if reconciliation_status == "reconciled" else "completed_with_divergence",
        divergence_summary, finished_at,
    )
    reconciliation_row = (
        run_id, source_id, len(source_turns), len(mirror_turns), matched_count,
        len(missing_in_mirror), len(extra_in_mirror), len(divergent), str(round(completeness, 8)),
        reconciliation_status, json.dumps(evidence, separators=(",", ":")), started_at, finished_at,
    )
    outbox_row = (
        "second_brain_turn_metrics_refreshed", "hapa_turns", None,
        json.dumps({"source_id": source_id, "run_id": run_id, "metrics": list(metric_specs), "facts": len(fact_rows), "reconciliation": evidence}, separators=(",", ":")),
        finished_at,
    )

    table_results = [
        _copy_upsert("hapa_metric_sources", [
            "source_id", "source_system", "source_type", "source_ref", "adapter_name", "adapter_version",
            "privacy_level", "source_hash", "source_metadata_json", "last_seen_at", "created_at", "updated_at",
        ], ["source_id"], [source_row]),
        _copy_upsert("hapa_metric_catalog", [
            "metric_id", "label", "metric_group", "persona_type", "entity_type", "unit", "default_operation",
            "chart_family", "owner", "description", "accent", "active", "definition_json", "source_policy_json",
            "created_at", "updated_at",
        ], ["metric_id"], catalog_rows),
        _copy_upsert("hapa_metric_definitions", [
            "definition_id", "metric_id", "version", "operation", "formula_text", "numerator_metric_id",
            "denominator_metric_id", "grain_strategy", "cumulative_strategy", "index_base_strategy", "confidence",
            "definition_json", "active", "effective_from", "effective_to",
        ], ["definition_id"], definition_rows),
        _activate_only_metric_definition(list(metric_specs), "v2-direct"),
        _copy_upsert("hapa_metric_time_buckets", [
            "bucket_id", "grain", "bucket_start_date", "bucket_end_date", "period_day", "period_week",
            "period_month", "period_year", "trailing_unit", "trailing_count", "label",
        ], ["bucket_id"], list(bucket_rows.values())),
        _replace_metric_source_facts(source_id, ["hapa-productivity-dashboard-csv"], list(metric_specs), [
            "fact_id", "metric_id", "bucket_id", "observed_date", "bucket_grain", "period_day", "period_week",
            "period_month", "period_year", "persona_type", "entity_type", "entity_id", "segment", "value",
            "cumulative_value", "unit", "operation", "source_id", "source_row_ref", "confidence", "notes",
            "metadata_json", "observed_at",
        ], fact_rows),
        _copy_upsert("hapa_metric_watermarks", [
            "watermark_id", "source_id", "adapter_name", "cursor_json", "last_attempted_at", "last_success_at",
            "latest_source_at", "rows_scanned", "rows_changed", "status", "error_summary", "updated_at",
        ], ["watermark_id"], [watermark_row]),
        _copy_upsert("hapa_metric_freshness", [
            "freshness_id", "metric_id", "source_id", "last_value_at", "last_refresh_at", "lag_seconds",
            "completeness", "divergence_flag", "divergence_summary", "status", "evidence_json", "updated_at",
        ], ["freshness_id"], freshness_rows),
        _copy_upsert("hapa_metric_reconciliation_runs", [
            "run_id", "source_id", "source_count", "mirror_count", "matched_count", "missing_in_mirror_count",
            "extra_in_mirror_count", "divergent_count", "completeness", "status", "evidence_json",
            "started_at", "finished_at",
        ], ["run_id"], [reconciliation_row]),
        _copy_upsert("hapa_metric_outbox", ["event_type", "metric_id", "fact_id", "payload", "created_at"], ["id"], [outbox_row]),
    ]
    ok = all(result.get("ok") for result in table_results)
    report = {
        "ok": ok,
        "schema": "hapa.overwind.second-brain-turn-metrics.v1",
        "backend": "postgres",
        "run_id": run_id,
        "source_id": source_id,
        "source_path": str(path),
        "source_declaration": source_declaration,
        "turns_scanned": len(source_rows),
        "metrics": len(metric_specs),
        "facts": len(fact_rows),
        "buckets": len(bucket_rows),
        "reconciliation": {"status": reconciliation_status, **evidence, "completeness": round(completeness, 8)},
        "tables": table_results,
        "duration_seconds": round(perf_counter() - started_perf, 3),
    }
    report_dir = settings.DATA_DIR / "metrics-reconciliation"
    try:
        report_dir.mkdir(parents=True, exist_ok=True)
        report_path = report_dir / f"{run_id}.json"
        report_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
        (report_dir / "latest.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
        report["report_path"] = str(report_path)
        report["latest_report_path"] = str(report_dir / "latest.json")
    except OSError as exc:
        report["report_write_error"] = str(exc)
    return report


def refresh_productivity_metrics(
    *,
    dashboard_root: Path | str | None = None,
    skip_build: bool = False,
    limit: int = 0,
) -> Dict[str, Any]:
    started_perf = perf_counter()
    started_at = _now_iso()
    root = Path(dashboard_root) if dashboard_root else settings.DEFAULT_PRODUCTIVITY_DASHBOARD_ROOT
    builder = root / "scripts" / "build_metrics.py"
    csv_path = root / "public" / "data" / "consolidated_metrics.csv"
    run_id = stable_id("metrics-refresh", started_at, root)
    report_dir = settings.DATA_DIR / "metrics-refresh-runs"
    report_path = report_dir / f"{run_id}.json"
    latest_path = report_dir / "latest.json"

    build_result: Dict[str, Any]
    if skip_build:
        build_result = {"ok": True, "skipped": True, "builder": str(builder)}
    elif not builder.is_file():
        build_result = {"ok": False, "skipped": False, "error": "builder_not_found", "builder": str(builder)}
    else:
        build_started = perf_counter()
        proc = subprocess.run(
            [sys.executable, str(builder)],
            cwd=root,
            text=True,
            capture_output=True,
            check=False,
        )
        build_result = {
            "ok": proc.returncode == 0,
            "skipped": False,
            "builder": str(builder),
            "returncode": proc.returncode,
            "duration_seconds": round(perf_counter() - build_started, 3),
            "stdout_tail": "\n".join(proc.stdout.strip().splitlines()[-40:]),
            "stderr_tail": "\n".join(proc.stderr.strip().splitlines()[-40:]),
        }

    import_result: Dict[str, Any]
    if build_result.get("ok"):
        import_result = import_productivity_metrics_csv(csv_path, limit=limit)
    else:
        import_result = {"ok": False, "skipped": True, "error": "build_failed"}

    direct_sources_result: Dict[str, Any]
    if import_result.get("ok"):
        direct_sources_result = sync_direct_productivity_sources()
    else:
        direct_sources_result = {"ok": False, "skipped": True, "error": "compatibility_import_failed"}

    elasticsearch_metrics_result: Dict[str, Any]
    if direct_sources_result.get("ok"):
        elasticsearch_metrics_result = sync_elasticsearch_productivity_metrics()
    else:
        elasticsearch_metrics_result = {"ok": False, "skipped": True, "error": "direct_source_refresh_failed"}

    redis_live_result: Dict[str, Any]
    if elasticsearch_metrics_result.get("ok"):
        redis_live_result = sync_redis_productivity_metrics(limit=1000)
    else:
        redis_live_result = {"ok": False, "skipped": True, "error": "elasticsearch_metrics_refresh_failed"}

    from .metrics import metrics_health
    health_result = metrics_health()

    finished_at = _now_iso()
    report = {
        "ok": bool(build_result.get("ok") and import_result.get("ok") and direct_sources_result.get("ok") and elasticsearch_metrics_result.get("ok") and redis_live_result.get("ok")),
        "run_id": run_id,
        "schema": "hapa.overwind.metrics-refresh.v1",
        "started_at": started_at,
        "finished_at": finished_at,
        "duration_seconds": round(perf_counter() - started_perf, 3),
        "dashboard_root": str(root),
        "csv_path": str(csv_path),
        "limit": limit,
        "build": build_result,
        "import": import_result,
        "direct_sources": direct_sources_result,
        "elasticsearch_metrics": elasticsearch_metrics_result,
        "redis_live": redis_live_result,
        "health": health_result,
        "watermark_note": "Postgres hapa_metric_watermarks is the durable source cursor; this JSON report is scheduler telemetry.",
        "realtime_target": "All 34 metrics have direct Postgres owners and scheduled refreshes publish bounded Redis hot packets/stream events. Replace full-replacement source scans with append logs, filesystem events, or CDC for lower-latency updates while retaining Postgres as the durable ledger.",
    }
    report_dir.mkdir(parents=True, exist_ok=True)
    report_text = json.dumps(report, indent=2, ensure_ascii=False)
    report_path.write_text(report_text + "\n", encoding="utf-8")
    latest_path.write_text(report_text + "\n", encoding="utf-8")
    report["report_path"] = str(report_path)
    report["latest_report_path"] = str(latest_path)
    return report


def _copy_upsert_batched(
    table: str,
    columns: List[str],
    pk_columns: List[str],
    rows: Iterable[Tuple[Any, ...]],
    *,
    batch_size: int = 20000,
) -> Dict[str, Any]:
    total = 0
    batches = 0
    errors: List[Dict[str, Any]] = []
    batch: List[Tuple[Any, ...]] = []
    for row in rows:
        batch.append(row)
        if len(batch) >= batch_size:
            result = _copy_upsert(table, columns, pk_columns, batch)
            batches += 1
            if not result.get("ok"):
                errors.append(result)
                break
            total += len(batch)
            batch = []
    if batch and not errors:
        result = _copy_upsert(table, columns, pk_columns, batch)
        batches += 1
        if not result.get("ok"):
            errors.append(result)
        else:
            total += len(batch)
    return {"ok": not errors, "table": table, "rows": total, "batches": batches, "errors": errors[:3]}


def _load_second_brain_rows(db_path=settings.DEFAULT_SECOND_BRAIN_DB) -> Dict[str, Any]:
    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    try:
        learning_summary: Dict[str, Dict[str, Any]] = {}
        for row in conn.execute(
            """
            SELECT turn_id, source_type, source_id, source_title, relation_type, score
            FROM turn_learning_links
            ORDER BY score DESC, source_title
            """
        ):
            bucket = learning_summary.setdefault(row["turn_id"], {"count": 0, "top": []})
            bucket["count"] += 1
            if len(bucket["top"]) < 8:
                bucket["top"].append(
                    {
                        "source_type": row["source_type"],
                        "source_id": row["source_id"],
                        "title": _mirror_text(row["source_title"], limit=420),
                        "relation_type": row["relation_type"],
                        "score": row["score"],
                    }
                )

        threads = [
            (
                row["thread_id"],
                row["platform"],
                row["external_thread_id"],
                row["source_id"],
                _mirror_text(row["title"], limit=420),
                row["model_display"],
                redact_private_refs(row["source_path"]),
                row["source_link"],
                row["message_count"],
                row["turn_count"],
                _public_json_cell(row["metadata_json"], {}),
                row["created_at_source"],
                row["updated_at_source"],
            )
            for row in conn.execute(
                """
                SELECT thread_id, platform, external_thread_id, source_id, title, model_display,
                       created_at_source, updated_at_source, source_path, source_link,
                       message_count, turn_count, metadata_json
                FROM ai_chat_threads
                ORDER BY thread_id
                """
            )
        ]
        turns = []
        for row in conn.execute(
            """
            SELECT turn_id, thread_id, platform, turn_index, previous_turn_id, next_turn_id,
                   turn_started_at, turn_completed_at, user_text, model_response_summary,
                   model_response_excerpt, full_response_ref, model_slug, objective, turn_type,
                   topic_labels_json, knowledge_labels_json, decision_summary, work_summary,
                   reusable_insight, skill_signal, hapa_relevance_score, metadata_json, updated_at
            FROM ai_chat_turns
            ORDER BY thread_id, turn_index
            """
        ):
            learning = learning_summary.get(row["turn_id"], {"count": 0, "top": []})
            turns.append(
                (
                    row["turn_id"],
                    row["thread_id"],
                    row["platform"],
                    row["turn_index"],
                    row["previous_turn_id"],
                    row["next_turn_id"],
                    row["model_slug"],
                    _mirror_text(row["objective"], limit=700),
                    row["turn_type"],
                    _mirror_text(row["user_text"], limit=700),
                    _mirror_text(row["model_response_summary"], limit=700),
                    _mirror_text(row["model_response_excerpt"], limit=700),
                    redact_private_refs(row["full_response_ref"]),
                    _mirror_text(row["decision_summary"], limit=700),
                    _mirror_text(row["work_summary"], limit=700),
                    _mirror_text(row["reusable_insight"], limit=700),
                    _mirror_text(row["skill_signal"], limit=700),
                    _json_cell(row["topic_labels_json"], []),
                    _json_cell(row["knowledge_labels_json"], []),
                    json.dumps(public_value(learning["top"]), separators=(",", ":"), ensure_ascii=False),
                    learning["count"],
                    row["hapa_relevance_score"],
                    _public_json_cell(row["metadata_json"], {}),
                    row["turn_started_at"],
                    row["turn_completed_at"],
                    row["updated_at"],
                )
            )

        cards = [
            (
                row["card_id"],
                row["turn_id"],
                _mirror_text(row["title"], limit=420),
                row["card_type"],
                row["card_order"],
                _mirror_text(row["image_prompt"], limit=1200),
                row["prompt_style"],
                _json_cell(row["tags_json"], []),
                redact_private_refs(row["source_ref"]),
                _public_json_cell(row["metadata_json"], {}),
                row["updated_at"],
            )
            for row in conn.execute(
                """
                SELECT card_id, turn_id, title, card_type, card_order, image_prompt,
                       prompt_style, tags_json, source_ref, metadata_json, updated_at
                FROM hapa_turn_cards
                ORDER BY card_id
                """
            )
        ]
        result_links = []
        for row in conn.execute(
            """
            SELECT link_id, turn_id, result_type, result_id, result_title,
                   result_source_system, result_medium, result_path, relation_type,
                   score, match_terms_json, evidence_text, metadata_json, created_at
            FROM turn_result_links
            ORDER BY link_id
            """
        ):
            metadata = parse_json_field(row["metadata_json"], {})
            if isinstance(metadata, dict):
                metadata.update(
                    {
                        "result_source_system": row["result_source_system"],
                        "result_medium": row["result_medium"],
                        "result_path": redact_private_refs(row["result_path"]),
                    }
                )
            result_links.append(
                (
                    row["link_id"],
                    row["turn_id"],
                    row["result_type"],
                    row["result_id"],
                    _mirror_text(row["result_title"], limit=420),
                    row["relation_type"],
                    row["score"],
                    _json_cell(row["match_terms_json"], []),
                    _mirror_text(row["evidence_text"], limit=1200),
                    json.dumps(public_value(metadata), separators=(",", ":"), ensure_ascii=False),
                    row["created_at"],
                )
            )
        wisdom_cards = [
            (
                row["wisdom_card_id"],
                _mirror_text(row["title"], limit=420),
                row["card_type"],
                _mirror_text(row["teaching_summary"], limit=1200),
                _mirror_text(row["principle"], limit=900),
                _mirror_text(row["why_it_matters"], limit=900),
                _mirror_text(row["prompt_text"], limit=1200),
                _json_cell(row["source_turn_ids_json"], []),
                _json_cell(row["learning_link_ids_json"], []),
                _json_cell(row["result_link_ids_json"], []),
                _json_cell(row["tags_json"], []),
                row["score"],
                row["updated_at"],
            )
            for row in conn.execute(
                """
                SELECT wisdom_card_id, title, card_type, teaching_summary, principle,
                       why_it_matters, prompt_text, source_turn_ids_json,
                       learning_link_ids_json, result_link_ids_json, tags_json, score, updated_at
                FROM turn_wisdom_cards
                ORDER BY wisdom_card_id
                """
            )
        ]
    finally:
        conn.close()
    return {"threads": threads, "turns": turns, "cards": cards, "result_links": result_links, "wisdom_cards": wisdom_cards}


def sync_postgres_second_brain() -> Dict[str, Any]:
    started_perf = perf_counter()
    db_path = settings.DEFAULT_SECOND_BRAIN_DB
    if not db_path.is_file():
        return {"ok": False, "backend": "postgres", "error": "second_brain_db_not_found", "path": str(db_path)}
    if not settings.POSTGRES_PSQL.is_file():
        return {"ok": False, "backend": "postgres", "error": "psql_not_found", "path": str(settings.POSTGRES_PSQL)}
    schema = ensure_postgres_schema()
    if not schema.get("ok"):
        return {"ok": False, "backend": "postgres", "error": "schema_apply_failed", "schema": schema}
    started_at = _now_iso()
    rows = _load_second_brain_rows(db_path)
    counts = {key: len(value) for key, value in rows.items()}
    latest_source_at = _second_brain_latest_source_at(rows)
    source_fp = file_fingerprint(db_path, bytes_limit=512 * 1024)
    run_id = stable_id("second-brain-mirror", source_fp.get("sha256", ""), counts, started_at)
    specs = [
        (
            "hapa_second_brain_threads",
            [
                "thread_id",
                "platform",
                "external_thread_id",
                "source_id",
                "title",
                "model_display",
                "source_path",
                "source_link",
                "message_count",
                "turn_count",
                "metadata_json",
                "source_created_at",
                "source_updated_at",
            ],
            ["thread_id"],
            rows["threads"],
        ),
        (
            "hapa_second_brain_turns",
            [
                "turn_id",
                "thread_id",
                "platform",
                "turn_index",
                "previous_turn_id",
                "next_turn_id",
                "model_slug",
                "objective",
                "turn_type",
                "user_prompt_excerpt",
                "response_summary",
                "response_excerpt",
                "full_response_ref",
                "decision_summary",
                "work_summary",
                "reusable_insight",
                "skill_signal",
                "topic_labels_json",
                "knowledge_labels_json",
                "top_learning_links_json",
                "learning_link_count",
                "hapa_relevance_score",
                "metadata_json",
                "source_started_at",
                "source_completed_at",
                "source_updated_at",
            ],
            ["turn_id"],
            rows["turns"],
        ),
        (
            "hapa_second_brain_turn_cards",
            [
                "card_id",
                "turn_id",
                "title",
                "card_type",
                "card_order",
                "image_prompt",
                "prompt_style",
                "tags_json",
                "source_ref",
                "metadata_json",
                "source_updated_at",
            ],
            ["card_id"],
            rows["cards"],
        ),
        (
            "hapa_second_brain_turn_result_links",
            [
                "link_id",
                "turn_id",
                "result_type",
                "result_id",
                "result_title",
                "relation_type",
                "score",
                "match_terms_json",
                "evidence_text",
                "metadata_json",
                "source_created_at",
            ],
            ["link_id"],
            rows["result_links"],
        ),
        (
            "hapa_second_brain_wisdom_cards",
            [
                "wisdom_card_id",
                "title",
                "card_type",
                "teaching_summary",
                "principle",
                "why_it_matters",
                "prompt_text",
                "source_turn_ids_json",
                "learning_link_ids_json",
                "result_link_ids_json",
                "tags_json",
                "score",
                "source_updated_at",
            ],
            ["wisdom_card_id"],
            rows["wisdom_cards"],
        ),
    ]

    delete_specs = {table: (columns, pk_columns, table_rows) for table, columns, pk_columns, table_rows in specs}
    delete_order = [
        "hapa_second_brain_turn_result_links",
        "hapa_second_brain_turn_cards",
        "hapa_second_brain_turns",
        "hapa_second_brain_wisdom_cards",
        "hapa_second_brain_threads",
    ]
    delete_results = [
        _delete_stale_rows(table, *delete_specs[table])
        for table in delete_order
    ]
    delete_ok = all(item.get("ok") for item in delete_results)
    table_results: List[Dict[str, Any]] = []
    if delete_ok:
        table_results = [
            _copy_upsert_with_changes(table, columns, pk_columns, table_rows)
            for table, columns, pk_columns, table_rows in specs
        ]
    ok = bool(delete_ok and table_results and all(item.get("ok") for item in table_results))
    failed_rows = _failed_table_results(delete_results + table_results)
    change_counts = {}
    for item in delete_results:
        table_key = str(item.get("table", "")).replace("hapa_second_brain_", "")
        change_counts.setdefault(table_key, {})["deleted"] = item.get("deleted", 0)
    for item in table_results:
        table_key = str(item.get("table", "")).replace("hapa_second_brain_", "")
        bucket = change_counts.setdefault(table_key, {})
        bucket.update(
            {
                "rows": item.get("rows", 0),
                "inserted": item.get("inserted", 0),
                "updated": item.get("updated", 0),
                "unchanged": item.get("unchanged", 0),
            }
        )
    finished_at = _now_iso()
    duration_seconds = round(perf_counter() - started_perf, 3)
    source_lag = _source_lag_seconds(latest_source_at, finished_at=finished_at)
    run_status = "completed" if (delete_ok and ok) else "failed"
    run_result = _record_second_brain_mirror_run(
        run_id=run_id,
        db_path=db_path,
        source_hash=source_fp.get("sha256", ""),
        counts=counts,
        change_counts=change_counts,
        failed_rows=failed_rows,
        status=run_status,
        started_at=started_at,
        finished_at=finished_at,
        duration_seconds=duration_seconds,
        latest_source_at=latest_source_at,
        source_lag_seconds=source_lag,
    )
    if not run_result.get("ok"):
        failed_rows = failed_rows + [
            {
                "table": "hapa_second_brain_mirror_runs",
                "rows": run_result.get("rows"),
                "stderr": compact_text(run_result.get("stderr", ""), limit=1200),
            }
        ]
    final_ok = bool(ok and run_result.get("ok"))
    if not final_ok:
        digest = hashlib.sha1(json.dumps(delete_results + table_results, sort_keys=True).encode("utf-8", errors="ignore")).hexdigest()[:12]
        return {
            "ok": False,
            "backend": "postgres",
            "run_id": run_id,
            "error_digest": digest,
            "counts": counts,
            "change_counts": change_counts,
            "failed_rows": failed_rows,
            "duration_seconds": duration_seconds,
            "source_lag_seconds": source_lag,
            "latest_source_at": latest_source_at,
            "run_record": run_result,
            "deletes": delete_results,
            "tables": table_results,
        }
    return {
        "ok": True,
        "backend": "postgres",
        "run_id": run_id,
        "counts": counts,
        "change_counts": change_counts,
        "failed_rows": failed_rows,
        "duration_seconds": duration_seconds,
        "source_lag_seconds": source_lag,
        "latest_source_at": latest_source_at,
        "schema": {"ok": True, "path": schema.get("schema_path")},
        "run_record": {"ok": run_result.get("ok"), "rows": run_result.get("rows")},
        "tables": [
            {
                "table": item["table"],
                "rows": item["rows"],
                "inserted": item.get("inserted", 0),
                "updated": item.get("updated", 0),
                "unchanged": item.get("unchanged", 0),
                "deleted": change_counts.get(item["table"].replace("hapa_second_brain_", ""), {}).get("deleted", 0),
            }
            for item in table_results
        ],
    }


def _readonly_second_brain(db_path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    return conn


def _limit_sql(limit: int) -> str:
    return " LIMIT ?" if int(limit or 0) > 0 else ""


def _limit_params(limit: int) -> Tuple[int, ...]:
    return (int(limit),) if int(limit or 0) > 0 else ()


def iter_second_brain_content_item_rows(db_path: Path, *, limit: int = 0) -> Iterable[Tuple[Any, ...]]:
    conn = _readonly_second_brain(db_path)
    try:
        sql = f"""
            SELECT i.item_id, i.source_system, i.external_id, i.kind, i.medium, i.title,
                   i.creator_display, i.canonical_url, i.image_url, i.description,
                   i.exposure_count, COALESCE(rf.personal_relevance, 0) AS personal_relevance,
                   i.source_confidence, i.metadata_json, i.updated_at
            FROM content_items i
            LEFT JOIN search_rank_features rf ON rf.target_type='item' AND rf.target_id=i.item_id
            ORDER BY i.source_system, i.updated_at DESC, i.item_id
            {_limit_sql(limit)}
        """
        for row in conn.execute(sql, _limit_params(limit)):
            yield (
                row["item_id"],
                row["source_system"],
                row["external_id"],
                row["kind"],
                row["medium"],
                _mirror_text(row["title"], limit=420),
                _mirror_text(row["creator_display"], limit=240),
                redact_private_refs(row["canonical_url"]),
                redact_private_refs(row["image_url"]),
                _mirror_text(row["description"], limit=900),
                row["exposure_count"],
                row["personal_relevance"],
                row["source_confidence"],
                _public_json_cell(row["metadata_json"], {}),
                row["updated_at"],
            )
    finally:
        conn.close()


def iter_second_brain_content_chunk_rows(db_path: Path, *, limit: int = 0) -> Iterable[Tuple[Any, ...]]:
    conn = _readonly_second_brain(db_path)
    try:
        if int(limit or 0) > 0:
            sql = """
                WITH mirrored_items AS (
                  SELECT item_id
                  FROM content_items
                  ORDER BY source_system, updated_at DESC, item_id
                  LIMIT ?
                )
                SELECT c.chunk_id, c.item_id, i.source_system, i.medium, i.kind, i.title,
                       i.creator_display, c.seq, c.char_start, c.char_end,
                       substr(c.text, 1, 900) AS text_excerpt,
                       COALESCE(cs.summary, substr(c.text, 1, 520)) AS summary,
                       COALESCE(rf.personal_relevance, 0) AS personal_relevance,
                       i.updated_at
                FROM content_chunks c
                JOIN mirrored_items mi ON mi.item_id=c.item_id
                JOIN content_items i ON i.item_id=c.item_id
                LEFT JOIN chunk_summaries cs ON cs.chunk_id=c.chunk_id
                LEFT JOIN search_rank_features rf ON rf.target_type='chunk' AND rf.target_id=c.chunk_id
                ORDER BY i.source_system, c.item_id, c.seq
                LIMIT ?
            """
            params = (int(limit), int(limit))
        else:
            sql = """
                SELECT c.chunk_id, c.item_id, i.source_system, i.medium, i.kind, i.title,
                       i.creator_display, c.seq, c.char_start, c.char_end,
                       substr(c.text, 1, 900) AS text_excerpt,
                       COALESCE(cs.summary, substr(c.text, 1, 520)) AS summary,
                       COALESCE(rf.personal_relevance, 0) AS personal_relevance,
                       i.updated_at
                FROM content_chunks c
                JOIN content_items i ON i.item_id=c.item_id
                LEFT JOIN chunk_summaries cs ON cs.chunk_id=c.chunk_id
                LEFT JOIN search_rank_features rf ON rf.target_type='chunk' AND rf.target_id=c.chunk_id
                ORDER BY i.source_system, c.item_id, c.seq
            """
            params = ()
        for row in conn.execute(sql, params):
            yield (
                row["chunk_id"],
                row["item_id"],
                row["source_system"],
                row["medium"],
                row["kind"],
                _mirror_text(row["title"], limit=420),
                _mirror_text(row["creator_display"], limit=240),
                row["seq"],
                row["char_start"],
                row["char_end"],
                _mirror_text(row["text_excerpt"], limit=900),
                _mirror_text(row["summary"], limit=520),
                row["personal_relevance"],
                row["updated_at"],
            )
    finally:
        conn.close()


def iter_second_brain_wiki_article_rows(db_path: Path, *, limit: int = 0) -> Iterable[Tuple[Any, ...]]:
    conn = _readonly_second_brain(db_path)
    try:
        sql = f"""
            SELECT article_id, slug, title, article_type, summary, substr(body_md, 1, 1400) AS body_excerpt,
                   related_json, updated_at
            FROM wiki_articles
            ORDER BY updated_at DESC, slug
            {_limit_sql(limit)}
        """
        for row in conn.execute(sql, _limit_params(limit)):
            yield (
                row["article_id"],
                row["slug"],
                _mirror_text(row["title"], limit=420),
                row["article_type"],
                _mirror_text(row["summary"], limit=700),
                _mirror_text(row["body_excerpt"], limit=1400),
                _json_cell(row["related_json"], []),
                row["updated_at"],
            )
    finally:
        conn.close()


def sync_postgres_second_brain_content(*, limit: int = 0) -> Dict[str, Any]:
    db_path = settings.DEFAULT_SECOND_BRAIN_DB
    if not db_path.is_file():
        return {"ok": False, "backend": "postgres", "error": "second_brain_db_not_found", "path": str(db_path)}
    schema = ensure_postgres_schema()
    if not schema.get("ok"):
        return {"ok": False, "backend": "postgres", "error": "schema_apply_failed", "schema": schema}
    specs = [
        (
            "hapa_second_brain_content_items",
            [
                "item_id",
                "source_system",
                "external_id",
                "kind",
                "medium",
                "title",
                "creator_display",
                "canonical_url",
                "image_url",
                "description",
                "exposure_count",
                "personal_relevance",
                "source_confidence",
                "metadata_json",
                "source_updated_at",
            ],
            ["item_id"],
            iter_second_brain_content_item_rows(db_path, limit=limit),
        ),
        (
            "hapa_second_brain_content_chunks",
            [
                "chunk_id",
                "item_id",
                "source_system",
                "medium",
                "kind",
                "title",
                "creator_display",
                "seq",
                "char_start",
                "char_end",
                "text_excerpt",
                "summary",
                "personal_relevance",
                "source_updated_at",
            ],
            ["chunk_id"],
            iter_second_brain_content_chunk_rows(db_path, limit=limit),
        ),
        (
            "hapa_second_brain_wiki_articles",
            [
                "article_id",
                "slug",
                "title",
                "article_type",
                "summary",
                "body_excerpt",
                "related_json",
                "source_updated_at",
            ],
            ["article_id"],
            iter_second_brain_wiki_article_rows(db_path, limit=limit),
        ),
    ]
    table_results = [_copy_upsert_batched(table, columns, pk_columns, table_rows) for table, columns, pk_columns, table_rows in specs]
    ok = all(item.get("ok") for item in table_results)
    counts = {item["table"].replace("hapa_second_brain_", ""): item["rows"] for item in table_results}
    return {
        "ok": ok,
        "backend": "postgres",
        "schema": {"ok": True, "path": schema.get("schema_path")},
        "counts": counts,
        "tables": table_results,
    }


def ensure_elasticsearch_indexes() -> None:
    entity_mapping = {
        "settings": {"number_of_shards": 1, "number_of_replicas": 0},
        "mappings": {
            "properties": {
                "id": {"type": "keyword"},
                "entity_type": {"type": "keyword"},
                "source_id": {"type": "keyword"},
                "source_local_id": {"type": "keyword"},
                "title": {"type": "text", "fields": {"keyword": {"type": "keyword"}}},
                "summary": {"type": "text"},
                "search_text": {"type": "text"},
                "updated_at": {"type": "date"},
            }
        },
    }
    media_mapping = {
        "settings": {"number_of_shards": 1, "number_of_replicas": 0},
        "mappings": {
            "properties": {
                "id": {"type": "keyword"},
                "entity_id": {"type": "keyword"},
                "source_id": {"type": "keyword"},
                "path": {"type": "text", "fields": {"keyword": {"type": "keyword"}}},
                "mime_type": {"type": "keyword"},
                "sha256": {"type": "keyword"},
                "byte_size": {"type": "long"},
            }
        },
    }
    turn_mapping = {
        "settings": {"number_of_shards": 1, "number_of_replicas": 0},
        "mappings": {
            "properties": {
                "id": {"type": "keyword"},
                "entity_type": {"type": "keyword"},
                "source_id": {"type": "keyword"},
                "source_local_id": {"type": "keyword"},
                "thread_id": {"type": "keyword"},
                "platform": {"type": "keyword"},
                "turn_type": {"type": "keyword"},
                "model_slug": {"type": "keyword"},
                "title": {"type": "text", "fields": {"keyword": {"type": "keyword"}}},
                "summary": {"type": "text"},
                "search_text": {"type": "text"},
                "hapa_relevance_score": {"type": "double"},
                "learning_link_count": {"type": "integer"},
                "updated_at": {"type": "date"},
            }
        },
    }
    content_mapping = {
        "settings": {"number_of_shards": 1, "number_of_replicas": 0},
        "mappings": {
            "properties": {
                "id": {"type": "keyword"},
                "entity_type": {"type": "keyword"},
                "source_id": {"type": "keyword"},
                "source_local_id": {"type": "keyword"},
                "source_system": {"type": "keyword"},
                "medium": {"type": "keyword"},
                "kind": {"type": "keyword"},
                "article_type": {"type": "keyword"},
                "title": {"type": "text", "fields": {"keyword": {"type": "keyword"}}},
                "summary": {"type": "text"},
                "search_text": {"type": "text"},
                "semantic_terms": {"type": "text"},
                "semantic_terms_exact": {"type": "keyword"},
                "creator_display": {"type": "text", "fields": {"keyword": {"type": "keyword"}}},
                "canonical_url": {"type": "keyword"},
                "personal_relevance": {"type": "double"},
                "exposure_count": {"type": "integer"},
                "updated_at": {"type": "date"},
            }
        },
    }
    for index, mapping in [
        ("hapa_entities_v1", entity_mapping),
        ("hapa_media_v1", media_mapping),
        ("hapa_turns_v1", turn_mapping),
        (CONTENT_INDEX, content_mapping),
    ]:
        try:
            _http("HEAD", f"/{index}")
        except Exception:  # noqa: BLE001
            _http("PUT", f"/{index}", json.dumps(mapping).encode("utf-8"))
    _http(
        "PUT",
        f"/{CONTENT_INDEX}/_mapping",
        json.dumps({"properties": {"semantic_terms_exact": {"type": "keyword"}}}).encode("utf-8"),
    )


def ensure_elasticsearch_productivity_indexes() -> None:
    common_text = {"type": "text", "fields": {"keyword": {"type": "keyword"}}}
    metric_mapping = {
        "settings": {"number_of_shards": 1, "number_of_replicas": 0},
        "mappings": {"properties": {
            "document_kind": {"type": "keyword"}, "metric_id": {"type": "keyword"},
            "card_id": {"type": "keyword"}, "card_type": {"type": "keyword"},
            "label": common_text, "metric_group": {"type": "keyword"}, "persona_type": {"type": "keyword"},
            "entity_type": {"type": "keyword"}, "unit": {"type": "keyword"}, "operation": {"type": "keyword"},
            "chart_family": {"type": "keyword"}, "owner": {"type": "keyword"}, "source_id": {"type": "keyword"},
            "definition_version": {"type": "keyword"}, "description": {"type": "text"}, "formula_text": {"type": "text"},
            "aliases": {"type": "text", "fields": {"keyword": {"type": "keyword"}}}, "search_text": {"type": "text"},
            "protocol_tags": {"type": "keyword"}, "updated_at": {"type": "date"},
        }},
    }
    shape_mapping = {
        "settings": {"number_of_shards": 1, "number_of_replicas": 0},
        "mappings": {"properties": {
            "document_kind": {"type": "keyword"}, "shape_id": {"type": "keyword"}, "metric_id": {"type": "keyword"},
            "metric_ids": {"type": "keyword"}, "source_id": {"type": "keyword"}, "source_system": {"type": "keyword"},
            "source_type": {"type": "keyword"}, "adapter_name": {"type": "keyword"}, "status": {"type": "keyword"},
            "missing_fact": {"type": "boolean"}, "missing_freshness": {"type": "boolean"}, "divergence_flag": {"type": "boolean"},
            "completeness": {"type": "double"}, "lag_seconds": {"type": "double"}, "fact_count": {"type": "long"},
            "rows_scanned": {"type": "long"}, "rows_changed": {"type": "long"}, "latest_value": {"type": "double"},
            "left_metric_id": {"type": "keyword"}, "right_metric_id": {"type": "keyword"},
            "left_value": {"type": "double"}, "right_value": {"type": "double"}, "absolute_gap": {"type": "double"},
            "right_to_left_ratio": {"type": "double"}, "summary": {"type": "text"}, "search_text": {"type": "text"},
            "last_value_at": {"type": "date"}, "last_refresh_at": {"type": "date"}, "updated_at": {"type": "date"},
        }},
    }
    for index, mapping in [(PRODUCTIVITY_METRIC_INDEX, metric_mapping), (PRODUCTIVITY_SHAPE_INDEX, shape_mapping)]:
        try:
            _http("HEAD", f"/{index}")
        except Exception:  # noqa: BLE001
            _http("PUT", f"/{index}", json.dumps(mapping).encode("utf-8"))
    _http("POST", "/_aliases", json.dumps({"actions": [
        {"remove": {"alias": "hapa_productivity_metrics", "index": "*", "must_exist": False}},
        {"add": {"alias": "hapa_productivity_metrics", "index": PRODUCTIVITY_METRIC_INDEX}},
        {"remove": {"alias": "hapa_productivity_metric_shapes", "index": "*", "must_exist": False}},
        {"add": {"alias": "hapa_productivity_metric_shapes", "index": PRODUCTIVITY_SHAPE_INDEX}},
    ]}).encode("utf-8"))
    _http("PUT", f"/{PRODUCTIVITY_METRIC_INDEX}/_mapping", json.dumps({"properties": {
        "card_id": {"type": "keyword"}, "card_type": {"type": "keyword"},
    }}).encode("utf-8"))


def _latest_metric_totals(rows: Iterable[Dict[str, Any]]) -> Dict[str, float]:
    latest: Dict[Tuple[str, str], Dict[str, Any]] = {}
    for row in rows:
        key = (str(row.get("metric_id") or ""), str(row.get("segment") or "total"))
        if not key[0]:
            continue
        previous = latest.get(key)
        if previous is None or str(row.get("date") or "") >= str(previous.get("date") or ""):
            latest[key] = row
    totals: Dict[str, float] = defaultdict(float)
    for (metric_id, _segment), row in latest.items():
        totals[metric_id] += float(row.get("cumulative_value") or row.get("value") or 0)
    return dict(totals)


def sync_elasticsearch_productivity_metrics() -> Dict[str, Any]:
    """Rebuild searchable metric definitions and source/coverage/size-gap shapes."""
    from .metrics import metrics_catalog, metrics_export_json, metrics_freshness, metrics_sources

    ensure_elasticsearch_productivity_indexes()
    catalog = metrics_catalog().get("metrics", [])
    sources = metrics_sources().get("sources", [])
    freshness = metrics_freshness().get("freshness", [])
    facts = metrics_export_json({"limit": 100000}).get("rows", [])
    totals = _latest_metric_totals(facts)
    freshness_by_metric = {row["metric_id"]: row for row in freshness}
    source_by_id = {row["source_id"]: row for row in sources}
    metrics_by_source: Dict[str, List[str]] = defaultdict(list)
    now = _now_iso()
    metric_docs = []
    shape_docs = []
    for metric in catalog:
        metric_id = metric["metric_id"]
        source_id = str((metric.get("source_policy_json") or {}).get("source_id") or "")
        metrics_by_source[source_id].append(metric_id)
        definition = metric.get("operation_definition_json") or {}
        aliases = [metric_id.replace("_", " "), metric.get("label", ""), metric.get("entity_type", "")]
        metric_docs.append({
            "document_kind": "metric_definition_card", "metric_id": metric_id,
            "card_id": metric.get("definition_card_id"), "card_type": metric.get("definition_card_type"), "label": metric.get("label"),
            "metric_group": metric.get("metric_group"), "persona_type": metric.get("persona_type"),
            "entity_type": metric.get("entity_type"), "unit": metric.get("unit"),
            "operation": metric.get("definition_operation") or metric.get("default_operation"),
            "chart_family": metric.get("chart_family"), "owner": metric.get("owner"), "source_id": source_id,
            "definition_version": metric.get("definition_version"), "description": metric.get("description"),
            "formula_text": metric.get("formula_text"), "aliases": aliases,
            "search_text": " ".join(filter(None, aliases + [metric.get("metric_group", ""), metric.get("description", ""), metric.get("formula_text", ""), json.dumps(definition)])),
            "protocol_tags": ["hapa", "productivity-metrics", "overwind", "postgres-canonical"], "updated_at": now,
        })
        fresh = freshness_by_metric.get(metric_id) or {}
        source = source_by_id.get(source_id) or {}
        shape_docs.append({
            "document_kind": "metric_coverage", "shape_id": f"metric:{metric_id}", "metric_id": metric_id,
            "source_id": source_id, "source_system": source.get("source_system"), "source_type": source.get("source_type"),
            "adapter_name": source.get("adapter_name"), "status": fresh.get("status") or "missing_freshness",
            "missing_fact": metric_id not in totals, "missing_freshness": metric_id not in freshness_by_metric,
            "divergence_flag": bool(fresh.get("divergence_flag")), "completeness": fresh.get("completeness", 0),
            "lag_seconds": fresh.get("lag_seconds", 0), "fact_count": (fresh.get("evidence_json") or {}).get("fact_count", 0),
            "latest_value": totals.get(metric_id, 0), "last_value_at": fresh.get("last_value_at"),
            "last_refresh_at": fresh.get("last_refresh_at"), "updated_at": now,
            "summary": f"{metric.get('label')} coverage from {source_id or 'unregistered source'}; status {fresh.get('status') or 'missing'}.",
            "search_text": f"{metric_id} {metric.get('label')} {source_id} {source.get('source_system')} {fresh.get('status')} coverage freshness divergence",
        })
    for source_id, source in source_by_id.items():
        shape_docs.append({
            "document_kind": "source_shape", "shape_id": f"source:{source_id}", "source_id": source_id,
            "source_system": source.get("source_system"), "source_type": source.get("source_type"), "adapter_name": source.get("adapter_name"),
            "metric_ids": sorted(metrics_by_source.get(source_id, [])), "status": source.get("watermark_status") or "unknown",
            "rows_scanned": source.get("rows_scanned", 0), "rows_changed": source.get("rows_changed", 0),
            "last_refresh_at": source.get("last_success_at"), "updated_at": now,
            "summary": f"{source_id} serves {len(metrics_by_source.get(source_id, []))} productivity metrics.",
            "search_text": f"{source_id} {source.get('source_system')} {source.get('source_type')} {source.get('adapter_name')} {' '.join(metrics_by_source.get(source_id, []))}",
        })
    gap_specs = [
        ("repo-supporting-docs", "hapa_repo_documentation_size_bytes", "supporting_documentation_size_bytes", "Hapa repository documentation versus supporting documentation size"),
        ("second-brain-overwind-data", "second_brain_size_bytes", "data_size_bytes", "Second Brain footprint versus indexed non-media Hapa data"),
        ("data-media", "data_size_bytes", "media_size_bytes", "Indexed non-media data versus media asset footprint"),
    ]
    for shape_id, left_id, right_id, summary in gap_specs:
        left, right = totals.get(left_id, 0), totals.get(right_id, 0)
        shape_docs.append({
            "document_kind": "size_gap", "shape_id": f"gap:{shape_id}", "left_metric_id": left_id, "right_metric_id": right_id,
            "left_value": left, "right_value": right, "absolute_gap": abs(right - left),
            "right_to_left_ratio": right / left if left else 0, "status": "current", "summary": summary,
            "search_text": f"{summary} {left_id} {right_id} size gap compare index", "updated_at": now,
        })
    for index in (PRODUCTIVITY_METRIC_INDEX, PRODUCTIVITY_SHAPE_INDEX):
        _http("POST", f"/{index}/_delete_by_query?conflicts=proceed&refresh=true", json.dumps({"query": {"match_all": {}}}).encode("utf-8"))
    errors = 0
    for index, docs, id_field in [(PRODUCTIVITY_METRIC_INDEX, metric_docs, "metric_id"), (PRODUCTIVITY_SHAPE_INDEX, shape_docs, "shape_id")]:
        lines = []
        for doc in docs:
            lines.append(json.dumps({"index": {"_index": index, "_id": doc[id_field]}}, separators=(",", ":")))
            lines.append(json.dumps(doc, separators=(",", ":"), default=str))
        result = _bulk(lines) if lines else {"errors": False}
        errors += int(bool(result.get("errors")))
        _http("POST", f"/{index}/_refresh")
    return {"ok": errors == 0, "backend": "elasticsearch", "metric_index": PRODUCTIVITY_METRIC_INDEX,
            "shape_index": PRODUCTIVITY_SHAPE_INDEX, "metric_definitions": len(metric_docs), "shape_documents": len(shape_docs),
            "coverage_documents": len(catalog), "source_documents": len(sources), "size_gap_documents": len(gap_specs), "errors": errors}


def productivity_metric_search(query: str, *, limit: int = 20) -> Dict[str, Any]:
    body = {"size": max(1, min(int(limit), 100)), "query": {"multi_match": {
        "query": query or "productivity metrics", "fields": ["label^4", "aliases^3", "metric_id^3", "formula_text^2", "description^2", "search_text"]
    }}}
    result = _http("POST", "/hapa_productivity_metrics/_search", json.dumps(body).encode("utf-8"))
    hits = [{"score": hit.get("_score"), **hit.get("_source", {})} for hit in result.get("hits", {}).get("hits", [])]
    return {"ok": True, "backend": "elasticsearch", "schema": "hapa.metrics.search.v1", "query": query, "hits": hits, "count": len(hits)}


def productivity_metric_shapes(*, issues_only: bool = False, limit: int = 200) -> Dict[str, Any]:
    query = {"bool": {"should": [
        {"bool": {"filter": [{"term": {"document_kind": "metric_coverage"}}], "should": [
            {"term": {"missing_fact": True}}, {"term": {"missing_freshness": True}}, {"term": {"divergence_flag": True}},
            {"bool": {"must_not": {"term": {"status": "current"}}}},
        ], "minimum_should_match": 1}},
        {"bool": {"filter": [{"term": {"document_kind": "source_shape"}}], "must_not": [{"term": {"status": "completed"}}]}},
    ], "minimum_should_match": 1}} if issues_only else {"match_all": {}}
    body = {"size": max(1, min(int(limit), 500)), "sort": [{"document_kind": "asc"}, {"shape_id": "asc"}], "query": query}
    result = _http("POST", "/hapa_productivity_metric_shapes/_search", json.dumps(body).encode("utf-8"))
    hits = [hit.get("_source", {}) for hit in result.get("hits", {}).get("hits", [])]
    return {"ok": True, "backend": "elasticsearch", "schema": "hapa.metrics.shapes.v1", "issues_only": issues_only, "shapes": hits, "count": len(hits)}


def _compact_turn(row: Dict[str, Any]) -> Dict[str, Any]:
    snapshot = row.get("snapshot") if isinstance(row.get("snapshot"), dict) else {}
    return {
        "id": row.get("id"),
        "entity_type": row.get("entity_type"),
        "source_id": row.get("source_id"),
        "source_local_id": row.get("source_local_id"),
        "thread_id": snapshot.get("thread_id"),
        "platform": snapshot.get("platform"),
        "turn_type": snapshot.get("turn_type") or snapshot.get("card_type"),
        "model_slug": snapshot.get("model_slug"),
        "title": row.get("title"),
        "summary": row.get("summary"),
        "search_text": row.get("search_text"),
        "hapa_relevance_score": snapshot.get("hapa_relevance_score") or snapshot.get("score"),
        "learning_link_count": snapshot.get("learning_link_count"),
        "updated_at": row.get("updated_at"),
    }


def sync_elasticsearch(projection: Dict[str, Any] | None = None, *, limit: int = 0) -> Dict[str, Any]:
    projection = projection or load_projection()
    ensure_elasticsearch_indexes()
    turn_rows = [row for row in projection.get("entities", []) if row.get("entity_type") in TURN_ENTITY_TYPES]
    total = {"entities": 0, "media": 0, "turns": 0, "errors": 0}
    specs = [
        ("hapa_entities_v1", projection.get("entities", []), "entities", lambda row: {k: row.get(k) for k in ["id", "entity_type", "source_id", "source_local_id", "title", "summary", "search_text", "updated_at"]}),
        ("hapa_media_v1", projection.get("media", []), "media", lambda row: {k: row.get(k) for k in ["id", "entity_id", "source_id", "path", "mime_type", "sha256", "byte_size"]}),
        ("hapa_turns_v1", turn_rows, "turns", _compact_turn),
    ]
    for index, rows, kind, compact in specs:
        lines: List[str] = []
        for row in rows[:limit or None]:
            row_id = row.get("id")
            if not row_id:
                continue
            lines.append(json.dumps({"index": {"_index": index, "_id": row_id}}, separators=(",", ":")))
            lines.append(json.dumps(compact(row), separators=(",", ":"), default=str))
            if len(lines) >= 1000:
                result = _bulk(lines)
                total["errors"] += int(bool(result.get("errors")))
                total[kind] += len(lines) // 2
                lines = []
        if lines:
            result = _bulk(lines)
            total["errors"] += int(bool(result.get("errors")))
            total[kind] += len(lines) // 2
    _http("POST", "/hapa_entities_v1/_refresh")
    _http("POST", "/hapa_media_v1/_refresh")
    _http("POST", "/hapa_turns_v1/_refresh")
    return {"ok": total["errors"] == 0, "backend": "elasticsearch", "indexes": ["hapa_entities_v1", "hapa_media_v1", "hapa_turns_v1"], **total}


def iter_second_brain_content_docs(db_path: Path, *, limit: int = 0) -> Iterable[Dict[str, Any]]:
    conn = _readonly_second_brain(db_path)
    source_id = "second-brain-content-corpus"

    def semantic_term_list(target_type: str, target_id: str, *, max_terms: int = 32) -> List[str]:
        rows = conn.execute(
            """
            SELECT term
            FROM semantic_terms
            WHERE target_type=? AND target_id=?
            ORDER BY weight DESC, term
            LIMIT ?
            """,
            (target_type, target_id, max_terms),
        ).fetchall()
        return [row["term"] for row in rows]

    try:
        item_sql = f"""
            SELECT i.item_id, i.source_system, i.external_id, i.kind, i.medium, i.title,
                   i.creator_display, i.canonical_url, i.description, i.exposure_count,
                   COALESCE(rf.personal_relevance, 0) AS personal_relevance, i.updated_at
            FROM content_items i
            LEFT JOIN search_rank_features rf ON rf.target_type='item' AND rf.target_id=i.item_id
            ORDER BY i.source_system, i.updated_at DESC, i.item_id
            {_limit_sql(limit)}
        """
        for row in conn.execute(item_sql, _limit_params(limit)):
            summary = _mirror_text(row["description"], limit=900)
            title = _mirror_text(row["title"], limit=420)
            creator = _mirror_text(row["creator_display"], limit=240)
            semantic_terms = semantic_term_list("item", row["item_id"])
            yield {
                "id": f"content_item:{row['item_id']}",
                "entity_type": "content_item",
                "source_id": source_id,
                "source_local_id": row["item_id"],
                "source_system": row["source_system"],
                "medium": row["medium"],
                "kind": row["kind"],
                "title": title,
                "summary": summary,
                "search_text": " ".join(str(x or "") for x in [title, creator, summary, " ".join(semantic_terms)])[:5000],
                "semantic_terms": " ".join(semantic_terms),
                "semantic_terms_exact": semantic_terms,
                "creator_display": creator,
                "canonical_url": redact_private_refs(row["canonical_url"]),
                "personal_relevance": row["personal_relevance"],
                "exposure_count": row["exposure_count"],
                "updated_at": row["updated_at"],
            }

        chunk_sql = f"""
            SELECT c.chunk_id, c.item_id, i.source_system, i.medium, i.kind, i.title,
                   i.creator_display, c.seq, substr(c.text, 1, 900) AS text_excerpt,
                   COALESCE(cs.summary, substr(c.text, 1, 520)) AS summary,
                   COALESCE(rf.personal_relevance, 0) AS personal_relevance, i.updated_at
            FROM content_chunks c
            JOIN content_items i ON i.item_id=c.item_id
            LEFT JOIN chunk_summaries cs ON cs.chunk_id=c.chunk_id
            LEFT JOIN search_rank_features rf ON rf.target_type='chunk' AND rf.target_id=c.chunk_id
            ORDER BY i.source_system, c.item_id, c.seq
            {_limit_sql(limit)}
        """
        for row in conn.execute(chunk_sql, _limit_params(limit)):
            summary = _mirror_text(row["summary"], limit=520)
            text_excerpt = _mirror_text(row["text_excerpt"], limit=900)
            title = _mirror_text(row["title"], limit=420)
            creator = _mirror_text(row["creator_display"], limit=240)
            semantic_terms = semantic_term_list("chunk", row["chunk_id"])
            yield {
                "id": f"content_chunk:{row['chunk_id']}",
                "entity_type": "content_chunk",
                "source_id": source_id,
                "source_local_id": row["chunk_id"],
                "item_id": row["item_id"],
                "source_system": row["source_system"],
                "medium": row["medium"],
                "kind": row["kind"],
                "title": title,
                "summary": summary,
                "search_text": " ".join(str(x or "") for x in [title, creator, summary, text_excerpt, " ".join(semantic_terms)])[:5000],
                "semantic_terms": " ".join(semantic_terms),
                "semantic_terms_exact": semantic_terms,
                "creator_display": creator,
                "personal_relevance": row["personal_relevance"],
                "updated_at": row["updated_at"],
            }

        article_sql = f"""
            SELECT article_id, slug, title, article_type, summary, substr(body_md, 1, 1400) AS body_excerpt, updated_at
            FROM wiki_articles
            ORDER BY updated_at DESC, slug
            {_limit_sql(limit)}
        """
        for row in conn.execute(article_sql, _limit_params(limit)):
            summary = _mirror_text(row["summary"], limit=700)
            body_excerpt = _mirror_text(row["body_excerpt"], limit=1400)
            title = _mirror_text(row["title"], limit=420)
            semantic_terms = semantic_term_list("article", row["slug"])
            yield {
                "id": f"wiki_article:{row['slug']}",
                "entity_type": "wiki_article",
                "source_id": source_id,
                "source_local_id": row["slug"],
                "article_id": row["article_id"],
                "article_type": row["article_type"],
                "title": title,
                "summary": summary,
                "search_text": " ".join(str(x or "") for x in [title, row["article_type"], summary, body_excerpt, " ".join(semantic_terms)])[:5000],
                "semantic_terms": " ".join(semantic_terms),
                "semantic_terms_exact": semantic_terms,
                "updated_at": row["updated_at"],
            }
    finally:
        conn.close()


def sync_elasticsearch_second_brain_content(*, limit: int = 0) -> Dict[str, Any]:
    db_path = settings.DEFAULT_SECOND_BRAIN_DB
    if not db_path.is_file():
        return {"ok": False, "backend": "elasticsearch", "error": "second_brain_db_not_found", "path": str(db_path)}
    ensure_elasticsearch_indexes()
    total = {"content": 0, "errors": 0}
    by_type: Dict[str, int] = {}
    lines: List[str] = []
    for row in iter_second_brain_content_docs(db_path, limit=limit):
        row_id = row.get("id")
        if not row_id:
            continue
        lines.append(json.dumps({"index": {"_index": CONTENT_INDEX, "_id": row_id}}, separators=(",", ":")))
        lines.append(json.dumps(row, separators=(",", ":"), default=str))
        by_type[row.get("entity_type", "unknown")] = by_type.get(row.get("entity_type", "unknown"), 0) + 1
        if len(lines) >= 1000:
            result = _bulk(lines)
            total["errors"] += int(bool(result.get("errors")))
            total["content"] += len(lines) // 2
            lines = []
    if lines:
        result = _bulk(lines)
        total["errors"] += int(bool(result.get("errors")))
        total["content"] += len(lines) // 2
    _http("POST", f"/{CONTENT_INDEX}/_refresh")
    return {"ok": total["errors"] == 0, "backend": "elasticsearch", "index": CONTENT_INDEX, "by_type": by_type, **total}


def _resp_command(parts: Iterable[str]) -> bytes:
    encoded = [str(p).encode("utf-8") for p in parts]
    out = [f"*{len(encoded)}\r\n".encode("ascii")]
    for part in encoded:
        out.append(f"${len(part)}\r\n".encode("ascii"))
        out.append(part + b"\r\n")
    return b"".join(out)


def _redis_pipe(commands: Iterable[Tuple[str, ...]]) -> str:
    payload = b"".join(_resp_command(cmd) for cmd in commands)
    proc = subprocess.run([REDIS_CLI, "--pipe"], input=payload, capture_output=True, check=False)
    return (proc.stdout + proc.stderr).decode("utf-8", errors="replace")


def _redis_json_command(*parts: str) -> Tuple[bool, Any, str]:
    proc = subprocess.run([REDIS_CLI, "--json", *parts], text=True, capture_output=True, check=False)
    if proc.returncode != 0:
        return False, None, (proc.stderr or proc.stdout).strip()
    try:
        return True, json.loads(proc.stdout or "null"), ""
    except json.JSONDecodeError:
        return False, None, "invalid_redis_json"


def sync_redis_productivity_metrics(*, limit: int = 100) -> Dict[str, Any]:
    """Relay durable metric outbox rows into bounded, non-canonical Redis views."""
    schema = ensure_postgres_schema()
    if not schema.get("ok"):
        return schema
    pending = _psql_lines(f"""
SELECT json_build_object(
  'id', id,
  'event_type', event_type,
  'metric_id', metric_id,
  'fact_id', fact_id,
  'payload', payload,
  'created_at', created_at
)::text
FROM hapa_metric_outbox
WHERE delivered_redis_at IS NULL
ORDER BY id
LIMIT {max(1, min(int(limit), 1000))};
""")
    if not pending.get("ok"):
        return {"ok": False, "backend": "redis", "error": "metric_outbox_read_failed", "detail": pending.get("stderr", "")}

    from .metrics import metrics_freshness, metrics_summary

    events = [json.loads(line) for line in pending["lines"]]
    delivered: List[int] = []
    failures: List[Dict[str, Any]] = []
    hot_metrics = set()
    for event in events:
        payload = event.get("payload") or {}
        metric_ids = payload.get("metrics") or ([event.get("metric_id")] if event.get("metric_id") else [])
        metric_ids = sorted({str(metric_id) for metric_id in metric_ids if metric_id})
        generated_at = str(payload.get("generated_at") or event.get("created_at") or _now_iso())
        public_event = {
            "schema": "hapa.metrics.live-event.v1",
            "outbox_id": event["id"],
            "event_type": event.get("event_type"),
            "metric_ids": metric_ids,
            "source_id": payload.get("source_id"),
            "adapter": payload.get("adapter"),
            "fact_count": payload.get("facts"),
            "generated_at": generated_at,
            "canonical_backend": "postgres",
        }
        commands: List[Tuple[str, ...]] = []
        for metric_id in metric_ids:
            summary = metrics_summary({"metric_ids": [metric_id]})
            freshness = metrics_freshness({"metric_ids": [metric_id]})
            packet = {
                "schema": "hapa.metrics.hot-packet.v1",
                "metric_id": metric_id,
                "generated_at": generated_at,
                "latest": summary.get("latest", []),
                "freshness": freshness.get("freshness", []),
                "canonical_backend": "postgres",
                "cache_ttl_seconds": 900,
            }
            commands.append(("SET", f"hapa:metrics:latest:{metric_id}", json.dumps(packet, separators=(",", ":")), "EX", "900"))
            hot_metrics.add(metric_id)
        event_json = json.dumps(public_event, separators=(",", ":"))
        commands.extend([
            ("XADD", "hapa:metrics:stream", "MAXLEN", "~", "10000", "*", "event", event_json),
            ("PUBLISH", "hapa:metrics:refresh", event_json),
        ])
        proc = subprocess.run([REDIS_CLI, "--pipe"], input=b"".join(_resp_command(command) for command in commands), capture_output=True, check=False)
        output = (proc.stdout + proc.stderr).decode("utf-8", errors="replace")
        if proc.returncode == 0 and "errors: 0" in output:
            delivered.append(int(event["id"]))
        else:
            failure = {"outbox_id": event["id"], "error": output.strip()[-500:] or "redis_delivery_failed"}
            failures.append(failure)
            subprocess.run([
                REDIS_CLI, "XADD", "hapa:metrics:deadletter", "MAXLEN", "~", "1000", "*",
                "event", event_json, "error", failure["error"],
            ], text=True, capture_output=True, check=False)

    if delivered:
        ids = ",".join(str(event_id) for event_id in delivered)
        updated = _psql_lines(f"UPDATE hapa_metric_outbox SET delivered_redis_at=now() WHERE id IN ({ids}) RETURNING id;")
        if not updated.get("ok"):
            return {"ok": False, "backend": "redis", "error": "delivery_checkpoint_failed", "delivered_to_redis": delivered, "detail": updated.get("stderr", "")}
    subprocess.run([REDIS_CLI, "EXPIRE", "hapa:metrics:stream", "604800"], text=True, capture_output=True, check=False)
    subprocess.run([REDIS_CLI, "EXPIRE", "hapa:metrics:deadletter", "604800"], text=True, capture_output=True, check=False)
    return {
        "ok": not failures,
        "backend": "redis",
        "canonical_backend": "postgres",
        "pending_read": len(events),
        "delivered": len(delivered),
        "hot_metrics": len(hot_metrics),
        "failures": failures,
        "stream": "hapa:metrics:stream",
        "deadletter": "hapa:metrics:deadletter",
        "hot_ttl_seconds": 900,
        "stream_maxlen": 10000,
    }


def productivity_metrics_live(*, count: int = 50) -> Dict[str, Any]:
    requested = max(1, min(int(count), 200))
    ok, entries, error = _redis_json_command("XREVRANGE", "hapa:metrics:stream", "+", "-", "COUNT", str(requested))
    if ok:
        return {
            "ok": True,
            "backend": "redis",
            "canonical_backend": "postgres",
            "schema": "hapa.metrics.live.v1",
            "events": entries or [],
            "count": len(entries or []),
            "replay_bounds": {"maxlen": 10000, "ttl_seconds": 604800},
        }
    from .metrics import metrics_summary
    return {
        "ok": True,
        "backend": "postgres_fallback",
        "canonical_backend": "postgres",
        "schema": "hapa.metrics.live.v1",
        "events": [],
        "count": 0,
        "warning": error or "redis_unavailable",
        "snapshot": metrics_summary(),
    }


def sync_redis(projection: Dict[str, Any] | None = None, *, limit: int = 0) -> Dict[str, Any]:
    projection = projection or load_projection()
    commands: List[Tuple[str, ...]] = []
    count = 0
    hot_counts = {"threads": 0, "turns": 0, "turn_cards": 0, "wisdom_cards": 0}
    for row in projection.get("entities", [])[:limit or None]:
        row_id = row.get("id")
        if not row_id:
            continue
        summary = {k: row.get(k) for k in ["id", "entity_type", "source_id", "source_local_id", "title", "summary", "updated_at"]}
        commands.append(("SET", f"overwind:entity:{row_id}", json.dumps(summary, separators=(",", ":"))))
        if row.get("entity_type") == "agent_archetype":
            commands.append(("SET", f"overwind:avatar-agent-archetype:{row.get('source_local_id')}", json.dumps(summary, separators=(",", ":"))))
        if row.get("entity_type") == "hapa_thread":
            commands.append(("SET", f"overwind:thread:{row.get('source_local_id')}", json.dumps(summary, separators=(",", ":"))))
            hot_counts["threads"] += 1
        if row.get("entity_type") == "hapa_turn":
            commands.append(("SET", f"overwind:turn:{row.get('source_local_id')}", json.dumps(summary, separators=(",", ":"))))
            hot_counts["turns"] += 1
        if row.get("entity_type") == "hapa_turn_card":
            commands.append(("SET", f"overwind:turn-card:{row.get('source_local_id')}", json.dumps(summary, separators=(",", ":"))))
            hot_counts["turn_cards"] += 1
        if row.get("entity_type") == "hapa_wisdom_card":
            commands.append(("SET", f"overwind:wisdom-card:{row.get('source_local_id')}", json.dumps(summary, separators=(",", ":"))))
            hot_counts["wisdom_cards"] += 1
        count += 1
        if len(commands) >= 1000:
            _redis_pipe(commands)
            commands = []
    # Seed demo attach pack hot keys for known avatar refs.
    for ref in ["blue", "red", "reaper"]:
        pack = attach_pack("avatar", ref, preload=False)
        if pack.get("ok"):
            key = f"overwind:attach-pack:avatar:{ref}"
            commands.append(("SET", key, json.dumps(pack, separators=(",", ":"))))
            commands.append(("EXPIRE", key, "86400"))
    if commands:
        _redis_pipe(commands)
    ping = subprocess.run([REDIS_CLI, "ping"], text=True, capture_output=True, check=False)
    return {"ok": ping.returncode == 0, "backend": "redis", "entity_keys": count, "hot_keys": hot_counts, "attach_packs_seeded": 3, "ping": ping.stdout.strip()}


def native_sync(*, limit: int = 0) -> Dict[str, Any]:
    projection = load_projection()
    postgres = sync_postgres_second_brain()
    postgres_content = sync_postgres_second_brain_content(limit=limit)
    es = sync_elasticsearch(projection, limit=limit)
    es_content = sync_elasticsearch_second_brain_content(limit=limit)
    redis = sync_redis(projection, limit=limit)
    return {
        "ok": bool(postgres.get("ok") and postgres_content.get("ok") and es.get("ok") and es_content.get("ok") and redis.get("ok")),
        "postgres": postgres,
        "postgres_content": postgres_content,
        "elasticsearch": es,
        "elasticsearch_content": es_content,
        "redis": redis,
    }
