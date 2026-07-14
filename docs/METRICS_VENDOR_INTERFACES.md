# Productivity Metrics Vendor Interfaces

## Source Contract

Overwind is the metrics vendor, with Postgres as durable normalized truth.
Elasticsearch serves rebuildable definition/shape retrieval and Redis serves
bounded live delivery. Source systems retain authoring custody; static dashboard
exports are compatibility artifacts only.

All public interfaces expose aggregate, path-redacted data. They do not publish
raw Hapa Turn text, receipt details, private filesystem paths, or source-ledger
records.

## Human Interface

The Hapa Productivity Metrics Dashboard runs at `http://127.0.0.1:8897/` and
queries Overwind first. It provides date and trailing-window controls,
day/week/month/year groupings, persona and index filters, chart details, metric
definitions, freshness, source mode, and consolidated tables. A visible fallback
banner identifies compatibility JSON when Overwind is unavailable.

## Agent Interface

Agents should use:

- `GET /v1/metrics/search?q=...` to discover metric definitions and aliases.
- `GET|POST /v1/metrics/query` for grouped facts.
- `GET /v1/metrics/shapes?issues_only=true` for missing, stale, divergent, and
  size-gap evidence.
- `GET /v1/metrics/sources` and `/v1/metrics/freshness` for provenance.
- `GET|POST /v1/metrics/bundle` for a prepared analysis package.

Derived reports should retain the returned `bundle_id`, metric IDs, source IDs,
date range, grain, operation, and freshness state.

## App Interface

Hapa apps should request a bounded bundle rather than scrape the dashboard DOM:

```bash
curl -fsS -X POST http://127.0.0.1:8788/v1/metrics/bundle \
  -H 'Content-Type: application/json' \
  -d '{"metric_ids":["hapa_turns","turns_per_node"],"grain":"month","trailing_count":12,"trailing_unit":"month"}'
```

Bundle schema `hapa.metrics.bundle.v1` contains:

- selected definition/freshness Cards with chart-family hints.
- grouped metric rows and latest values.
- only the relevant sanitized source contracts.
- the accepted query and a stable query-derived bundle ID.
- explicit source hierarchy and consumer rules.

Apps needing interchange files can use the Postgres-backed JSON and CSV export
endpoints. Apps needing update notifications can poll `/v1/metrics/live`; Redis
delivery is bounded and Postgres remains the recovery authority.

## Failure Semantics

- Query and bundle failures are explicit JSON errors; consumers must not silently
  substitute browser-local state.
- `/v1/metrics/live` reports `postgres_fallback` if Redis is unavailable.
- Dashboard compatibility fallback is visibly labeled and never presented as
  live Overwind data.
- Elasticsearch or Redis loss does not remove canonical facts or definitions.
