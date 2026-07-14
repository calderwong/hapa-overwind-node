# Ledger-only Card mutation API

Overwind exposes create, revise, tombstone, and restore operations as immutable event appends. It has no HTTP `DELETE` route and no destructive Card replacement operation.

Clients call `POST /v1/cards`, `POST /v1/cards/{card_id}/revisions`, `POST /v1/cards/{card_id}/tombstone`, or `POST /v1/cards/{card_id}/restore`. Every request supplies an authenticated `origin_node`, contiguous `origin_sequence`, `expected_revision`, origin-scoped `idempotency_key`, and attributed actor. The bearer-authenticated `X-Hapa-Origin-Node` header must authorize the declared origin.

The Postgres `hapa_append_card_mutation` function serializes a given origin/idempotency key and appends through `hapa_append_card_event` in the same transaction. A byte-equivalent logical retry returns the original durable acknowledgement. Reuse of the key with different content returns a deterministic conflict. Failed validation or ledger appends do not consume the key.

Successful acknowledgements include event ID, resulting Card revision, ledger/Overwind watermark, receipt ID, event digest, and origin acknowledgement. Stale expected revisions, origin sequence gaps, invalid state transitions, and origin identity mismatches are explicit errors. Prior events, receipts, and projections remain append-only; tombstone and restore are themselves attributable events.

The contract is in `schema/hapa-card-mutations.openapi.json`. Run `python3 scripts/test_card_mutations.py` for conflict, idempotency, authorization, durable acknowledgement, append-only trace, and no-delete-route fixtures.
