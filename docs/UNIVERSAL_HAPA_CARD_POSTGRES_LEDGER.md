# Universal Hapa Card Postgres Ledger v1

The Universal Hapa Card ledger is installed by `schema/postgres.sql` and accessed by `hapa_overwind/card_ledger.py`.

## Durable and rebuildable boundaries

Durable append-only truth:

- `hapa_card_events` — ordered immutable Card events and complete event JSON.
- `hapa_card_conflicts` — quarantined input evidence.
- `hapa_card_dead_letters` — failed subscriber delivery evidence.

Transactional projections and delivery state:

- `hapa_card_heads`
- `hapa_card_aliases`
- `hapa_card_comments`
- `hapa_card_relationship_events` and `hapa_card_relationships`
- `hapa_card_receipts`
- `hapa_card_producer_watermarks`
- `hapa_card_subscriber_checkpoints`
- `hapa_card_outbox`

`hapa_card_events` and `hapa_card_relationship_events` reject direct `UPDATE` and `DELETE`. Corrections, relationship removals, and Card deletions are represented by new immutable events.

## Atomic append

`hapa_append_card_event(jsonb)` obtains a Card-scoped transaction lock, checks the stream head, inserts the immutable event, and calls the projection function in the same PostgreSQL statement. Head, aliases, comment/relationship projection, receipt, producer watermark, and outbox are therefore either all visible or all rolled back.

Duplicate retries with the same event ID and digest return the existing receipt and ledger position without a new logical event. Revision, previous-digest, and Lamport checks run against the locked head.

## Replay

`hapa_rebuild_card_projections()` empties only rebuildable Card projections and replays `hapa_card_events` in ledger-position order through the same projection function. Original event rows and acceptance timestamps remain untouched.

`scripts/test_card_ledger.py` creates a disposable PostgreSQL database, applies the full schema, appends a representative stream, proves duplicate idempotency and atomic rollback, verifies direct mutation rejection, snapshots every projection, rebuilds from an empty projection set, compares canonical SHA-256 snapshots, and drops the disposable database. Production ledger history is never deleted for testing.

The next integrity task strengthens database-level digest, sequence, cycle, and legacy-alias migration constraints. The next ingress task exposes authenticated durable append acknowledgements through API surfaces.
