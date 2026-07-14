# Hapa Card Fleet Source and Subscriber Census

- **Contract:** `hapa.overwind.card-fleet-census.v1`
- **Status:** Verified pre-cutover observation; retained as migration evidence
- **Owner:** `hapa-overwind-node`
- **Machine-readable registry:** `config/hapa-card-source-registry.json`
- **Reproducible collector:** `scripts/census_hapa_card_fleet.py`
- **Governing boundary:** `docs/UNIVERSAL_HAPA_CARD_SUBSCRIBER_TRUTH_ADR.md`
- **Board task:** `ow-card-001-card-source-census`

## Purpose

> Release note (2026-07-11): Universal Hapa Card Plane v1 is now released. The populations, gaps, and "current" language below describe the census observation that drove the cutover; they are not the present serving contract. Current truth is defined by `docs/UNIVERSAL_HAPA_CARD_PLANE_V1_RELEASE.md`, with Overwind Postgres as acknowledged subscriber truth, Redis as hot serving/streams, and Elasticsearch as search/sort/facets.

This census prevents unlike Hapa Card populations from being silently combined and prevents an export, cache, projection, or local fallback from being reported as fleet replication. It records source ownership, writers, readers, schemas, identity fields, mutation/history behavior, current Overwind transport, subscriber state, risks, and the adapter task responsible for migration.

Run the collector without modifying any source store:

```bash
cd /Users/calderwong/Desktop/hapa-overwind-node
python3 scripts/census_hapa_card_fleet.py
```

The checked registry is a timestamped observation. A changed source digest is a drift signal that requires a reviewed census replacement; it is not automatically data loss.

## Verified populations

| Population | Owner/store | Records | Stable SHA-256 | Current Overwind posture |
|---|---|---:|---|---|
| Canonical Avatar Cards | Avatar Builder `avatar-store.json` | 74 | `7e57391f0742077293610400e6481b99de6f858ad04f857ab8b8e1de706d60d7` | Avatar asset projection only; no canonical Card ingress/ack |
| Dev Proto Hell Week parent Cards | Dev Proto Hypercore + SQLite projection | 1,909 | `b0b1b090121df3460797d2f4071c53e25f1f753dbb4b930de55d70e1a822a842` | Health probe/local fallback; no automatic fleet fan-out |
| Wiki-backed Dev Proto Card catalog | Worldbuilding Wiki Markdown | 1,947 | `48b3d4a04e7949b1d3bdf1297ab0b7e977968f4697c102fa41ac72f28f745108` | No general Card adapter |
| Avatar Builder item Cards | Avatar Builder `item-manager-store.json` | 1,438 | `67cbeaa7a572ad88c4165d3465134c376cc26b09339ca8af4176f1d1a7ac732b` | Embedded local bootstrap only |
| `.hapaCatalog` generated commerce products | Deterministic Catalog artifact | 2,021 | `b3d7a345af39f9c29f0c2f563313d96bf81e602cae2eeaec2fbb2da73492d0ac` | Isolated pilot/export receipts; not normal replication |
| `.hapaCatalog` live product rows | Catalog SQLite | 2,039 | Registry observation | No normal Overwind read/write path |
| `.hapaCatalog` governance Cards | Catalog SQLite `hapa_cards` | 11 | `8f96731f24243259d2e357864f8c57591837c38e8e1a27ae9619814fda3945aa` | Not replicated |
| Second Brain turn Cards | Second Brain SQLite | 7,268 | Registry observation | Specialized typed Overwind mirror, not universal Card contract |
| Second Brain wisdom Cards | Second Brain SQLite | 160 | Registry observation | Specialized typed Overwind mirror, not universal Card contract |
| Anvil Cards | Anvil SQLite | 10 | Registry observation | No Overwind adapter |
| Lore Markdown records | Lore Node Markdown archive | 25 | Registry observation | No canonical Card adapter; not all lore is a Card |
| Lance datasets | Lance generated datasets | 7 datasets | Registry observation | Projection-only; no Overwind cursor/adapter |

Full paths, digests, schema versions, identity fields, owners, readers, mutation behavior, risk details, and adapter assignments are in the machine-readable registry.

## Reconciliation equations

Two confusing headline counts now have explicit proofs:

