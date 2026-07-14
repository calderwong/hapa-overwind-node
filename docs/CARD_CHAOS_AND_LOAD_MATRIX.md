# Universal Card chaos and load matrix

The release chaos harness is `python3 scripts/test_card_chaos_load.py`. It uses an isolated Postgres database and disposable Redis prefixes/Elasticsearch indexes; it never mutates the live Card ledger.

The matrix covers five producing origins, shuffled offline batches, exact duplicates, origin-sequence forks, concurrent revisions, comments, parent-child lineage, ten declared subscribers, subscriber catch-up, Postgres reconnect, Redis loss/replay, Elasticsearch loss/versioned rebuild, and a 100,000-Card Postgres/Redis/Elasticsearch performance corpus. Every subscriber must end at the same Card-head digest with zero lag. Conflicts remain quarantined and Card history must not shrink.

Temporary search indexes and Redis keys are deleted even on failure. Recovery always starts from the immutable Postgres ledger/outbox. Published latency targets come from `docs/CARD_CONVERGENCE_SLOS.md`; the harness records p50/p95/p99 for Postgres reads, Redis hot reads, Elasticsearch search, and canonical append/comment/history/lineage operations.
