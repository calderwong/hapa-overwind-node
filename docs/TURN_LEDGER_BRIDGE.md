# Turns Ledger owner bridge · initial local delivery

This is a separate operator-local CLI surface, not a Card event, Second Brain mirror, accepted memory, or authenticated HTTP endpoint. The origin remains Hapa Turns Ledger. Postgres acknowledges immutable semantic records; dedicated Redis/Elasticsearch projections are rebuildable, not durable authority. Recurring delivery and HTTP integration remain open.

Run from this repository:

```sh
python3 -m hapa_overwind.turn_ledger_bridge ingest --input /absolute/private/batch.json
python3 -m hapa_overwind.turn_ledger_bridge ingest --input /absolute/private/batch.json --apply --receipt-output /absolute/private/receipt.json
python3 -m hapa_overwind.turn_ledger_bridge verify --input /absolute/private/batch.json
python3 -m hapa_overwind.turn_ledger_bridge search "archive"
python3 -m hapa_overwind.turn_ledger_projection project --edition <semantic-edition> --max-seconds 180 --apply
python3 -m hapa_overwind.turn_ledger_projection search "archive"
python3 -m hapa_overwind.turn_ledger_projection hot <HTLS1-reference>
```

Input files must be owner-only, non-symlink, at most 2 MB. Closed schema `hapa.turn-ledger.batch.v1`, fixed origin `hapa-turns-ledger`, sequential batches of 1–100 records. Each record retains HTLS1 reference, kind, proposed name/summary, member pointers, evidence result IDs and original projection actor/model/harness/Avatar attribution. No raw-message or Pilot-profile field exists. Summaries are still private derived text; this is not a public export. CLI access relies on the local operator/database boundary, not proof of an authenticated remote agent. Source evidence remains in the origin ledger; referenced children can be pending delivery.

## Search and hot projections

The projector reads Elasticsearch with `_mget` before writing. Exact immutable
documents are verified in place and can refresh Redis without an Elasticsearch
rewrite. New documents remain subject to the search service's write safeguards.
Search failures report rejection types without including private response bodies.

One exclusive local lock; at most 100 records per batch. One psql child or direct loopback socket request at a time, no shell/retries/background children; HTTP redirects/proxies disabled, request timeouts of 10 seconds. Budget checked between batches, not a hard kill of an in-flight request. Only exact Elasticsearch `_mget` and Redis `MGET` matches produce append-only Postgres projection checkpoints. Partial failures leave acknowledged records intact. Resume uses the latest verified cursor for the frozen edition. `--rebuild` starts from the beginning to repair eviction/expiry; repeat it after an interrupted rebuild. Resumed completion reports historical checkpoints, not proof all caches remain present. Redis expires after 86,400 seconds. Recurring refresh, API/UI parity, stronger projection-run identity and authenticated remote ingress remain open.

`schema/turn_ledger.sql` owns separate append-only batch/record tables. Transactions serialize this origin, reject gaps/forks and conflicting immutable references, and acknowledge only after successful commit. Exact repeats return the prior receipt. Postgres GIN text search is available independently of Elasticsearch. A receipt is durable storage evidence, not downstream consumption or reviewed truth.

Process gate: file-based CLI → at most one psql child at a time, depth 1; no shell, no inherited executable flags, SQL on stdin rather than process arguments, loopback host required. Ten-second statement/five-second lock deadlines, 30-second outer process deadline, subprocess timeout kills/waits; no internal retry. Preserve the live Overwind service; no restart required.
