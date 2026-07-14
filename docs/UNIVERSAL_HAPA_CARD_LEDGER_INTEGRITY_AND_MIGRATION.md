# Universal Hapa Card Ledger Integrity and Legacy Migration

The ledger enforces Card identity and lineage invariants before an event becomes visible:

- Origin sequences begin at one and advance without gaps or reuse.
- Optimistic expected revision must equal the locked Card head.
- Previous-event digest must equal the locked head digest.
- Lamport clocks advance within the stream.
- Event/Card identity, event vocabulary, actor, visibility, and digest shapes are database constraints.
- Alias claims cannot silently move between canonical Cards.
- Active `parent_of` relationships cannot create a directed cycle.
- Duplicate event ID plus digest is idempotent; conflicting input rolls back without partial ledger or projection state.

## Legacy migration

`hapa_overwind/legacy_card_migration.py` and `scripts/migrate_legacy_card_aliases.py` convert attributable source observations into deterministic genesis and revision events.

- Global IDs retain source node and local ID.
- Every observation carries its source ref, source schema, SHA-256 source fingerprint, and the explicit claim `observed_snapshot_only`.
- Repeated identical source observations are deduplicated.
- The same migration input produces byte-identical events and migration digest.
- An alias claimed by multiple canonical Cards is excluded from all active mappings and appears in the collision and quarantine report. Distinct origins are never silently merged.

The checked migration report at `/Users/calderwong/Documents/Codex/2026-07-10/ple/outputs/legacy-card-alias-migration-report.json` contains three canonical Cards, four attributable events, one deduplicated observation, one ambiguous alias, and three quarantined alias claims.

`scripts/test_card_ledger_integrity.py` runs all constraints and the migration pack against a disposable real PostgreSQL database, proves atomic rejection, and drops the database after the test.
