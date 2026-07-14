# Universal Card convergence SLOs

`GET /v1/cards/observability` is the privacy-safe Card-plane health surface. It reports aggregate origin acknowledgements, subscriber cursors and lag, oldest pending delivery, dead letters, Redis stream state, Elasticsearch/Redis watermark drift, and per-operation API p50/p95/p99/error rate by serving backend. It never returns Card titles, bodies, comments, prompts, or source paths.

The release-critical targets are zero subscriber lag, zero dead letters, zero stale Redis keys, zero stale Elasticsearch documents, and no pending delivery older than 60 seconds. API error rate warns above 1%; p95 targets are 250 ms for read, 750 ms for search/lineage, and 1,000 ms for append/comment. Historical delivery percentiles include the initial fleet backfill and are labeled separately from current lag gates.

Every failing gate includes a repair hint. Subscriber lag calls for replay and acknowledgement; Elasticsearch drift calls for a versioned rebuild and alias swap; Redis drift calls for replay from the committed Postgres outbox; dead letters require the audited admin requeue surface. The immutable Card ledger is never repaired by rewriting history.

Run `python3 scripts/test_card_observability.py` to inject a stalled subscriber, stale Elasticsearch projection, stale Redis key, and dead letter, prove all four gates fail, then reconcile the fixture and prove the health state returns to clean. Run `python3 -m hapa_overwind smoke` after deployment.
