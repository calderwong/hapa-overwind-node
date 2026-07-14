# Universal Hapa Card Plane v1 Release

**Released:** 2026-07-11
**Gate:** `ow-card-036-four-promise-release-gate`
**Decision:** accepted under Calder's standing delegated signoff
**Serving node:** `hapa-overwind-node` at `127.0.0.1:8788`

The Universal Hapa Card Plane v1 is released with all four promises verified:

1. Cards and immutable events replicate to every declared subscriber regardless of whether they originate in Dev Proto/Atlas, Avatar Builder, `.hapaCatalog`, Lance, or an agent/registry surface.
2. Revisions, comments, actors, relationships, tombstones/restores, causal links, digests, and lineage remain append-only, attributable, reconstructable, and recoverable.
3. Overwind Postgres is the subscriber source of truth. Redis serves rebuildable hot heads, watermarks, invalidation, and ordered streams; Elasticsearch serves rebuildable fixed-watermark search, stable sort, facets, and candidates.
4. Overwind serves read, search, sort, facets, append, revise, tombstone, restore, temporal comments, history/as-of, parent-child/relationship lineage, subscriptions, reconciliation, repair, and observability through matching API, CLI, SDK, dashboard, and agent/MCP surfaces.

## Golden scorecard

- Five origins, five golden Cards, 22 attributed immutable events.
- Ten declared subscribers, each at cursor 22, zero lag, and convergence digest `sha256:e8ed515a6d73f67573aedb8df070859dfd7be2a69e2147582301c415b8eb86fd`.
- Every origin revised, commented, and related its Card.
- `.hapaCatalog` Card history retained six events across create, revise, comment, relationship, tombstone, and restore; the tombstoned as-of view remained reconstructable after restore.
- Redis and Elasticsearch were destroyed and rebuilt from the isolated Postgres ledger with five correct heads/documents and no stale Redis keys.
- Elasticsearch returned five stable sorted results with non-overlapping cursor pages.
- Complete repository regression: 37/37 checks passed, including auth/privacy, SLO/drift, 100k multi-origin chaos/load, backup/empty restore, documentation parity, and the golden gate.

## Evidence

- Golden executable: `scripts/test_card_golden_release.py`
- Permanent suite: `tests/run_smoke.py`
- Documentation parity: `scripts/test_card_docs_registry_parity.py`
- Machine scorecard: `/Users/calderwong/Documents/Codex/2026-07-10/ple/outputs/ow-card-036-four-promise-release-evidence.json`

Origin nodes still own native authoring records and business rules. Release does not grant implicit write authority to a subscriber, cache, Wiki, visual placement, or agent. Offline state remains bounded `local-stale` and must never be presented as acknowledged truth.
