# Universal Hapa Card Identity and Envelope v1

The canonical Card contract is `hapa.card.envelope.v1`, defined by `schema/hapa-card-envelope.schema.json` and enforced by `hapa_overwind/card_contract.py`.

## Identity rule

Every Card has a reversible global ID:

`hapa-card:v1:<base64url(origin_node)>:<base64url(origin_local_id)>`

The origin node is part of identity, so two nodes may both own a native Card called `card-001` without collision. The canonical native alias uses the same reversible components under `hapa-native:v1`. Additional aliases may be registered, but one alias may never resolve to two global Cards.

## Truth-preserving envelope

- `content.authoritative` preserves the origin-owned object without projection rewrites.
- `content.digest` is SHA-256 over canonical JSON of those authoritative fields.
- `projections` contains rebuildable subscriber/search/cache representations.
- `derived` contains computed annotations.
- `truth`, `revision`, `provenance`, and `timestamps` state what was authored, acknowledged, and served.

Normalizing and then denormalizing returns the exact authoritative object. The contract rejects altered digests, mismatched global IDs, missing native aliases, and alias collisions.

## Fleet fixtures

Synthetic fixtures cover Lance, Dev Proto, Atlas, Avatar Builder, `.hapaCatalog`, Anvil, Second Brain, and Wiki Cards. They intentionally reuse local ID `card-001` across several origins to prove origin-scoped collision safety.

This is the identity/envelope foundation. Immutable events, causal lineage, Postgres persistence, and durable alias tables are separate dependency-following tasks on the Universal Hapa Card Plane board.
