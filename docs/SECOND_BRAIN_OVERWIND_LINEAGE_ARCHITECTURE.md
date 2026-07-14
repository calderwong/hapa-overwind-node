# Second Brain / Overwind Lineage Architecture

Status: active hardening slice, 2026-06-29.

## Source Contract

Second Brain remains the private source of truth for AI chat import, Hapa Turn mining, card generation, full raw messages, full assistant responses, skill evidence, and refresh ledgers.

Overwind mirrors compact, rebuildable records that need beefier retrieval and runtime serving:

- `hapa_thread`: imported ChatGPT/Codex/Grok/Hermes/etc. thread metadata.
- `hapa_turn`: compact turn summaries, prompt/response excerpts, labels, reusable insights, skill signals, and learning-link summaries.
- `hapa_turn_card`: card/title/image prompt/tag records generated from turns.
- `hapa_wisdom_card`: synthesized wisdom cards with source-turn provenance.
- `turn_result_link` edges from turns to generated turn cards.
- `content_item`: compact Second Brain source/artifact/card item metadata and searchable text excerpts.
- `content_chunk`: compact source text chunks for broad evidence candidate retrieval.
- `wiki_article`: Second Brain wiki article metadata and searchable article body excerpts.

Raw `assistant_text` stays in Second Brain. Overwind stores compact redacted excerpts plus `full_response_ref` so agents can route back to the private source when they need full context; public candidate fields redact local filesystem paths and `file:///` URIs.

## Storage Roles

The dev JSON projection is a smoke/debug fallback. It proves adapter shape and gives the stdlib CLI something to search locally.

Postgres is the durable mirror layer. `schema/postgres.sql` defines typed tables for Second Brain threads, turns, turn cards, result links, wisdom cards, content items, content chunks, wiki articles, and mirror runs. `python3 -m hapa_overwind native-sync` writes these typed mirror tables before feeding Elasticsearch and Redis. The Hapa Turns mirror treats Second Brain as the complete source set, deletes stale mirror rows when upstream records disappear, and records source counts, inserted/updated/deleted/unchanged change counts, duration, source lag, status, and failed-row evidence in `hapa_second_brain_mirror_runs`. Generic entity/media/outbox write-through is still pending.

Elasticsearch is the retrieval layer. `native-sync` writes generic entities to `hapa_entities_v1`, media to `hapa_media_v1`, compact turn/card/wisdom docs to `hapa_turns_v1`, and compact item/chunk/article docs to `hapa_second_brain_content_v1`. Content docs include compact top `semantic_terms` as searchable text plus exact `semantic_terms_exact` keyword arrays from Second Brain so Overwind retrieval can be tuned against the old SQLite semantic matcher without mirroring full private source text.

Redis is the hot-path layer. `native-sync` writes `overwind:turn:*`, `overwind:turn-card:*`, `overwind:thread:*`, and `overwind:wisdom-card:*` keys for realtime agent/app lookups. Heavy Second Brain lineage jobs also use Redis for runtime coordination: `overwind:job:lease:turn-result-lineage` is the single-writer lease, and `overwind:job:progress:turn-result-lineage:<run_id>` is the progress/crash ledger.

## Current Implementation

