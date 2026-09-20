# Universal Card backup, restore, and disaster recovery

Postgres is the only disaster-recovery authority. Redis, Elasticsearch, Lance, and app-local subscriber caches are disposable projections and must never be included as required backup inputs.

The local target is a recovery point no more than 15 minutes behind live Postgres (RPO ≤ 15 minutes), and a complete single-node restore plus projection rebuild within 30 minutes (RTO ≤ 30 minutes). The local design uses PostgreSQL physical base backups plus continuous WAL archiving:

- one verified physical base backup daily, retained for 14 days under `~/.hapa-overwind/backups/postgres-base/`;
- continuous WAL archiving under `~/.hapa-overwind/backups/postgres-wal/` with `archive_timeout = 900`;
- at least 48 hours of point-in-time WAL, extended automatically when the newest successful base backup is older than 48 hours;
- a launchd job at 03:15 local time plus `RunAtLoad`, with a 20-hour minimum age guard to prevent duplicate daily bases.

The physical backup command writes a PostgreSQL checksum manifest and is accepted only after `pg_verifybackup` succeeds. A Hapa manifest beside the backup records the start LSN/WAL segment, duration, retained-base count, WAL-prune result, and allocated size. Backup and WAL directories use mode `0700`; manifests and archived WAL use mode `0600`.

The required PostgreSQL settings are:

```conf
archive_mode = on
archive_timeout = 900
archive_command = '/usr/bin/python3 "/Users/calderwong/Library/Application Support/HapaOverwind/runtime/scripts/archive_postgres_wal.py" "%p" "%f"'
```

Create, verify, inspect, or prune physical recovery data:

```bash
python3 scripts/backup_postgres_pitr.py create --base-retention-days 14 --wal-retention-hours 48
python3 scripts/backup_postgres_pitr.py verify
python3 scripts/backup_postgres_pitr.py status
python3 scripts/backup_postgres_pitr.py prune --base-retention-days 14 --wal-retention-hours 48
```

For recent point-in-time recovery, restore the newest physical base and replay archived WAL to the requested recovery target. For recovery points older than the WAL window, restore the corresponding retained daily base at its completed state. Because these backups are local to the same disk, they protect against corruption and operator error, not total device loss; replicate them off-device for device-loss recovery.

## Logical Card export

The logical Card backup remains available on demand as a portable, independently verifiable export and for the empty-service disaster-recovery drill. It is no longer scheduled every 15 minutes.

Create and verify:

```bash
python3 scripts/backup_card_ledger.py create
python3 scripts/backup_card_ledger.py verify --manifest ~/.hapa-overwind/backups/cards/<backup-id>/manifest.json
```

Each backup contains a schema-only Postgres archive, Card-table data archive, SHA-256 file checksums, table counts, ledger/head digests, captured watermark, and an explicit private-data warning. It includes immutable events, aliases, receipts, producer/subscriber checkpoints, outbox/delivery/dead-letter state, and rebuildable Postgres projections.

Logical restore drill:

1. Create an empty replacement database.
2. Restore `postgres-schema.dump`, then `card-data.dump` with `pg_restore`.
3. Verify file checksums, table counts, event watermark, event digest, and head digest against `manifest.json`.
4. Run `SELECT hapa_rebuild_card_projections();` and prove the rebuilt head/comment/relationship digest equals the pre-rebuild digest.
5. Rebuild Elasticsearch with a new versioned index and alias swap.
6. Replay Redis only from the restored committed Postgres outbox.
7. Start a zero-state snapshot/delta subscriber, drain to the restored head, compare its head digest, and acknowledge its cursor.
8. Run Card observability and the full smoke suite. Do not advertise recovery if any missing range, quarantine, unresolved conflict, dead letter, or digest mismatch remains.

`python3 scripts/test_card_disaster_recovery.py` performs the complete empty-service drill with disposable replacement Postgres, Redis, Elasticsearch, and subscriber state and records measured RPO/RTO.
