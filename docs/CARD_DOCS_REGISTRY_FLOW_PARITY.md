# Card Documentation, Registry, and Flow Parity

Verified 2026-07-11 for `ow-card-035-docs-registry-flow-parity`.

## Canonical contract

Origin nodes retain native authoring custody. Overwind Postgres at port `8788` owns acknowledged append-only Card subscriber truth. Redis owns rebuildable hot heads, status, watermarks, invalidation, and ordered streams. Elasticsearch owns rebuildable fixed-watermark search, stable sort, facets, and candidates. Offline node projections are bounded `local-stale` and never acknowledged truth.

`.hapaCatalog` (`hapa-catalog-node`, port `8770`) is explicitly a commerce/governance Card origin and subscriber. It owns products, SKUs, offers, inventory, rights, parties, media, Operator Shell policy, and source snapshots. Overwind owns acknowledged Card identity, history, comments, search order, relationships, and lineage.

## Change index

| Surface | Current record |
| --- | --- |
| Hapa front door | `docs/UNIVERSAL_HAPA_CARD_PLANE.md`, `docs/HAPA_CATALOG.md`, `docs/ECOSYSTEM_ARCHITECTURE.md`, `docs/NODE_MAP.md`, `docs/GLOSSARY.md`, `hapa-node.json` |
| Wiki | `Operations/Universal Hapa Card Plane.md`, `.hapaCatalog` node page, Overwind node page, replication Flow Explainer |
| Node Space generated registry | `site/generated/protocol-flows/universal-hapa-card-plane-replication.json`, `docs/PROCESS_FLOW_EXPLAINER_REGISTRY.md`, `docs/PROCESS_FLOW_CARDS.md` |
| Standards flow | Wiki and generated `hapa-protocol-standards-consolidation` records now include `.hapaCatalog + Overwind` |
| Second Brain | README/CLI ownership language plus `wiki_articles/universal-hapa-card-plane.md` and updated Catalog article |
| Runtime registry | `~/.hapa_node_registry.json` contains Catalog source/subscriber ownership, ports, offline policy, and Overwind serving contract |
| Dev Proto/Atlas | producer and subscriber-cutover docs plus superseded search-facade claims |
| Avatar Builder | origin and subscriber docs, manifest, and historical Hell Week decisions labeled compatibility/superseded |
| Catalog | origin/subscriber docs and manifest with 2,021 commerce plus 11 governance population |
| Lance | origin/rebuildable-subscriber contract and manifest |
| Anvil and Lore | source-specific origin contracts and manifests; unsupported native operations remain unclaimed |
| Overwind | README, node manifest, surface parity, event/lineage/API/serving/security/SLO/chaos/DR docs |

## Automated gate

Run:

```bash
cd /Users/calderwong/Desktop/hapa-overwind-node
python3 scripts/test_card_docs_registry_parity.py
```

The gate validates required representations, `.hapaCatalog` ownership and adapter language, canonical ports, JSON manifests, and stale active claims. Historical ADRs may remain only when visibly superseded.
