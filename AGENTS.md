# AGENTS.md

<!-- HAPA_ECOSYSTEM_AGENT_CONTEXT_START -->
## Ecosystem stage and claim discipline

- Treat this repository's Hapa-facing work as **First Pass / Prototype Stage** unless the owning docs explicitly declare a narrower, evidence-backed maturity for the capability in scope. Never imply a general stability, compatibility, availability, support, or production-readiness guarantee.
- `Core` means important to current ecosystem operation, not production-ready. Preserve explicit local states such as released, verified, MVP, scaffold, deprecated, or archive/reference, and keep each claim bounded to its evidence.
- Use Hapa as an artist kit: apps/nodes are work surfaces or specialized paints, Cards/Decks are reusable swatches and recipes, agents are paintbrushes, and protocols keep the canvas attributable and reversible. Begin from the nearest existing app, Card, agent pattern, or protocol as a jump-off point; inspect it, adapt it, verify it, and write useful evidence back.
- Preserve origin ownership, custody, authority, privacy, licenses, upstream attribution, and lineage. Hapa presence or integration never transfers upstream ownership.
- The open invite to for-profit and nonprofit teams is exploratory. Do not imply partnership, endorsement, acceptance, compatibility, decentralization, funding, nonprofit status, commerce capability, or commercial terms without separate evidence and explicit human approval.
- Canonical guidance: `$HAPA_FRONT_DOOR_ROOT/docs/ECOSYSTEM_STAGE_AND_PARTICIPATION.md` ([public copy](https://github.com/calderwong/hapa/blob/main/docs/ECOSYSTEM_STAGE_AND_PARTICIPATION.md)).
<!-- HAPA_ECOSYSTEM_AGENT_CONTEXT_END -->

## Capability orientation for agents

- **Paint/shared substrate:** acknowledged Card history, indexed retrieval, hot
  views, subscriptions, and explicit consistency/repair evidence.
- **Jump-off rule:** read acknowledged state from Postgres-backed contracts and
  treat Redis/Elasticsearch as rebuildable projections. Preserve origin IDs,
  sequences, receipts, and custody in every adapter.
- **Current claim:** Universal Hapa Card Plane v1 is released only for the
  bounded surfaces and evidence named in the release record. Generic non-Card
  write-through and continuous capture remain pending; the wider ecosystem is
  still prototype-stage.
- **Ownership:** origin apps retain authoring/private data. Overwind owns the
  acknowledged subscriber ledger, not semantic authorship, canon, source
  media, or permission to revise an origin record.
- **Failure language:** local, queued, projected, acknowledged, stale, and
  unavailable are distinct states. Never promote a successful fallback or
  cache read into durable acknowledgement.

## Repo role

`hapa-overwind-node` is Hapa's released Universal Hapa Card Plane v1 subscriber-truth and serving node. Origin apps retain authoring custody and publish durable events; after Overwind acknowledges an event, Postgres is the subscriber read truth. Elasticsearch and Redis provide rebuildable search, hot-read, adjacency, invalidation, and delivery projections.

## Source of truth

- App-local SQLite/JSON/manifests/media paths remain authoritative for origin-owned authoring state until an event is durably acknowledged.
- Acknowledged fleet state and durable subscriber history belong in Postgres under `schema/postgres.sql`.
- This repo's stdlib JSON projection is a dev/smoke fallback, not canon.
- Elasticsearch and Redis are rebuildable subscribers/caches, never durable lineage truth.
- Architecture docs live in `$HAPA_FRONT_DOOR_ROOT/docs/HAPA_OVERWIND_DATA_LAYER.md` and `docs/`.

## Node identity and ownership

- Canonical manifest: `hapa-node.json`.
- Node ID and type: `hapa-overwind-node`.
- Service contract: `hapa.overwind.service.v1`.
- Subscriber-truth contract: `hapa.overwind.card-subscriber-truth.v1`.
- Board: `hapa-app-hapa-overwind-node`.
- Default endpoint: `http://127.0.0.1:8788`; non-health APIs require the node bearer token.

## Safe edit boundaries

- Do not write into Avatar Dashboard, Avatar Builder, Music Viz, Song Registry, or source app data directories.
- Do not commit `.node_token`, `.env`, DB/data/cache dirs, Redis dumps, Elasticsearch data, Postgres volumes, generated media, or logs.
- Keep services loopback-bound by default.
- Use bearer auth for non-health API endpoints.
- Keep CLI/API JSON stable enough for Hapa smoke reports.

## Verification

Use the [ledger guide](docs/TURN_LEDGER_BRIDGE.md) for offline tests.
The following commands are for an authorized deployment. Review source and
destination settings before live tests, sync, preload or service installation.
Keep the operator ledger private, including test reports from actual data.

```bash
python3 -m hapa_overwind health
python3 -m hapa_overwind readiness
python3 -m hapa_overwind capabilities
python3 -m hapa_overwind sync --dry-run
python3 -m hapa_overwind sync
python3 -m hapa_overwind search "Blue systems architect"
python3 -m hapa_overwind attach-pack avatar blue --preload
python3 -m hapa_overwind smoke
python3 tests/run_smoke.py
python3 scripts/service_identity_smoke.py
```

Install or refresh the login service with `scripts/install_launch_agent.sh`. Diagnose launch configuration without starting a second listener with `scripts/launch_hapa_overwind.sh --doctor`.

## Current MVP posture

The native deployment uses Postgres, Redis and Elasticsearch. Verify the actual installation separately. The Universal Card ledger, fleet adapters, cutovers, security, SLOs, disaster recovery, documentation parity, and golden gate are complete. The local JSON projection under `~/.hapa-overwind/projection.json` is development/smoke compatibility state and must never be treated as released Card truth.

The 37/37 regression in the release record is dated release evidence. On
2026-07-18 the standalone smoke and service identity checks were green, while
the live fleet suite reported 33/37 because Card populations and registry
contracts had drifted, Second Brain had pending source events, and Redis did
not match the Postgres head set. Report and reconcile current fleet drift; do
not silently restate the historical golden result as current runtime health.


## New Application Build Gate

Whenever an agent picks up, resumes, or receives a handoff for a new application build task, it MUST complete this gate before implementation:

1. Re-read `$HAPA_FRONT_DOOR_ROOT/docs/HAPA_PROTOCOL_STANDARDS.md` on every pickup, resume, or handoff; a prior task review does not carry forward.
2. Confirm the intended app root and repository boundary. Every new standalone app MUST be initialized as its own Git repository before implementation files are created. If the app intentionally belongs in a monorepo, verify that the app path is tracked by that repository before implementation; do not create an accidental nested repository.
3. Inspect `git status --short --branch`, then establish or update the app README and `AGENTS.md` so Hapa standards remain visible inside the repository.
4. Record the standards review and verified repository root in the task, handoff, session note, or append-only board evidence.


## Completion Commit Protocol

- Finish every implementation pass with the relevant verification gates.
- Review the diff and keep credentials, runtime state, generated build output, and unrelated operator data out of Git.
- Commit completed work before handoff unless the user explicitly asks for an uncommitted draft.
- Use the repository's configured identity; never change global Git identity as part of a task.

## Code and documentation always sync — 2026-12-25

Push what you commit, at once. Code and documentation always sync to this repository's home on GitHub, public or private, and nobody asks Calder about it. Data that a running copy made follows `.hapa/sync.json`; without a rule it stays. Keys never go. Never force. The rule: [Code, documentation and data](https://github.com/calderwong/hapa/blob/main/docs/CODE_DOCS_AND_DATA.md).
