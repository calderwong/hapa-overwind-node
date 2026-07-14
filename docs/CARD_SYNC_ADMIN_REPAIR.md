# Card sync administration, anti-entropy, and repair

The Card admin plane requires both the normal bearer token and `X-Hapa-Admin: true`. `GET /v1/admin/cards/sync` reports the immutable ledger head/digest, every producer head, every active subscriber cursor/prefix digest/lag, oldest pending delivery, missing source ranges inferred from quarantined gaps, unresolved conflicts, dead letters, and drift.

`POST /v1/admin/cards/repair` supports range replay, subscriber checkpoint acknowledgement after digest verification, origin-range attestation, conflict resolution by a durable replacement event, and dead-letter requeue. Every operation is scoped, actor-attributed, origin-independent, and protected by an actor/idempotency key. Same-content retries return the original action; changed-content reuse conflicts.

Repair evidence appends to `hapa_card_admin_actions`, whose update/delete trigger is the same append-only guard used by the event ledger. Subscriber checkpoint and quarantine/dead-letter operational state may advance transactionally with that evidence, but `hapa_card_events` is never changed. Range digests derive from ordered immutable event digests.

The contract is `schema/hapa-card-admin.openapi.json`. Run `python3 scripts/test_card_admin_repair.py` for authorization, source-gap discovery/replay, stale-subscriber digest repair, idempotency, conflict resolution, audit immutability, and final reconciliation.
