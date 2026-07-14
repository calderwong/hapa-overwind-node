# ADR: Universal Hapa Card Subscriber Truth

- **Decision ID:** `hapa.overwind.card-subscriber-truth.v1`
- **Status:** Accepted and released as Universal Hapa Card Plane v1 on 2026-07-11
- **Date:** 2026-07-10
- **Owners:** Overwatch (contract), Blue (data truth), Red (runtime), Green (subscriber experience)
- **Board:** `hapa-app-hapa-overwind-node`
- **Release gate:** `ow-card-036-four-promise-release-gate`

## Historical problem statement (resolved by this decision and release)

Hapa Cards are created by independent nodes, applications, agents, registries, and local-first stores. Those origins must retain authorship and remain able to work offline. Subscribers nevertheless need one efficient, inspectable place to read the acknowledged fleet state without guessing which local database, JSON export, cache, or stale shell is current.

Before this decision, the Overwind architecture correctly said that app-local stores remained canonical per app and that Elasticsearch and Redis were rebuildable, but it did not define the acknowledgement boundary after which Overwind is authoritative for subscribers. The released contract below resolves that gap.

## Decision

### The four promises

The Universal Hapa Card Plane advertised these promises only after the golden release gate passed on 2026-07-11:

1. Every Card and supported Card event replicates to every declared subscriber regardless of originating node, agent, or system.
2. Card revisions, comments, relationship changes, tombstones, restorations, conflicts, and causal lineage are append-only, attributable, and replayable.
3. After durable acknowledgement, Overwind is the subscriber-facing source of truth and serves that truth efficiently with explicit freshness and consistency metadata.
4. Overwind provides supported Search, Sort, Filter, Facet, Append, Comment, History, As-Of, Parent, Child, Ancestry, Descendency, Lineage, Subscription, and Sync/Repair operations with API/client parity.

### Authority boundary

Authority is split by responsibility rather than collapsed into one database:

| Responsibility | Authority |
|---|---|
| Authoring intent and unacknowledged local work | Origin node and its transactional outbox |
| Acknowledged immutable events, aliases, receipts, conflicts, and durable cursors | Overwind Postgres Card ledger |
| Current subscriber-visible Card head, comments, and relationships | Postgres projection rebuilt from the ledger |
| Full-text search, ranking, filters, facets, and stable search sorts | Elasticsearch projection, bounded by its reported watermark |
| Hot Card reads, common sorted indexes, relationship adjacency, cache invalidation, and low-latency delivery | Redis projection and Streams, bounded by their reported watermark |
| Private source payload not approved for replication | Origin-private store; Overwind receives only the allowed envelope/projection |

An origin may call an event replicated only after Overwind commits the immutable event, receipt, Card head, and transactional outbox state and returns a durable acknowledgement. Before acknowledgement, the origin outbox owns retry responsibility. After acknowledgement, subscribers use Overwind as their read truth for that acknowledged revision.

Redis and Elasticsearch may accelerate a response only when their watermark satisfies the request's consistency policy. They never become the sole store of acknowledged history, origin receipts, or subscriber checkpoints.

### Durable acknowledgement

A successful acknowledgement contains at minimum:

- canonical Card ID;
- immutable event ID;
- origin node and origin sequence/cursor;
- committed Card revision;
- Overwind ledger sequence/watermark;
- content digest;
- acknowledgement time;
- consistency state.

Duplicate delivery with the same origin identity, idempotency key, and digest returns the original acknowledgement. Reuse of an idempotency key with different content is a conflict. Acknowledgement is never inferred from an export file, queued status, Redis write, Elasticsearch document, or HTTP request acceptance before commit.

## Read contract

Every Card read, list, search, history, comment, and lineage response must include a `consistency` object with:

- `as_of`: the latest ledger event represented by the response;
- `origin_watermark`: the origin node and highest contiguous acknowledged origin sequence represented;
- `projection_watermark`: the Overwind ledger sequence and projection time represented;
- `state`: one of `consistent`, `catching_up`, `degraded`, `offline_stale`, `conflict`, or `quarantined`;
- `authoritative_backend`: normally `postgres` after acknowledgement;
- `served_by`: the backend that produced the response (`postgres`, `redis`, `elasticsearch`, or explicit `local_snapshot`);
- `fallback`: whether fallback was used, why, its maximum allowed age, and the last acknowledged ledger sequence it contains.

