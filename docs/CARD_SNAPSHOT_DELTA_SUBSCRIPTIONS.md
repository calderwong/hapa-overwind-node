# Card Snapshot and Delta Subscriptions

Subscribers bootstrap from a consistent Postgres watermark, page the complete Card head set with an expiring snapshot cursor, then resume from that watermark through ordered deltas. Postgres is replay authority; Redis Streams are an acceleration path only.

Authenticated endpoints:

- `POST /v1/cards/subscriptions/register`
- `GET /v1/cards/subscriptions/snapshot`
- `GET /v1/cards/subscriptions/deltas`
- `POST /v1/cards/subscriptions/ack`
- `GET /v1/cards/subscriptions/status`
- `GET /v1/cards/subscriptions/repair`

Snapshot cursors bind subscriber identity, fixed watermark, last Card ID, and expiry. Expired or scope-mismatched cursors fail explicitly and require a new snapshot. Delta responses include head, lag, next cursor, more-state, batch bounds, backpressure threshold, and `streaming`/`backpressured` state. A cursor ahead of Overwind, a future repair range, or a missing retained range fails with an explicit degraded/snapshot-required response.

Acknowledgements bind ledger cursor to event ID and advance checkpoints monotonically. Replays can therefore contain transport duplicates without producing duplicate logical effects. Repair returns an exact bounded Postgres range and reports any missing positions instead of concealing them.

Default maximum batch is 500. Client-specific batches and backpressure thresholds are stored in `hapa_card_subscription_clients`; durable progress is stored in `hapa_card_subscriber_checkpoints`.
