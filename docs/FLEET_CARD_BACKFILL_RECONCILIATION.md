# Fleet Card Backfill and Reconciliation

The Universal Card genesis now reconciles seven active origin streams into 12,995 immutable heads:

| Origin | Heads |
| --- | ---: |
| `.hapaCatalog` | 2,032 |
| Dev Proto / Wiki-backed native Cards | 1,947 |
| Avatar Builder canonical Avatar + Item Cards | 1,512 |
| Anvil | 10 |
| Lore | 21 |
| Second Brain turn + wisdom Cards | 7,428 |
| Second Brain attributed agent notes | 45 |

The 1,909 Hell Week rows formerly embedded in the stale Avatar shell are recorded as a retired rebuildable duplicate projection. They are not double-counted as an authoring origin; their source-backed native records are covered by the 1,947 Dev Proto stream.

Backfill is resumable and digest-idempotent. Source-owned large inline Avatar/item payloads remain at the source; the Card envelope carries the full source-record digest, portable fields, and digests/counts for transport-hostile nested payloads. Missing records append tombstones. Malformed or colliding identities enter quarantine rather than disappearing behind an upsert.

The serving reconciliation bulk-rebuilds Redis and a fresh versioned Elasticsearch index from committed Postgres state, recreates the durable feed, and advances subscriber checkpoints only after parity. The acceptance gate requires exact equality across source spool event chains, Postgres events/heads/receipts/outbox, Redis heads, Elasticsearch documents, feed records, and all three subscriber cursors. Pending deliveries, unresolved conflicts, dead letters, missing heads, stale heads, extras, and digest mismatches fail the run.

Commands:

```bash
python3 scripts/backfill_fleet_cards.py --upload
python3 scripts/reconcile_fleet_cards.py
python3 scripts/test_fleet_reconciliation.py
```

Runtime spools and reports live under `~/.hapa-overwind/` and are not repository artifacts.
