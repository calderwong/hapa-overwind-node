# Productivity Metrics Warehouse

Status: schema contract added, 2026-06-30.

## Role

Overwind is the long-term metrics vendor for the Hapa Productivity Metrics
Dashboard. The dashboard should not keep stitching Second Brain, Hapa Turns,
spend, repository, documentation, media, card, skill, capability, and node data
through brittle browser or app-level calls.

Source systems remain canonical. Overwind mirrors and normalizes the metrics
needed for cross-app dashboards, agent queries, and investment decisions.

## Storage Roles

- Postgres stores canonical metric facts, metric catalog rows, definitions, time
  buckets, sources, watermarks, freshness, exports, and outbox events.
- Elasticsearch indexes metric definitions, source shapes, size gaps, and
  supporting cards/nodes/skills/capabilities/docs for retrieval.
- Redis carries live metric packets, refresh notices, and dashboard subscription
  coordination.
- Static JSON/CSV exports remain compatibility outputs for the current
  dashboard.

## Tables

- `hapa_metric_sources`: source-system registry for Second Brain, Hapa Turns,
  spend ledger, filesystem roots, repository/doc scans, and app adapters.
- `hapa_metric_catalog`: one row per dashboard metric, including group, unit,
  persona/entity shape, default operation, owner, and chart metadata.
- `hapa_metric_definitions`: formulas and operation semantics such as count,
  cumulative, average, ratio, share, and normalized index.
- `hapa_metric_time_buckets`: day/week/month/year/trailing periods.
- `hapa_metric_facts`: long-table metric rows for dashboard charts and API
  queries.
- `hapa_metric_watermarks`: adapter cursor and run status per source.
- `hapa_metric_freshness`: lag, completeness, divergence, and evidence per
  metric/source pair.
- `hapa_metric_reconciliation_runs`: durable source-versus-mirror parity runs,
  counts, completeness, and bounded discrepancy samples.
- `hapa_metric_file_roots`: declared filesystem roots, scopes, discovery method,
  indexed counts, bytes, and status.
- `hapa_metric_file_index`: private relative-path index with type flags, bytes,
  lines, words, timestamps, and bounded text hashes.
- `hapa_metric_exports`: compatibility JSON/CSV export runs.
- `hapa_metric_outbox`: pending metric events for Elasticsearch and Redis
  subscribers.

## Dashboard Migration

The current dashboard exports use this shape:

`date, period_day, period_week, period_month, period_year, metric_id, metric_label, metric_group, persona_type, entity_type, segment, value, cumulative_value, unit, source, confidence, notes`

That maps directly into `hapa_metric_facts` with definitions in
`hapa_metric_catalog` and `hapa_metric_definitions`.

The first adapter should ingest the current `public/data/consolidated_metrics.csv`
as a compatibility source, then replace that file-level ingest with direct
Second Brain, Hapa Turns, spend, and filesystem adapters.

Current compatibility import:

```bash
python3 -m hapa_overwind metrics-import
```

Override the input with `HAPA_PRODUCTIVITY_METRICS_CSV` or `--input`.

Direct Hapa Turn adapter:

```bash
python3 -m hapa_overwind metrics-sync-turns
```

This adapter reads canonical `ai_chat_turns` rows from Second Brain, writes only
daily aggregate counts/word counts to the metrics warehouse, and reconciles all
turn IDs plus stable mirror fields against `hapa_second_brain_turns`. Successful
direct facts supersede the five matching compatibility-CSV series to prevent
double counting. Reconciliation runs are durable in
`hapa_metric_reconciliation_runs`, and operator reports are written under
`~/.hapa-overwind/metrics-reconciliation/`.

Refresh every implemented direct source adapter:

```bash
python3 -m hapa_overwind metrics-sync-sources
```

This refreshes Hapa Turns, AI spend, Second Brain actor/Card/wiki/node
registries, installed skill/capability manifests, Avatar Dashboard, and the four
productivity ratios. `GET /v1/metrics/sources` returns each sanitized source
declaration, including cursor, confidence, redaction boundary, and superseded
compatibility source.

## Query Requirements

The API layer should support:

- explicit start/end date range.
- trailing unit/count windows.
- day, week, month, and year grains.
- persona filters: human, avatar, agent, model, Hapa app.
- entity filters: node, card, skill, capability, app, avatar.
- operations: count, total, cumulative, average, ratio, share, normalized index.
- freshness and source-health filters.

Implemented Postgres-backed endpoints:

- `GET /v1/metrics/catalog`
- `GET|POST /v1/metrics/query`
- `GET|POST /v1/metrics/summary`
- `GET /v1/metrics/sources`
- `GET|POST /v1/metrics/freshness`
- `GET /v1/metrics/exports/dashboard-data.json`
- `GET /v1/metrics/exports/consolidated_metrics.csv`
- `GET /v1/metrics/search`
- `GET /v1/metrics/shapes`
- `GET /v1/metrics/live`
- `GET /v1/metrics/cards`

## Metric Definition Cards

`hapa_metric_definition_cards` mirrors every active metric definition into one
durable card-like Postgres record. Each record has a stable
`hapa-metric-definition-<metric_id>` ID, version, owner, unit, operation,
chart family, source ID, confidence, sanitized content, and provenance.

These records are intentionally labeled `card_like_pre_cutover` in provenance:
the universal immutable Hapa Card plane remains separately release-gated. The
stable Card IDs already flow through the catalog, prepared bundles,
Elasticsearch definition documents, and dashboard Chart Details. Second Brain
agents and Hapa apps can enumerate them through `/v1/metrics/cards` or discover
them through `/v1/metrics/search` without reading dashboard files.

Example:

```bash
curl -fsS "http://127.0.0.1:8788/v1/metrics/query?metric_ids=hapa_turns&grain=month&trailing_count=12&trailing_unit=month"
```

All dashboard-facing responses are aggregate, path-redacted bundles. The source
endpoint redacts `source_ref` by default. A local operator may request private
references only with configured bearer authentication, the
`X-Hapa-Private-Access: true` header, and `include_private_refs=true`; see
`docs/PUBLICATION_BOUNDARY.md`.

## Elasticsearch Retrieval And Shape Indexes

`python3 -m hapa_overwind metrics-sync-search` rebuilds two versioned indexes:

- `hapa_productivity_metrics_v1` (alias `hapa_productivity_metrics`) stores one
  sanitized definition document per metric. Exact fields cover IDs, groups,
  persona/entity types, units, operations, owners, source IDs, versions, and
  protocol tags; analyzed fields cover labels, aliases, descriptions, formulas,
  and combined search text.
- `hapa_productivity_metric_shapes_v1` (alias
  `hapa_productivity_metric_shapes`) stores metric coverage, source shape, and
  size-gap documents. Typed fields support missing-fact, missing-freshness,
  divergence, completeness, lag, fact-count, source-row, and left/right size
  comparisons.

These indexes are rebuildable Postgres projections. They contain no raw turn
text or private filesystem paths and never become durable metric truth.

```bash
python3 -m hapa_overwind metrics-search "supporting documentation size"
python3 -m hapa_overwind metrics-shapes --issues-only
curl -fsS "http://127.0.0.1:8788/v1/metrics/shapes?issues_only=true"
```

## Board

Implementation is tracked on the Overwind board under `hapa-app-hapa-overwind-node`
with cards prefixed `ow-metrics-*`.
