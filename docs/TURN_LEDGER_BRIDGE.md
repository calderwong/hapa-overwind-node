# Turns Ledger owner bridge · initial local delivery

This is a separate operator-local CLI surface, not a Card event, Second Brain mirror, accepted memory, or authenticated HTTP endpoint. The origin remains Hapa Turns Ledger. Postgres acknowledges immutable semantic records; Redis/Elasticsearch and recurring bulk delivery are not implemented by this adapter yet.

Run from this repository:

```sh
python3 -m hapa_overwind.turn_ledger_bridge ingest --input /absolute/private/batch.json
python3 -m hapa_overwind.turn_ledger_bridge ingest --input /absolute/private/batch.json --apply --receipt-output /absolute/private/receipt.json
python3 -m hapa_overwind.turn_ledger_bridge verify --input /absolute/private/batch.json
python3 -m hapa_overwind.turn_ledger_bridge search "archive"
```

Input files must be owner-only, non-symlink, at most2MB. Closed schema `hapa.turn-ledger.batch.v1`, fixed origin `hapa-turns-ledger`, sequential batches of1–100records. Each record retains HTLS1 reference, kind, proposed name/summary, member pointers, evidence result IDs and original projection actor/model/harness/Avatar attribution. No raw-message or Pilot-profile field exists. Summaries are still private derived text; this is not a public export. CLI access relies on the local operator/database boundary, not proof of an authenticated remote agent. Source evidence remains in the origin ledger; referenced children can be pending delivery.

`schema/turn_ledger.sql` owns separate append-only batch/record tables. Transactions serialize this origin, reject gaps/forks and conflicting immutable references, and acknowledge only after successful commit. Exact repeats return the prior receipt. Postgres GIN text search is available independently of Elasticsearch. A receipt is durable storage evidence, not downstream consumption or reviewed truth.

Process gate: file-based CLI → at most one psql child at a time, depth1; no shell, no inherited executable flags, SQL on stdin rather than process arguments, loopback host required. Ten-second statement/five-second lock deadlines,30-second outer process deadline, subprocess timeout kills/waits; no internal retry. Preserve the live Overwind service; no restart required. Metadata-only verification performed on2026-09-24: sequence1 archive-index record appended, duplicate replay and exact readback passed. Receipt SHA `c49a6ae6f8f9f490653ba3408cd54bf48d23f93471df38762ab759e2041904ad`. No full corpus/search-fleet readiness claim.
