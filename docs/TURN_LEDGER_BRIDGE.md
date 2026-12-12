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
