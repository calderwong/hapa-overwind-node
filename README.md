# hapa-overwind-node

[Interface coverage and verification](docs/FEATURE_PARITY.md)

<!-- HAPA_ECOSYSTEM_CONTEXT_START -->
## Hapa ecosystem context

Unless this repository explicitly declares a narrower, evidence-backed maturity for a particular capability, treat its Hapa-facing work as **First Pass / Prototype Stage**. Interfaces and workflows may change. There is no general promise of stability, compatibility, uptime, production support, or fitness for a particular use. A label such as **Core** describes current ecosystem importance, not production readiness; a declared release, verified state, MVP, scaffold, or archive status applies only to the named surface and supporting evidence.

Use Hapa as an artist kit. Apps and nodes are work surfaces or specialized paints; Cards and Decks are reusable swatches, recipes, constraints, and remembered techniques; agents are paintbrushes that apply and combine them; Hapa protocols keep the canvas attributable, bounded, and reversible. Start from the closest existing app, Card, agent pattern, or protocol as a **jump-off point**, adapt that pre-existing wisdom to the new problem, verify the result, and preserve source ownership, custody, licenses, attribution, and lineage.

Calder welcomes **for-profit and nonprofit teams and organizations** to suggest a clearly attributed ecosystem presence, service integration, public-interest pilot, connector, Card/Deck, agent route, or future decentralized-commerce experiment. This is an open invitation to explore, not a promise of partnership, acceptance, compatibility, decentralization, funding, commerce capability, or commercial outcome. Canonical guidance: `$HAPA_FRONT_DOOR_ROOT/docs/ECOSYSTEM_STAGE_AND_PARTICIPATION.md` ([public copy](https://github.com/calderwong/hapa/blob/main/docs/ECOSYSTEM_STAGE_AND_PARTICIPATION.md)).
<!-- HAPA_ECOSYSTEM_CONTEXT_END -->

## Place in the Hapa artist kit

Overwind is the drying rack, catalog, and delivery layer for Cards after their
origin app has authored them. It lets other apps and agents build from
acknowledged history, searchable projections, hot views, and explicit
consistency metadata without taking authoring custody away from the origin.

| Question | Truthful answer |
| --- | --- |
| Best jump-off point for | Durable acknowledged Card history, fleet-wide Card reads, lineage, search/facets, subscriptions, hot attach packs, and projection repair. |
| Inputs it accepts | Authenticated, origin-identified immutable events and bounded mirrors from source-owning nodes. |
| Records it owns | The acknowledged Postgres subscriber ledger and receipts. Redis and Elasticsearch remain rebuildable serving projections. |
| What origins retain | Native authoring records, private source payloads, media custody, semantic decisions, and authority to create or revise their own entities. |
| Neighboring Hapa capabilities | Avatar Builder and other origins publish events; Second Brain supplies bounded mirrors; apps and agents consume reads/streams; Anvil remains standards/forge authority. |

**Current state:** Universal Hapa Card Plane v1 is a bounded released surface
with the evidence named below. That release does not make all Overwind
capabilities—or Hapa generally—production-ready. Generic non-Card
entity/media write-through and continuous low-latency source capture remain
pending as documented under Current limitations.

Universal Hapa Card Plane v1 was released on 2026-07-11 after the five-origin, ten-subscriber golden gate and complete 37/37 regression passed. See `docs/UNIVERSAL_HAPA_CARD_PLANE_V1_RELEASE.md`.

Local Hapa subscriber-truth, retrieval, and realtime delivery node.

Origin nodes keep authoring custody and publish durable events. Once Overwind acknowledges an event, Overwind Postgres is the subscriber read truth and supplies rebuildable serving projections for:

- Postgres durable over-layer: global IDs, entity versions, edges, media assets, outbox.
- Elasticsearch subscriber: search documents and relation-aware retrieval.
- Redis realtime layer: hot Avatar/Scene attach packs, media manifests, optional byte cache, pub/sub invalidation.
- Hapa Turns mirror: compact Second Brain threads, turns, turn cards, wisdom cards, and turn-card result links for indexed retrieval.
- Second Brain content mirror: compact content items, content chunks, and wiki articles for broad Elasticsearch candidate retrieval.
- Productivity Metrics warehouse: Postgres metric catalog/facts/definitions/freshness/export tables for the Hapa Productivity Metrics Dashboard, with Elasticsearch/Redis subscriber paths.

A live deployment needs Postgres, Redis and Elasticsearch. The JSON projection supports development and smoke checks only.

## Hapa node contract

The canonical node manifest is `hapa-node.json`. It identifies `hapa-overwind-node`, the `hapa.overwind.service.v1` service contract, the `hapa.overwind.card-subscriber-truth.v1` subscriber contract, port `8788`, launch configuration, authenticated capabilities, parity surfaces, and the canonical Overwatch board.

Operational ownership and safe editing rules are in `AGENTS.md`. The subscriber-truth boundary is ratified in `docs/UNIVERSAL_HAPA_CARD_SUBSCRIBER_TRUTH_ADR.md`.

## Start with a source check

Read the [agent guide](AGENTS.md), [portable manifest](hapa-node.json),
[parity matrix](docs/HAPA_SURFACE_PARITY.md) and
[publication boundary](docs/PUBLICATION_BOUNDARY.md). The
[Hapa front door](https://github.com/calderwong/hapa) explains how this node
fits into the wider ecosystem.

The [Turns Ledger bridge](docs/TURN_LEDGER_BRIDGE.md) accepts bounded batches
of attributed records. Its offline tests use synthetic data. The command below
does not start a service or contact another node.

```bash
python3 -m unittest discover -s tests -p 'test_turn_ledger*.py'
```

This public edition contains the operator CLI and schema for ledger records.
Workstation-specific replication, memory synchronization, local grants and
operational state remain with the owner. A checkout cannot establish which
services are running, which records are current or who may read them.

## Commands for an authorized deployment

Choose individual commands for the configured owner. Review source paths and
permissions first. Sync, import, preload and refresh commands write state.
The install script changes the login service. Neither step is required for
the source check above.

```bash
cd hapa-overwind-node
python3 -m hapa_overwind health
python3 -m hapa_overwind sync --dry-run
python3 -m hapa_overwind sync
python3 -m hapa_overwind search "Blue systems architect"
python3 -m hapa_overwind lineage-candidates "Overwind Hapa Turns" --type hapa_turn
python3 -m hapa_overwind lineage-candidates-batch --input /tmp/lineage-requests.json --type hapa_turn_card --type hapa_wisdom_card
python3 -m hapa_overwind content-candidates "Hapa Protocol" --type wiki_article
python3 -m hapa_overwind content-candidates "turn lineage" --type content_item
python3 -m hapa_overwind attach-pack avatar blue --preload
python3 -m hapa_overwind metrics-import
python3 -m hapa_overwind metrics-sync-turns
python3 -m hapa_overwind metrics-sync-sources
python3 -m hapa_overwind metrics-index-files
python3 -m hapa_overwind metrics-sync-live
python3 -m hapa_overwind metrics-sync-search
python3 -m hapa_overwind metrics-search "turns per node"
python3 -m hapa_overwind metrics-shapes --issues-only
python3 -m hapa_overwind metrics-bundle --metric-id hapa_turns --metric-id turns_per_node
python3 -m hapa_overwind metrics-cards --metric-id hapa_turns
python3 -m hapa_overwind metrics-refresh
python3 -m hapa_overwind native-sync
python3 -m hapa_overwind smoke
```

Run API server:

```bash
python3 -m hapa_overwind serve --port 8788
curl -fsS http://127.0.0.1:8788/health
curl -fsS http://127.0.0.1:8788/ready
```

Use the configured bearer token for protected endpoints. Keep it outside source control.

```bash
: "${HAPA_OVERWIND_TOKEN:?Set the token for your authorized local node}"
curl -fsS -H "Authorization: Bearer $HAPA_OVERWIND_TOKEN" http://127.0.0.1:8788/capabilities
```

The supported launcher creates or reuses a mode-`0600` token at `~/.hapa-overwind/.node_token`, binds loopback by default, and fails closed for non-health/readiness endpoints:

```bash
scripts/launch_hapa_overwind.sh --doctor
scripts/install_launch_agent.sh
python3 scripts/service_identity_smoke.py
```

## Configure sources

Use only the intended local origin stores. Inspect [settings](hapa_overwind/settings.py)
for workstation defaults and override them for your installation. In particular,
confirm the Avatar Builder store and scene paths, media directory, and Second
Brain database before scanning or syncing. Keep private locations out of commits.

- `HAPA_AVATAR_DASHBOARD_INDEX`
- `HAPA_AVATAR_BUILDER_ROOT`
- `HAPA_AVATAR_BUILDER_STORE`
- `HAPA_AVATAR_BUILDER_SCENE_STORE`
- `HAPA_AVATAR_BUILDER_MEDIA_ROOT`
- `HAPA_AVATAR_AGENT_CONTRACT`
- `HAPA_SECOND_BRAIN_DB`
- `HAPA_PRODUCTIVITY_METRICS_CSV`
- `HAPA_AI_SPEND_DB`
- `HAPA_SKILL_ROOTS`
- `HAPA_PRODUCTIVITY_METRIC_ROOT_CONFIG`
- `HAPA_OVERWIND_DATA_DIR`
- `HAPA_OVERWIND_TOKEN`
- `HAPA_OVERWIND_ALLOWED_ORIGINS`

## Reusable admin telemetry panel

Reusable frontend module:

- `admin_panel/hapa-overwind-telemetry.css`
- `admin_panel/hapa-overwind-telemetry.js`

Backend collector:

- `hapa_overwind/telemetry.py`

The panel follows the Hapa Design System / NeonBlade Operator standard and can be placed in Hapa apps by serving the CSS/JS and exposing an authenticated telemetry endpoint with schema `hapa.overwind.telemetry.v1`. The Music Viz prototype serves it at `GET /v1/admin/overwind-telemetry` and opens it through the topbar `Overwind` button.

## API endpoints

- `GET /health` public.
- `GET /capabilities` authed.
- `POST /v1/sync/run` authed; body may include `{ "dryRun": true }`.
- `GET /v1/sync/status` authed.
- `GET /v1/search?q=&types=&limit=` authed.
- `GET /v1/lineage/candidates?q=&types=&limit=` authed; Elasticsearch-backed Hapa Turn/Card/Wisdom candidate retrieval with dev JSON fallback.
- `POST /v1/lineage/candidates/batch` authed; body `{ "requests": [{ "id": "...", "q": "...", "types": ["hapa_turn_card"], "limit": 3 }] }`; uses Elasticsearch `_msearch` for deep lineage/enrichment passes with CLI fallback available through `lineage-candidates-batch`.
- `GET /v1/content/candidates?q=&types=&source_systems=&limit=` authed; Elasticsearch-backed Second Brain content item, content chunk, and wiki article candidate retrieval.
- `POST /v1/content/candidates/batch` authed; body `{ "requests": [{ "id": "...", "q": "...", "terms": ["second brain"], "types": ["wiki_article"], "limit": 3 }] }`; uses Elasticsearch `_msearch` against the mirrored Second Brain content corpus, with exact semantic-term boosts when `terms` are supplied.
- `POST /v1/cards/events` authed plus `X-Hapa-Origin-Node`; durably appends one canonical Card event and acknowledges only after Postgres commits event, projections, receipt, watermark, and outbox.
- `POST /v1/cards/events/batch` authed plus one or more comma-separated `X-Hapa-Origin-Node` values; orders each origin by sequence, commits events independently, and returns explicit per-event duplicate, gap, conflict, or quarantine outcomes.
- `GET /v1/metrics/catalog`; Postgres-backed metric catalog, definitions, units, operations, source policy, and chart metadata.
- `GET|POST /v1/metrics/query`; body/query supports `metric_ids`, `start`, `end`, `trailing_count`, `trailing_unit`, `grain`, `persona_type`, `entity_type`, `entity_id`, `segment`, `operation`, and `limit`.
- `GET|POST /v1/metrics/summary`; source-aware totals, date coverage, metric groups, and latest values.
- `GET /v1/metrics/sources`; path-redacted metric source registry plus watermarks. Private source refs require bearer auth, `X-Hapa-Private-Access: true`, and `include_private_refs=true`.
- `GET|POST /v1/metrics/freshness`; freshness, lag, completeness, and divergence status.
- `GET /v1/metrics/health`; source refresh age, errors, metric completeness, divergence, and decision-facing issue counts.
- `GET /v1/metrics/exports/dashboard-data.json`; JSON compatibility export from Postgres.
- `GET /v1/metrics/exports/consolidated_metrics.csv`; CSV compatibility export from Postgres.
- `GET /v1/metrics/live`; bounded Redis stream events with explicit Postgres canonical/fallback metadata.
- `GET /v1/metrics/search?q=turns+per+node`; Elasticsearch definition and provenance retrieval.
- `GET /v1/metrics/shapes?issues_only=true`; indexed coverage, source health, and size-gap diagnostics.
- `GET|POST /v1/metrics/bundle`; prepared definitions, rows, freshness, sources, and presentation hints for agents and Hapa apps.
- `GET /v1/metrics/cards`; durable metric definition Card registry with stable IDs, versions, provenance, and chart metadata.

Sanitized metrics GET endpoints are readable from loopback without placing the
node bearer token in browser JavaScript. POST requests, private source
references, admin/service diagnostics, and other protected APIs still require
the configured token.
- `GET /v1/entities/{id}` authed.
- `GET /v1/avatars/{id}/attach-pack` authed.
- `GET /v1/scenes/{id}/attach-pack` authed.
- `POST /v1/preload` authed.
- `GET /v1/postgres/status`, `/v1/elasticsearch/status`, `/v1/redis/status` authed.
- `GET /v1/admin/telemetry` authed; full Overwind telemetry packet for admin panels.

## Native runtime

See [native runtime](docs/NATIVE_RUNTIME.md) for the Homebrew setup with Postgres, Redis, Elasticsearch and OpenJDK 17.

Default loopback endpoints:

- Postgres: `postgresql://127.0.0.1:5432/hapa_overwind`
- Redis: `redis://127.0.0.1:6379/0`
- Elasticsearch: `http://127.0.0.1:9200`

## Current limitations

- The separate [Turns Ledger bridge](docs/TURN_LEDGER_BRIDGE.md) provides bounded operator-local semantic ingress, immutable Postgres receipts, Postgres/Elasticsearch search and Redis hot reads. All8,899records in one frozen semantic edition have verified delivery/projection readback. It is not a Card adapter or Second Brain mirror; recurring refresh, HTTP integration and full evolving-corpus coverage remain pending.
- **Verification snapshot (2026-07-18):** health, readiness, capabilities, the standalone `python3 -m hapa_overwind smoke`, and service identity are green. The live fleet regression currently reports 33/37: Avatar Builder population digests/counts have changed since the checked census; fleet origin/reconciliation replay is not idempotent while Second Brain has pending source events and Redis is empty; and three registry subscriber-truth declarations are missing. The 37/37 result cited in the release record remains the dated 2026-07-11 release evidence, not a claim that the changing fleet is drift-free today.
- The Python MVP does not require third-party packages.
- The local JSON projection is a dev fallback, not the final Postgres layer.
- Postgres/Elasticsearch/Redis status endpoints check native services live.
- After applying the Postgres schema, `python3 -m hapa_overwind native-sync` writes typed Second Brain Hapa Turns mirror tables plus content item, content chunk, and wiki article mirror tables; the Hapa Turns mirror deletes stale rows missing from the current Second Brain source set and records counts, insert/update/delete/no-op changes, duration, lag, and failed-row evidence in `hapa_second_brain_mirror_runs`. Universal Card event write-through is released; only the separate generic non-Card entity/media/outbox write-through remains pending.
- Postgres productivity metrics schema is defined in `schema/postgres.sql`: `hapa_metric_catalog`, `hapa_metric_definitions`, `hapa_metric_time_buckets`, `hapa_metric_facts`, `hapa_metric_sources`, `hapa_metric_watermarks`, `hapa_metric_freshness`, `hapa_metric_reconciliation_runs`, `hapa_metric_exports`, and `hapa_metric_outbox`. Adapter/API write-through is tracked on the Overwind board under `ow-metrics-*`.
- The current dashboard CSV compatibility source can be imported with `python3 -m hapa_overwind metrics-import`. `python3 -m hapa_overwind metrics-sync-sources` refreshes direct owners for Hapa Turns, AI spend, Second Brain registries, installed skill/capability manifests, Avatar Dashboard, productivity ratios, and the declared Postgres file index. These sources supersede their corresponding CSV facts.
- The current dashboard refresh/import bridge can be run with `python3 -m hapa_overwind metrics-refresh`; it writes scheduler telemetry under `~/.hapa-overwind/metrics-refresh-runs/`. See `docs/PRODUCTIVITY_METRICS_SCHEDULER.md`.
- `python3 -m hapa_overwind metrics-sync-live` relays undelivered Postgres metric-outbox rows to 15-minute `hapa:metrics:latest:<metric_id>` packets, the capped seven-day `hapa:metrics:stream`, and `hapa:metrics:refresh`; failures enter `hapa:metrics:deadletter`. Redis remains rebuildable and non-canonical.
- `python3 -m hapa_overwind metrics-sync-search` rebuilds the versioned `hapa_productivity_metrics_v1` and `hapa_productivity_metric_shapes_v1` indexes and stable aliases. Definitions support natural-language retrieval; shape documents expose coverage, freshness, divergence, and repo/docs, Second Brain/data, and data/media size comparisons. Elasticsearch remains rebuildable from Postgres.
- Human, agent, and app vendor contracts are documented in `docs/METRICS_VENDOR_INTERFACES.md`; apps consume prepared bundles or JSON/CSV exports rather than scraping dashboard state.
- Elasticsearch indexing is available through `python3 -m hapa_overwind native-sync` into `hapa_entities_v1`, `hapa_media_v1`, `hapa_turns_v1`, and `hapa_second_brain_content_v1`.
- Elasticsearch-backed turn candidate retrieval is available through `python3 -m hapa_overwind lineage-candidates "query" --type hapa_turn`, `python3 -m hapa_overwind lineage-candidates-batch --input <json>`, `GET /v1/lineage/candidates`, and `POST /v1/lineage/candidates/batch`.
- Elasticsearch-backed content candidate retrieval is available through `python3 -m hapa_overwind content-candidates "query" --type wiki_article`, `python3 -m hapa_overwind content-candidates-batch --input <json>`, `GET /v1/content/candidates`, and `POST /v1/content/candidates/batch`.
- Redis hot keys are available through `python3 -m hapa_overwind native-sync` for `overwind:entity:*`, `overwind:turn:*`, `overwind:turn-card:*`, `overwind:thread:*`, `overwind:wisdom-card:*`, and demo attach packs.
- Redis runtime keys are used by Second Brain lineage hardening: `overwind:job:lease:turn-result-lineage` is the single-writer lease, and `overwind:job:progress:turn-result-lineage:<run_id>` stores heavy-run progress snapshots for diagnostics and code `143` recovery.
- Avatar-agent archetypes from Second Brain are projected as `agent_archetype`, `harness`, `prompt_contract`, `schema`, and `persistence_target` entities, with Redis hot keys at `overwind:avatar-agent-archetype:{slug}` during native sync.
- Hapa Turns from Second Brain are projected as `hapa_thread`, `hapa_turn`, `hapa_turn_card`, and `hapa_wisdom_card` entities. Full raw assistant responses remain in Second Brain; Overwind stores redacted compact excerpts, summaries, labels, learning-link summaries, and provenance refs for retrieval.
- Second Brain content from `content_items`, `content_chunks`, and `wiki_articles` is mirrored as typed Postgres rows and compact Elasticsearch docs. Large text is sanitized, local filesystem paths / `file:///` URIs are redacted from public fields, and compact top semantic terms are mirrored both as searchable text and as exact `semantic_terms_exact` keyword arrays for candidate quality and parity tuning. Second Brain remains the private full-text source. `python3 -m hapa_overwind smoke` includes a `publication_boundary` leak check.
- Continuous low-latency source capture is still pending; the current Postgres metric-outbox relay runs after scheduled refreshes and can also be invoked independently.

## Related docs

- `docs/UNIVERSAL_HAPA_CARD_SUBSCRIBER_TRUTH_ADR.md`
- `docs/UNIVERSAL_HAPA_CARD_IDENTITY_ENVELOPE.md`
- `docs/UNIVERSAL_HAPA_CARD_EVENT_LINEAGE_CONTRACT.md`
- `docs/UNIVERSAL_HAPA_CARD_POSTGRES_LEDGER.md`
- `docs/UNIVERSAL_HAPA_CARD_LEDGER_INTEGRITY_AND_MIGRATION.md`
- `docs/UNIVERSAL_HAPA_CARD_INGRESS.md`
- `docs/UNIVERSAL_HAPA_CARD_OUTBOX_RELAY.md`
- `docs/UNIVERSAL_HAPA_CARD_REDIS_HOT_PLANE.md`
- `docs/UNIVERSAL_HAPA_CARD_ELASTICSEARCH_INDEX.md`
- `docs/UNIVERSAL_HAPA_CARD_ORIGIN_ADAPTER_SDK.md`
- `docs/CARD_CONVERGENCE_SLOS.md`
- `docs/CARD_CHAOS_AND_LOAD_MATRIX.md`
- `docs/CARD_BACKUP_RESTORE_DR.md`
- Dev Proto producer contract: `$HAPA_DEV_PROTO_ROOT/docs/DEV_PROTO_OVERWIND_CARD_PRODUCER.md`
- `docs/UNIVERSAL_HAPA_CARD_OUTBOX_RELAY.md`
- `docs/HAPA_SURFACE_PARITY.md`
- `docs/HAPA_CARD_FLEET_CENSUS.md`
- `schema/hapa-card-envelope.schema.json`
- `schema/hapa-card-event.schema.json`
- `hapa_overwind/card_ledger.py`
- `scripts/test_card_ledger.py`
- `hapa_overwind/legacy_card_migration.py`
- `scripts/migrate_legacy_card_aliases.py`
- `scripts/test_card_ledger_integrity.py`
- `schema/hapa-card-ingress.openapi.json`
- `scripts/test_card_ingress_api.py`
- `scripts/test_card_observability.py`
- `scripts/test_card_chaos_load.py`
- `scripts/backup_card_ledger.py`
- `scripts/test_card_disaster_recovery.py`
- `hapa_overwind/card_relay.py`
- `scripts/test_card_outbox_relay.py`
- `schema/hapa-card-alias-registry.schema.json`
- `config/hapa-card-alias-registry.json`
- `schema/hapa-card-subscriber-read-envelope.schema.json`
- `config/hapa-card-source-registry.json`
- `$HAPA_FRONT_DOOR_ROOT/docs/HAPA_OVERWIND_DATA_LAYER.md`
- `$HAPA_FRONT_DOOR_ROOT/docs/HAPA_OVERWIND_MVP_TEST_PLAN.md`
- `schema/postgres.sql`
- `docs/PUBLICATION_BOUNDARY.md`
- `docs/SECOND_BRAIN_OVERWIND_LINEAGE_ARCHITECTURE.md`
- `docs/PRODUCTIVITY_METRICS_WAREHOUSE.md`
- `docs/PRODUCTIVITY_METRICS_SOURCE_ADAPTERS.md`
- `docs/PRODUCTIVITY_METRICS_SCHEDULER.md`

## Publication and license boundary

The Hapa Overwind service, contracts, and integration layer are attributed to
Hapa.ai / Calder Wong unless a file says otherwise. Postgres, Redis,
Elasticsearch, and other dependencies remain independent upstream projects
under their own licenses. Public visibility does not promise hosted
infrastructure, operational support, or permission to republish source-node data.

[AGPL-3.0-or-later](LICENSE) with [additional terms](LICENSE-ADDITIONS.md): free to use, change and sell. Whoever passes on a changed version, or lets others use one over a network, gives them its source, and the line “Built on Hapa Overwind, from Hapa” stays. Who made it, what is in it from others and what is not given: [NOTICE.md](NOTICE.md). Why this license: [Licenses and credit](https://github.com/calderwong/hapa/blob/main/docs/LICENSING.md).
