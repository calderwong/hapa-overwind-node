# Turns Ledger for local operators

The [bridge](../hapa_overwind/turn_ledger_bridge.py) accepts attributed
chapter, topic, body and library records for a fixed edition. The origin is
`hapa-turns-ledger`. These records are unreviewed proposals. A receipt confirms
storage only. Card events and the Second Brain mirror retain their own contracts.

## Check the source offline

Use Python 3.10 or newer from the repository root.

```sh
python3 -m unittest discover -s tests -p 'test_turn_ledger*.py'
python3 -m hapa_overwind.turn_ledger_bridge --help
python3 -m hapa_overwind.turn_ledger_projection project --edition semantic:aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa
```

The [bridge tests](../tests/test_turn_ledger_bridge.py) show a synthetic
packet. The [projection tests](../tests/test_turn_ledger_projection.py) mock
Postgres, Elasticsearch and Redis calls. They exercise payload validation,
receipt errors and cache readback. Live database behavior needs its own check.

## Use a private batch

1. Review every field. Exclude raw turns, credentials and private file paths.
   The schema validates structure. It cannot decide whether a summary is
   appropriate to share. Keep the file private, outside the checkout, with
   no group or other permissions. Limits are 100 records and 2,000,000 bytes.
2. Set `BATCH` to that file and run
   `python3 -m hapa_overwind.turn_ledger_bridge ingest --input "$BATCH"`.
   Without `--apply` this computes a digest and never starts psql.
3. On an authorized deployment, check the intended psql binary, loopback host,
   database and account. Adding `--apply` creates the [schema](../schema/turn_ledger.sql)
   and commits a transaction. Use `--receipt-output` for a private receipt file.
   Preserve the original packet and sequence after an interrupted response.
   Replaying identical input returns the original receipt. Gaps and conflicting
   sequence numbers stop the append.
4. **The verify command replays the write.** It can append a new batch before
   reporting a failed duplicate check. Reserve it for previously acknowledged
   batches. Use `search` to query Postgres without replaying.

## Project an acknowledged edition

The [projection module](../hapa_overwind/turn_ledger_projection.py) reads
acknowledged Postgres records. Run the dry run above with the intended edition.
Only use `--apply` when local Elasticsearch and Redis are authorized to hold the
records. It writes full records to these services on loopback. Keep results
and terminal output private.

A single lock protects the run. Each batch is checked against both stores
before the checkpoint advances. The time budget is checked between batches.
Resume the same edition after interruption. Redis keys expire after 24 hours.
Use `--rebuild` to revisit expired or evicted records from the beginning.
The CLI never schedules recurring updates.

## Notes from the line in use: search and hot projections

Refresh now reads `_mget` first and does not rewrite exact immutable documents. On2026-09-24 Elasticsearch enabled its100GBstrict-free flood-stage block (strict53.1GB, macOS-managed available2.45TB). An unnecessary rewrite failed; the corrected refresh verified all8,899existing documents and refreshed Redis without changing the safeguard. New documents remain subject to the block. Search rejection types are reported without private response bodies. Seven focused bridge/projection tests pass.

All8,899records of semantic8893d6c449d92ce46777a59457f37e0f were delivered by the origin and projected with exact readback on2026-09-24. Dedicated index `hapa_turn_ledger_v1` and keys `overwind:turn-ledger:<sha256(reference)>` preserve record hashes, origin references, attribution and Postgres receipt IDs. Elasticsearch search and a Redis Library hit were verified. Summaries stay private; neither endpoint is a public publication route.

One exclusive local lock; at most100records per batch. One psql child or direct loopback socket request at a time, no shell/retries/background children; HTTP redirects/proxies disabled, request timeouts10seconds. Budget checked between batches, not a hard kill of an in-flight request. Only exact Elasticsearch `_mget` and Redis `MGET` matches produce append-only Postgres projection checkpoints. Partial failures leave acknowledged records intact. Resume uses the latest verified cursor for the frozen edition. `--rebuild` starts from the beginning to repair eviction/expiry; repeat it after an interrupted rebuild. Resumed completion reports historical checkpoints, not proof all caches remain present. Redis expires after86,400seconds. Recurring refresh, API/UI parity, stronger projection-run identity and authenticated remote ingress remain open.

`schema/turn_ledger.sql` owns separate append-only batch/record tables. Transactions serialize this origin, reject gaps/forks and conflicting immutable references, and acknowledge only after successful commit. Exact repeats return the prior receipt. Postgres GIN text search is available independently of Elasticsearch. A receipt is durable storage evidence, not downstream consumption or reviewed truth.

Process gate: file-based CLI → at most one psql child at a time, depth1; no shell, no inherited executable flags, SQL on stdin rather than process arguments, loopback host required. Ten-second statement/five-second lock deadlines,30-second outer process deadline, subprocess timeout kills/waits; no internal retry. Preserve the live Overwind service; no restart required. Metadata-only verification performed on2026-09-24: sequence1 archive-index record appended, duplicate replay and exact readback passed. Receipt SHA `c49a6ae6f8f9f490653ba3408cd54bf48d23f93471df38762ab759e2041904ad`. No full corpus/search-fleet readiness claim.