The machine-readable schema is `schema/hapa-card-subscriber-read-envelope.schema.json`. Consistent and explicitly stale examples live under `schema/examples/`.

Silent fallback is forbidden. A client that cannot satisfy the requested consistency policy must return an explicit degraded/error response or a visibly labeled stale response when the caller permits stale reads.

## Consistency states

| State | Meaning | Permitted serving behavior |
|---|---|---|
| `consistent` | Response contains the requested or latest known committed ledger watermark. | Postgres, or Redis/Elasticsearch whose watermark is sufficient. |
| `catching_up` | Overwind is healthy but the selected projection or subscriber is behind. | Return the represented watermark and lag; use Postgres if the request requires current state. |
| `degraded` | An accelerator or non-authoritative dependency is unavailable. | Serve from Postgres when possible and name the unavailable dependency. |
| `offline_stale` | Overwind cannot be reached and the caller explicitly allowed a local snapshot. | Label age, last ledger watermark, source, and bounded expiry. Never accept subscriber-originating writes as acknowledged truth. |
| `conflict` | Concurrent or invalid revision ancestry prevents one unambiguous current head. | Return conflict IDs/heads and require a merge, supersession, or quarantine event. |
| `quarantined` | Validation, identity, privacy, or digest failure prevents publication. | Do not expose as normal current truth; make operator evidence available to authorized repair surfaces. |

## Conflict and ordering rules

1. Each origin emits a monotonically increasing sequence within its declared stream and a globally unique event ID.
2. Each revision names the expected prior Card revision and previous-event digest.
3. Exact retries are idempotent. Gaps remain pending and trigger missing-range repair; they are not silently renumbered.
4. A stale expected revision creates an explicit conflict/fork. Last-write-wins is not a valid universal Card policy.
5. Conflict resolution appends a merge, supersession, or quarantine event that references every affected event. It never rewrites prior events.
6. Cross-origin alias collisions remain distinct until an attributable alias/merge decision is appended.

## Tombstones, redaction, and history

- Deletion is represented by a tombstone event. Restoration is a later restore event.
- Current projections and search/cache keys hide tombstoned Cards according to request policy, but authorized history remains replayable.
- Comment edits, relationship removals, moderation, and redaction append supersession events.
- A privacy redaction may replace replicated sensitive fields with a redaction marker while preserving event identity, actor, reason, digest evidence appropriate to the privacy boundary, and audit chronology.
- Redis and Elasticsearch must remove or invalidate the live representation after consuming the committed tombstone/redaction event.

## Degraded-mode policy

| Failure | Required behavior |
|---|---|
| Redis unavailable or evicted | Read from Postgres; rebuild hot state and resume delivery from the durable Postgres cursor. |
| Elasticsearch unavailable or behind | Exact Card/history/lineage reads continue from Postgres; search returns explicit degraded status or an approved Postgres fallback with bounded capability. |
| Postgres unavailable | No new durable acknowledgement. Read-only local snapshots are allowed only when the caller permits stale reads and the response is `offline_stale`. |
| Origin offline after acknowledged writes | Subscribers continue from Overwind; origin resumes from its last durable acknowledgement. |
| Origin offline with unacknowledged writes | Those writes remain origin-local and are not represented as fleet truth until acknowledged. |
| Subscriber falls behind | Subscriber resumes from its durable cursor or requests a new snapshot plus delta; missing ranges fail convergence health. |
| Digest, identity, schema, or privacy validation failure | Quarantine the event, preserve evidence, and continue independent origin streams. |

## Initial SLO, RPO, and RTO targets

These are implementation targets and must be measured by `ow-card-032-card-slo-drift-observability`:

