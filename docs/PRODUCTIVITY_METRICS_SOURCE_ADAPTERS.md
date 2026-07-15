# Productivity Metrics Source Adapters

Overwind owns normalized metrics facts; each source ledger, database, registry,
or filesystem remains canonical for its own records. Every adapter must declare
its source, cursor, confidence, redaction boundary, and superseded compatibility
facts before it can replace a snapshot series.

## Second Brain Hapa Turns

- Canonical source: Second Brain SQLite, table `ai_chat_turns`.
- Overwind mirror: Postgres table `hapa_second_brain_turns`.
- Metrics: `hapa_turns`, `turn_user_words`, `turn_ai_words`,
  `estimated_turn_tokens`, `turns_per_time_period`, and
  `average_daily_turns_per_time_period`.
- Cursor: `updated_at` plus stable `turn_id`; current v1 performs an idempotent
  full daily-aggregate replacement while the source remains SQLite.
- Confidence: 1.0 for source counts and deterministic text word counts. The
  token proxy is confidence 0.7: input and output text are each estimated at
  four characters per token and rounded up per message. It excludes hidden
  reasoning, tool payloads, cached context, images/audio, and provider-specific
  tokenization, so it must not be presented as billed usage.
- Redaction: raw `user_text` and `assistant_text` never enter the metrics tables,
  Elasticsearch metrics indexes, Redis packets, exports, or dashboard bundles.
- Reconciliation: every source/mirror turn ID is compared along with thread,
  platform, turn index, model, started, completed, and updated fields. Counts,
  samples, completeness, and status are stored in
  `hapa_metric_reconciliation_runs` and `hapa_metric_freshness`.
- Compatibility replacement: direct facts supersede the six matching facts
  from `hapa-productivity-dashboard-csv` so API totals have one owner.

## Indexed Filesystem Roots

- Canonical root contract: `config/productivity-metric-roots.json`.
- Durable index: `hapa_metric_file_roots` and `hapa_metric_file_index` in
  Postgres, with relative path, type flags, bytes, lines, words, timestamps, and
  bounded text hashes.
- Discovery: explicit Hapa/wiki/Second Brain/dashboard/asset roots plus Desktop
  Hapa repositories that carry an app marker such as `AGENTS.md`, `README.md`,
  `package.json`, or `pyproject.toml`.
- Cursor: root-registry hash plus relative path, mtime, size, and text hash.
- Redaction: root paths and relative paths stay private; dashboards receive root
  labels and aggregate metrics only.
- Metrics: Hapa repo LOC/size/docs, supporting docs count/words/size, ecosystem
  LOC/docs, image/video counts, Second Brain size, data/media bytes, and total
  indexed footprint.

Run independently with `python3 -m hapa_overwind metrics-index-files`.

## AI Spend Ledger

- Canonical source: AI Spend Ledger SQLite, table `transactions`.
- Cursor: transaction `date` plus stable `id`; daily vendor aggregates replace
  prior facts idempotently.
- Confidence: transaction confidence maps high=1.0, medium=0.8, low=0.6.
- Redaction: receipt ids, Gmail message ids, notes, and source receipt content do
  not enter Overwind metrics or dashboard bundles.

## Second Brain Registries

- Canonical sources: `information_actors`, typed Hapa `content_items`,
  `hapa_turn_cards`, `turn_wisdom_cards`, `wiki_articles`, and `hapa_nodes`.
- Metrics: humans, Hapa Cards by card type, wiki articles by type, and nodes by
  node type.
- Cursor: each table's `updated_at` plus stable primary id.
- Redaction: only event date, type segment, and count are persisted as metrics.

## Installed Skill And Capability Manifests

- Canonical source: deduplicated `hapa-*/SKILL.md` manifests under configured
  Agent Skill roots, with `.agents` precedence over compatibility copies.
- Classification: `hapa-capability-*` records are capabilities; other `hapa-*`
  records are reusable skills.
- Cursor: manifest mtime plus content hash and stable skill directory name.
- Redaction: manifest bodies and local root paths are excluded from aggregate
  facts and public bundles.

## Avatar Dashboard Registry

- Canonical source: Avatar Dashboard `avatar-index.json`, collection `avatars`.
- Cursor: index `generatedAt`, file hash, and stable avatar id.
- Redaction: only type and inferred first-asset date enter metrics. Avatar names,
  OCR, dossiers, and media paths stay in the owning app.

## Productivity Ratios

- Canonical inputs: direct Overwind facts for Hapa Turns, nodes, Cards, skills,
  and capabilities.
- Metrics: Turns/Node, Turns/Card, Turns/Skill, and Turns/Capability.
- Formula: cumulative canonical turns divided by the cumulative canonical
  denominator at each source-change date.
- Cursor: base metric latest date plus a deterministic source-fact hash.
- Redaction: ratios contain aggregate numbers only.
