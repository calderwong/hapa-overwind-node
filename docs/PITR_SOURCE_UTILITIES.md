# PostgreSQL recovery utilities

This source branch packages the Overwind physical backup and WAL helpers.
It includes no scheduler or installation changes.

- [Backup utility](../scripts/backup_postgres_pitr.py). Use `status` to inspect
  existing base manifests and WAL inventory. `verify` uses PostgreSQL's
  `pg_verifybackup` to check a selected backup, or the newest recorded base.
  Successful verification does not establish a successful restore.
- [WAL archive helper](../scripts/archive_postgres_wal.py). The PostgreSQL
  owner can configure it to archive a single WAL segment to the private
  local archive. It refuses to overwrite a different segment of the same name.
- [Retention fixture tests](../tests/test_backup_postgres_pitr.py). Run
  `python3 -B tests/test_backup_postgres_pitr.py` from the repository root.
  These tests use temporary paths and synthetic files.

The backup utility uses the connection configuration in
[`hapa_overwind/settings.py`](../hapa_overwind/settings.py) and searches for
PostgreSQL tools alongside the configured `psql`. Check the configured
database, backup root, WAL root and retention before running `create` or
`prune`. Both can remove expired backup material. Keep backup data and
operational outputs within the [publication boundary](PUBLICATION_BOUNDARY.md).
