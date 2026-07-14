# Universal Hapa Card Transactional Outbox Relay

Every accepted Card event creates exactly one `hapa_card_outbox` row in the ledger transaction. Redis, Elasticsearch, and feed consumers receive Card changes only through that committed outbox; Card ingress never writes those subscribers directly.

## Durable delivery model

- `hapa_card_subscribers` registers Redis, Elasticsearch, and feed consumers.
- `hapa_card_outbox_deliveries` creates one durable delivery record per subscriber and event.
- `hapa_claim_card_outbox` uses row locks with `SKIP LOCKED`, bounded claims, expiring leases, and attempt counters.
- `hapa_ack_card_outbox` marks a delivery and advances its durable subscriber checkpoint only after the consumer effect succeeds.
- `hapa_nack_card_outbox` applies exponential retry delay and moves exhausted work into `hapa_card_dead_letters`.
- `hapa_card_delivery_effects` records one logical consumer effect per subscriber/event.

The outbox has no 10,000-row cap. It emits one row per newly accepted event, including tombstones; an idempotent duplicate creates no new outbox row.

## Consumer idempotency

- Redis uses one Lua operation to guard by event ID, update the Card head packet, and append the stream entry exactly once.
- Elasticsearch indexes by Card ID with external-greater-or-equal version equal to the Postgres ledger position, so duplicate or older delivery cannot regress the document.
- Durable feed rows use `(subscriber_id, event_id)` as their primary key.

If a worker is killed after applying an effect but before acknowledgement, the lease expires and the event is reclaimed. The consumer effect is idempotent, the effect audit remains one row, and the second attempt safely advances the checkpoint.

`hapa_overwind/card_relay.py` is the only Card-specific subscriber writer. Existing generic entity/media and metrics projection paths are separate domains; they do not consume or mutate the Universal Card ledger.
