# Universal Hapa Card Plane — Documentation Release Parity

- **Status:** Released and verified
- **Updated:** 2026-07-11
- **Contract:** `hapa.card-docs-registry-parity.v2`
- **Executable gate:** `scripts/test_card_docs_registry_parity.py`
- **Canonical contract:** `/Users/calderwong/Desktop/hapa/docs/UNIVERSAL_HAPA_CARD_PLANE.md`
- **Release evidence:** `docs/UNIVERSAL_HAPA_CARD_PLANE_V1_RELEASE.md`

## Documentation release parity

The released Card-plane contract is represented across the Hapa front door, protocol standards, lifecycle and operating-model documentation, Worldbuilding Wiki, generated flow sidecars, Second Brain articles and API/CLI docs, `.Overwatch` runbooks, the node registry, the ecosystem white paper, the portable documentation reader, and each participating node's README/AGENTS/adapter documents.

Every active description preserves the same ownership boundary:

1. Origin nodes—including `.hapaCatalog`, Dev Proto/Atlas, Avatar Builder, Lance, Anvil, Lore, Second Brain, and authenticated agents—retain native authoring custody and a durable origin outbox.
2. Events are immutable and monotonic. An event is not called replicated until Overwind durably acknowledges it.
3. Overwind Postgres is the subscriber source of truth for acknowledged Card identity, revisions, temporal comments, relationships, parents/children, history, and lineage.
4. Redis serves hot heads, status, watermarks, invalidation, and streams.
5. Elasticsearch serves stable search, sort, facets, and fixed-watermark candidate sets.
6. Node-local subscriber stores are rebuildable projections; offline reads are explicitly bounded `local-stale` responses.

## Service identity

| Surface | Address | Responsibility |
|---|---:|---|
| Second Brain | `127.0.0.1:8767` | private raw memory/evidence ownership and Card-origin retrieval client |
| `.hapaCatalog` | `127.0.0.1:8770` | commerce/governance Card origin and subscriber |
| Overwind | `127.0.0.1:8788` | acknowledged subscriber truth and efficient Card serving |

These addresses are intentionally distinct. Second Brain references to `8788` mean its Overwind dependency, never its own API.

## Primary synchronized surfaces

- Hapa: `README.md`, `AGENTS.md`, `docs/FLOWCHART.md`, `docs/UNIVERSAL_HAPA_CARD_PLANE.md`, `docs/HAPA_CATALOG.md`, `docs/HAPA_PROTOCOL_STANDARDS.md`, `docs/OPERATING_MODEL.md`, `docs/NODE_DEVELOPMENT_LIFECYCLE.md`, `docs/WIKI_EXPANSION_MAP.md`, and flow registries/cards.
- Wiki: `Operations/Universal Hapa Card Plane.md`, released replication/standards Flow Explainers, node index, and Existing node pages for Overwind and Catalog.
- Node-local: Overwind, `.hapaCatalog`, Dev Proto/Atlas, Avatar Builder, Lance, Anvil, Lore, Agent Registry, and Second Brain front doors plus adapter/cutover docs.
- Operations and distribution: `.Overwatch` runbooks, `~/.hapa_node_registry.json`, fleet white paper, and both portable documentation readers.
- Retrieval: Second Brain curated articles and the Overwind Elasticsearch/Redis projection refreshed from them.

## Historical exclusions

The parity gate does not rewrite immutable or deliberately historical evidence:

- `hapa-memvid-node/outputs/**` smoke and rehydration snapshots;
- repo `outputs/**`, build/dist/cache directories, generated test fixtures, and third-party dependencies;
- `Hapa_Worldbuilding_Wiki/Nodes/Proposed/hapa-overwind-node.md`, retained as a labeled superseded proposal redirect;
- `Hapa_Worldbuilding_Wiki/Raw/app-index/hapa-wiki-viewer-index.json`, which is freshly generated and therefore inventories that labeled redirect as a historical page ID while routing current readers to `Nodes/Existing/hapa-overwind-node.md`;
- historical problem statements in `UNIVERSAL_HAPA_CARD_SUBSCRIBER_TRUTH_ADR.md` and the pre-cutover fleet census, both explicitly labeled as historical evidence.

Historical text may describe an earlier gap only when the surrounding document makes the superseded status unambiguous.

## Verification

Run:

```bash
cd /Users/calderwong/Desktop/hapa-overwind-node
python3 scripts/test_card_docs_registry_parity.py
```

The gate validates required release language, current registry roles and ports, key JSON manifests/flow sidecars, and the absence of known stale active claims.
