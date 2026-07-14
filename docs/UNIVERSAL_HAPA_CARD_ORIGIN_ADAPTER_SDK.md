# Universal Hapa Card Origin Adapter SDK

Every Card-producing node gets a small SQLite/WAL spool owned by that origin. A source mutation and its canonical Card event are committed in one local transaction. Exported or queued means **pending**; only an Overwind durable acknowledgement changes an event to acknowledged.

The SDK provides capability discovery, contiguous origin-sequence enforcement, idempotency collision detection, offline batch spooling, retry and dead-letter state, restart-safe checkpoints, HTTP batch upload, durable receipt storage, and health reporting. Health includes source head, acknowledged head, pending ranges, failures, explicit repair states, and evidence links.

If an origin cannot atomically couple its existing source store to the SDK, it must call `record_unpaired_source_mutation`. This fails health with `source_mutation_without_outbox_event` until an attributable repair/backfill event is appended. Missing origin ranges fail before source state is changed.

Producer adapters for Dev Proto/Atlas, Lance, Avatar Builder, `.hapaCatalog`, Anvil, Lore, Second Brain, Wiki, and agents should wrap their native transaction where possible and otherwise use the explicit repair state. They must never report replication based on a file export, receipt file, or destination-specific push alone.