### Legacy Avatar shell count

```text
74 canonical Avatar Cards
+ 1,909 read-only Dev Proto Hell Week projections
= 1,983 legacy merged shell count
```

The `1,983` shell number is not a canonical Avatar Card count. The populations must remain separately filterable and attributable.

### Generated Catalog product count

```text
1,947 Wiki-backed Dev Proto Cards
+ 74 canonical Avatar Cards
= 2,021 generated Catalog products
```

The deterministic generated artifact matches this equation. The live Catalog database currently contains 2,039 product rows, 18 more than the generated source snapshot. That difference is preserved as migration/reconciliation evidence rather than normalized away.

## Current Overwind coverage

The current Overwind JSON projection reports:

- 5 sources;
- 66,942 entities;
- 76,409 edges;
- 47,674 media records;
- a capped 10,000-event JSON outbox.

The generic Postgres over-layer was still empty at observation time:

- `hapa_sources=0`;
- `hapa_entities=0`;
- `hapa_entity_versions=0`;
- `hapa_edges=0`;
- `hapa_media_assets=0`;
- `hapa_outbox=0`.

Postgres does contain the specialized Second Brain mirror: 7,268 turn Cards and 160 wisdom Cards. This is valid specialized coverage, but it is not evidence that the other Card populations have reached the universal ledger.

## Compatibility and migration matrix

| Node/population | Identity posture | History/mutation posture | Normal transport today | Required adapter/cutover |
|---|---|---|---|---|
| Dev Proto + Atlas | `cardId`, core name, run IDs, master aliases; heterogeneous | Hypercore append source plus mutable SQLite/Atlas projections; overlay replay defect | Explicit/local P2P and SQLite fallback | `ow-card-008`, `ow-card-009`, `ow-card-027` |
| Lance | Dataset-specific, schema-free | Append/overwrite/delete dataset; no universal Card event stream | Manual API/CLI ingest | `ow-card-010`, `ow-card-030` |
| Avatar Builder canonical/item Cards | Local `id`; two distinct schemas | Whole JSON rewrites, backups/audit runs, legacy truncation risk | Local shell/bootstrap and direct readers | `ow-card-011`, `ow-card-012`, `ow-card-028` |
| `.hapaCatalog` products/governance Cards | Qualified product IDs and local Card IDs | Snapshot replacement/in-place upsert; partial audit only | Local generator/import; isolated Overwind pilot | `ow-card-013`, `ow-card-029` |
| Anvil | Normalizes `id`/`cardId`/`card_id` | Mutable POST/PUT/DELETE plus forge artifacts | Local SQLite/API | `ow-card-014`, `ow-card-030` |
| Lore/Wiki | Frontmatter/path IDs | Markdown edit/delete; SQLite is rebuildable | Filesystem and local APIs | `ow-card-014`, `ow-card-030` |
| Second Brain | Turn/wisdom Card IDs | Private source plus row-replacing typed mirror | Specialized Postgres/ES/Redis mirror | `ow-card-014`, `ow-card-030` |
| General agents/registries | Producer-specific | No shared conformance profile | Direct files/tools/registries | `ow-card-007`, `ow-card-014`, `ow-card-030` |

## Collision, destructive-history, and unsupported-path register

- Same-looking local IDs from different origins are not globally collision-safe.
- Dev Proto/Atlas contains timestamp/random IDs, promoted deterministic IDs, and Atlas-local hashes.
- Dev Proto live overlay projection and clean replay can diverge.
- Avatar Builder uses large whole-store JSON rewrites and a legacy path can truncate history.
- `.hapaCatalog` generated products and live product rows already differ by 18 records.
- Catalog import rebuilds and governance upserts do not provide immutable product/Card revision streams.
- Anvil exposes destructive Card DELETE semantics.
- Lance permits destructive dataset overwrite/delete and has no Card cursor or lineage bridge.
- Second Brain's typed mirror updates/deletes rows and must remain labeled a rebuildable projection.
- No general producer currently has a universal event ID, origin sequence, causation/correlation IDs, previous digest, durable Overwind acknowledgement, and per-subscriber cursor together.

These findings are migration inputs. They must not be repaired by silent deduplication, last-write-wins, count normalization, or source-row deletion.