- **Acknowledged-event RPO:** zero. A returned durable acknowledgement must survive Redis/Elasticsearch loss and normal process restart.
- **Unacknowledged-event RPO:** bounded by the origin transactional outbox; an origin must not discard an event before acknowledgement.
- **Online replication SLO:** 99% of committed local-network events visible to normal subscribers within 30 seconds; p95 target 5 seconds.
- **Postgres service RTO:** 15 minutes for the local deployment after a recoverable service failure.
- **Redis hot-plane RTO:** 15 minutes from the Postgres ledger/outbox without history loss.
- **Elasticsearch Card-index RTO:** 60 minutes from the Postgres ledger/outbox for the target corpus.
- **Zero-state subscriber convergence RTO:** 60 minutes for the target corpus, with progress and watermarks visible throughout.

No release claim may use these numbers until chaos, performance, backup, and restore evidence demonstrates them.

## Staged cutover

1. **Contract:** approve canonical identity, event, acknowledgement, read-envelope, conflict, and privacy contracts.
2. **Dual publish:** origins write their normal store and transactional outbox; Overwind ingests and acknowledges without changing subscriber reads.
3. **Backfill and reconcile:** create attributable genesis/revision/tombstone events and reconcile counts and stable digests.
4. **Shadow read:** subscribers compare local results with Overwind results and publish drift, latency, and coverage evidence.
5. **Subscriber-truth cutover:** normal subscriber reads use Overwind; explicit bounded local fallback remains reversible.
6. **Projection cleanup:** retire stale shells, duplicate history feeds, fake/export-only receipts, and unregistered routes only after parity proof.
7. **Promise release:** pass chaos, recovery, security, documentation, and the multi-origin golden release gate.

## Supersession and clarification map

This ADR does not rewrite older documents. It clarifies or will supersede these statements only after the relevant cutover evidence exists:

| Existing statement/surface | Treatment |
|---|---|
| `hapa-overwind-node/AGENTS.md`: app-local stores are canonical per app | Retain for authoring custody; add this ADR as the subscriber-truth clarification. |
| `hapa-overwind-node/README.md`: local writers/source truth and rebuildable projections | Retain; subscriber authority begins only at durable acknowledgement. |
| `/Users/calderwong/Desktop/hapa/docs/HAPA_OVERWIND_DATA_LAYER.md` | Update during `ow-card-035` to distinguish origin truth, acknowledged ledger truth, and rebuildable accelerators. |
| Overwind Kanban config source-truth hierarchy | Append a protocol clarification now; change config wording only after the ADR review gate. |
| Dev Proto/Atlas Overwind-optional and local-search fallback docs | Superseded by accepted `ow-card-027`; retained only as labeled historical rationale. Current docs require Overwind normal reads and bounded `local-stale` fallback. |
| Avatar Builder local Overwind bootstrap and duplicated subscriber histories | Retire after `ow-card-028` dual-read and convergence evidence. |
| `.hapaCatalog` export/pilot receipts | Do not call replicated; supersede after durable adapter acknowledgement and `ow-card-029` cutover evidence. |
| Second Brain typed mirror architecture | Retain as a specialized rebuildable projection; integrate it as an origin adapter rather than treating row replacement as universal history. |
| Existing Redis/Elasticsearch “done” board cards | Preserve their MVP history; Card-plane hardening successors must prove outbox-fed parity, invalidation, replay, and watermarks. |

## Consequences

- Origin applications remain independently writable and offline-capable, but must add a transactional outbox to participate in the replication promise.
- Overwind must implement an immutable Postgres Card ledger before it can issue authoritative subscriber acknowledgements.
- All subscriber responses become more honest: they expose freshness, watermarks, backend, and degraded behavior.
- Redis can be used aggressively for speed without risking lineage loss because Postgres owns the replay boundary.
- Elasticsearch search quality can evolve independently while its index remains reconstructable and watermark-bounded.
- Existing local fallbacks remain usable during migration but can no longer be silent or labeled as acknowledged Overwind truth.

## Non-goals

- Overwind does not become the exclusive authoring UI or replace origin-specific private stores.
- Redis does not become the durable Card database.
- Elasticsearch does not decide canonical revision order or conflicts.
- This ADR does not declare the four promises complete; it defines the contract the implementation and release gate must prove.
