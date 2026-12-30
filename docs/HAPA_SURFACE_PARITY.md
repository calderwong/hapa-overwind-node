# Hapa Overwind Surface Parity

This audit records the released Universal Hapa Card Plane v1. The four Card promises were promoted only after the golden gate and complete regression passed on 2026-07-11.

## Operator ledger

[Turns Ledger](TURN_LEDGER_BRIDGE.md) has a separate interface and independent
release status. The CLI supports validation, ingestion, replay, search and
projection. There is no corresponding HTTP, browser or agent endpoint in this
edition. The following Card release covers different operations.

## Current service surfaces

| Surface | Current status | Evidence and boundary |
| --- | --- | --- |
| Service identity | Complete | `hapa-node.json`, `GET /health`, `GET /ready`, launchd service `ai.hapa.overwind` |
| Operator web UI | Complete through Card convergence assurance | Loopback dashboard at `/` includes Card search/operations and the authenticated Card convergence SLO panel. |
| API | Complete for Universal Hapa Card Plane v1 | Read, search, sort, facet, append, lifecycle, comment, history, lineage, subscription, repair, and observability routes are released. |
| CLI | Complete for Universal Hapa Card Plane v1 | CLI, SDK, UI, and agent/MCP surfaces share the released operation contract. |
| Desktop integration | Complete as a managed service | Hapa front door monitors `hapa-overwind-node`; launchd owns startup and restart. A separate Electron shell is not required for this data service. |
| Durable and serving data | Released | The immutable Postgres Card ledger, Redis hot/stream plane, and Elasticsearch Card index are rebuildable and covered by integrity, chaos, load, disaster-recovery, and golden evidence. |
| Tests | Complete for implemented surfaces | `python3 tests/run_smoke.py` plus `scripts/service_identity_smoke.py` |
| Registry and board | Complete | `~/.hapa_node_registry.json`, `hapa-node.json`, and board `hapa-app-hapa-overwind-node` |
| Browser authentication | Complete | Health/readiness are public loopback probes; protected APIs require bearer auth. Sanitized metrics GETs are the documented narrow exception. |

## Universal Card Plane completion record

Every board card listed below is implemented, verified, accepted, and Done. The identifiers remain as traceable completion evidence rather than open gaps.

| Surface | Owning board cards / completion evidence |
| --- | --- |
| Immutable Card events, conflict rules, and lineage contract | `ow-card-003` |
| Durable Postgres Card ledger, projections, aliases, and integrity | `ow-card-004`, `ow-card-005` |
| Ingress acknowledgement and idempotency | `ow-card-006` |
| Origin adapter SDK and conformance harness | `ow-card-007` |
| Fleet producer adapters | `ow-card-008` through `ow-card-014` |
| Fleet backfill and reconciliation | `ow-card-015` |
| Transactional delivery relay | `ow-card-017` |
| Redis Card hot plane and Streams | `ow-card-018` |
| Elasticsearch Card index | `ow-card-019` |
| Snapshot and delta subscriptions | `ow-card-020` |
| Read, search, sort, facet, append, history, comment, parent-child, lineage, and repair APIs | `ow-card-021` through `ow-card-025` |
| UI, CLI, SDK, and agent/MCP parity | `ow-card-026` |
| Subscriber cutovers | `ow-card-027` through `ow-card-030` |
| Auth, privacy, and observability | Implemented and accepted by `ow-card-031` and `ow-card-032` |
| Chaos/load convergence | Implemented and accepted by `ow-card-033` |
| Disaster recovery | Implemented and accepted by `ow-card-034` |
| Wiki, Second Brain, registry, flow, and skill parity | Implemented and verified by `ow-card-035`; see `CARD_DOCS_REGISTRY_FLOW_PARITY.md` |
| Four-promise advertisement | Released after `ow-card-036` passed; see `UNIVERSAL_HAPA_CARD_PLANE_V1_RELEASE.md` |

Canonical gate anchors used by the verifier are:

- `ow-card-003-event-lineage-conflict-contract`
- `ow-card-004-postgres-immutable-ledger`
- `ow-card-006-ingress-ack-idempotency-api`
- `ow-card-007-origin-outbox-adapter-sdk`
- `ow-card-013-hapacatalog-append-only-adapter`
- `ow-card-018-redis-card-hot-stream-plane`
- `ow-card-019-elasticsearch-card-index`
- `ow-card-021-read-search-sort-facets-api`
- `ow-card-023-comments-history-asof-api`
- `ow-card-024-parent-child-lineage-api`
- `ow-card-026-cli-ui-sdk-mcp-parity`
- `ow-card-035-docs-registry-flow-parity`
- `ow-card-036-four-promise-release-gate`

## Applicability decisions

- Overwind is a loopback data/service node, so launchd plus the Hapa front door is its desktop surface. A second standalone desktop shell would duplicate service ownership and is not required.
- A browser must not receive the node bearer token. Browser-safe reads require an explicitly sanitized endpoint or a trusted local bridge.
- Redis and Elasticsearch are serving projections, not durable lineage truth. Their availability does not satisfy the Postgres ledger gates.
- API/CLI/dashboard/SDK/agent parity flags now apply to Universal Hapa Card Plane v1; `universal_card_plane.status` is `released` with golden evidence.
