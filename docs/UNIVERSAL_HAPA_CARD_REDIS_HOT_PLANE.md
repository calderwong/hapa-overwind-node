# Universal Hapa Card Redis Hot Plane

Redis is Overwind's rebuildable low-latency Card layer; it is never the durable history or subscriber checkpoint authority. Every Redis effect originates in the committed Postgres Card outbox. Loss, eviction, or a trimmed Stream range is repaired by replaying that outbox.

## Keys and guarantees

- `hapa:cards:v1:head:<card_id>` stores the current compact head with committed ledger position, revision, digest, origin, and tombstone state.
- `hapa:cards:v1:version:<card_id>` prevents late delivery from regressing a head.
- `hapa:cards:v1:stream` carries change notifications for consumer groups; event payloads include the Postgres ledger position.
- `cards:active`, `cards:tombstoned`, `index:ledger`, and `index:revision` support common hot sorts and filters.
- `invalidate:<card_id>` tracks affected versioned query-cache keys. A Card change deletes those caches atomically with its head update.
- `effect:<event_id>` makes relay redelivery idempotent.

Hot heads and effect guards use a seven-day TTL by default. The Stream defaults to an approximate 100,000-entry bound. Durable subscriber acknowledgement remains in Postgres; Redis consumer groups accelerate connected consumers and reclaim abandoned pending entries with `XAUTOCLAIM`.

## Memory, eviction, and drift

The Card plane uses the isolated `hapa:cards:v1` namespace and enforces a default one-million-key budget. Runtime status reports key count, budget breach, Redis maxmemory/policy, missing heads, stale heads, ahead-of-Postgres heads, and orphaned heads. Ahead-of-Postgres state fails health. The local runtime is configured with a 16 GiB maximum and `allkeys-lru`; Card correctness does not depend on retained Redis keys.

`replay_card_hot_plane` deletes only the selected Card namespace and rebuilds it from `hapa_card_outbox` in ledger order. This is the required repair when an expected Stream range or hot key has been evicted.