- Source DB path: `HAPA_SECOND_BRAIN_DB`, defaulting to the live local Second Brain SQLite database.
- Adapter: `hapa_overwind.adapters.adapt_second_brain_hapa_turns`.
- Postgres turn backfill and incremental mirror reconciliation: `hapa_overwind.native.sync_postgres_second_brain`, invoked by `python3 -m hapa_overwind native-sync`. Inspect the latest CDC/backfill evidence with `SELECT counts_json, change_counts_json, duration_seconds, source_lag_seconds, failed_rows_json FROM hapa_second_brain_mirror_runs ORDER BY started_at DESC LIMIT 1;`.
- Postgres content backfill: `hapa_overwind.native.sync_postgres_second_brain_content`, invoked by `python3 -m hapa_overwind native-sync`.
- Projection entities: `hapa_thread`, `hapa_turn`, `hapa_turn_card`, `hapa_wisdom_card`, `content_item`, `content_chunk`, `wiki_article`.
- Projection edges: `thread_has_turn`, `turn_follows_turn`, `turn_compressed_into_card`, `turn_lineage_compressed_into_card`, `turn_supports_wisdom_card`.
- Native indexes: `hapa_turns_v1`, `hapa_second_brain_content_v1`.
- Candidate retrieval API: `python3 -m hapa_overwind lineage-candidates "query" --type hapa_turn` and `GET /v1/lineage/candidates?q=...&types=hapa_turn`.
- Batch candidate retrieval API: `python3 -m hapa_overwind lineage-candidates-batch --input <json>` and `POST /v1/lineage/candidates/batch`; implemented with Elasticsearch `_msearch` against `hapa_turns_v1`.
- Content candidate retrieval API: `python3 -m hapa_overwind content-candidates "query" --type wiki_article` and `GET /v1/content/candidates?q=...&types=wiki_article`.
- Content batch candidate retrieval API: `python3 -m hapa_overwind content-candidates-batch --input <json>` and `POST /v1/content/candidates/batch`; implemented with Elasticsearch `_msearch` against `hapa_second_brain_content_v1` and optional per-request `terms` / `semantic_terms` exact-term boosts.
- Lineage runtime keys: `overwind:job:lease:turn-result-lineage` defaults to a four-hour TTL from `HAPA_LINEAGE_REDIS_LEASE_TTL_SECONDS`; progress keys default to seven days from `HAPA_LINEAGE_REDIS_PROGRESS_TTL_SECONDS`. Snapshots also land in Second Brain `turn_result_run_heartbeats` and `turn_result_runs.metadata_json.last_heartbeat`.
- Smoke route: `python3 -m hapa_overwind smoke` includes `search_hapa_turns`, `lineage_candidates`, and `content_candidates`.

## Agent Entry Path

Agents entering through Overwind should read:

1. `README.md` for runtime commands, source paths, and capability names.
2. `docs/NATIVE_RUNTIME.md` for Postgres/Redis/Elasticsearch operational status.
3. This document for Second Brain/Overwind ownership boundaries.
4. Second Brain `AGENTS.md`, `docs/CLI.md`, and `docs/API.md` before changing mining or lineage commands.

Agents entering through Second Brain should use Second Brain APIs for full private context and Overwind candidate retrieval for broad cross-app lookup:

```bash
cd /Users/calderwong/Desktop/hapa-overwind-node
python3 -m hapa_overwind lineage-candidates "Overwind Hapa Turns" --type hapa_turn
python3 -m hapa_overwind lineage-candidates-batch --input /tmp/lineage-requests.json --type hapa_turn_card --type hapa_wisdom_card
python3 -m hapa_overwind content-candidates "Hapa Protocol" --type wiki_article
python3 -m hapa_overwind content-candidates "turn lineage" --type content_item
```

Second Brain deep lineage refreshes use Overwind batch retrieval for compact `hapa_turn_card` and `hapa_wisdom_card` result-candidate hints, plus Overwind content-candidate batches for source items, content chunks, Hapa result items, and wiki articles. For content candidates, Second Brain sends each turn's exact semantic terms into Overwind, asks for a wider pool, then reranks the Overwind hits by overlap with those same terms before writing lineage links. SQLite semantic tables remain the failure fallback and exact write owner. The remaining hardening task is expanding the SQLite-vs-Overwind parity and quality suite into a broad regression gate, plus operator-visible health gates.

When diagnosing a killed or interrupted run, start with Redis:

```bash
redis-cli GET overwind:job:progress:turn-result-lineage:<run_id>
redis-cli TTL overwind:job:lease:turn-result-lineage
```

Progress snapshots report the current stage (`started`, `turns_selected`, `candidate_retrieval_complete`, `turn_loop`, `wisdom_card_build_start`, `final_counts`), memory, elapsed time, DB/WAL sizes, backend mode, counts, and last completed turn id. This is the durable runtime breadcrumb for code `143`/SIGTERM cases where a scratch SQLite transaction may never promote.

## Hardening Queue

The next work items are already tracked on the Overwind, Second Brain, and Maintenance Console Kanban boards:

- Postgres write-through and backfill watermarks.
- Continuous outbox subscribers for Elasticsearch and Redis.
- Lineage retrieval parity checks proving Overwind candidate quality against the old SQLite semantic scans.
- Parity checks proving Second Brain and Overwind see the same Hapa Turns/cards/content corpora.
- Health gates for long-running refreshes so code 143 terminations become visible job statuses instead of mystery exits.
