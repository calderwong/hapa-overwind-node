# Universal Card backup, restore, and disaster recovery

Postgres is the only disaster-recovery authority. Redis, Elasticsearch, Lance, and app-local subscriber caches are disposable projections and must never be included as required backup inputs.

The local target is zero acknowledged-event loss for a completed backup, scheduled every 15 minutes (RPO ≤ 15 minutes), and a complete single-node restore plus projection rebuild within 30 minutes (RTO ≤ 30 minutes). Backups are retained for 14 days under `~/.hapa-overwind/backups/cards/`, with directories mode `0700` and files mode `0600`.

Create and verify:

```bash
python3 scripts/backup_card_ledger.py create
python3 scripts/backup_card_ledger.py verify --manifest ~/.hapa-overwind/backups/cards/<backup-id>/manifest.json
```

Each backup contains a schema-only Postgres archive, Card-table data archive, SHA-256 file checksums, table counts, ledger/head digests, captured watermark, and an explicit private-data warning. It includes immutable events, aliases, receipts, producer/subscriber checkpoints, outbox/delivery/dead-letter state, and rebuildable Postgres projections.

Restore drill:

1. Create an empty replacement database.
2. Restore `postgres-schema.dump`, then `card-data.dump` with `pg_restore`.
3. Verify file checksums, table counts, event watermark, event digest, and head digest against `manifest.json`.
4. Run `SELECT hapa_rebuild_card_projections();` and prove the rebuilt head/comment/relationship digest equals the pre-rebuild digest.
5. Rebuild Elasticsearch with a new versioned index and alias swap.
6. Replay Redis only from the restored committed Postgres outbox.
7. Start a zero-state snapshot/delta subscriber, drain to the restored head, compare its head digest, and acknowledge its cursor.
8. Run Card observability and the full smoke suite. Do not advertise recovery if any missing range, quarantine, unresolved conflict, dead letter, or digest mismatch remains.

`python3 scripts/test_card_disaster_recovery.py` performs the complete empty-service drill with disposable replacement Postgres, Redis, Elasticsearch, and subscriber state and records measured RPO/RTO.
