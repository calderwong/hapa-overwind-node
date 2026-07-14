# Universal Hapa Card Durable Ingress v1

Overwind exposes authenticated append surfaces defined by `schema/hapa-card-ingress.openapi.json`:

- `POST /v1/cards/events`
- `POST /v1/cards/events/batch`

Both require the node bearer token and `X-Hapa-Origin-Node`. The origin header may list multiple comma-separated origin nodes for a trusted local relay; each event's `origin.node` must be authorized by that header. Stronger per-node keys and publication policy remain part of the later security gate.

## Durable acknowledgement

A success response is returned only after `hapa_append_card_event(jsonb)` commits. It contains:

- durable event ID and event digest;
- Card revision;
- origin node and sequence acknowledgement;
- Overwind ledger watermark;
- deterministic receipt ID;
- `durable: true` and `authoritative_backend: postgres`.

An exact retry returns `idempotent_duplicate` with the original revision, receipt, and ledger position.

## Batch and conflict behavior

Batch input is sorted by origin node and origin sequence before independent append transactions. The response remains aligned with the caller's original array order. Missing ranges, stale revisions, digest conflicts, alias conflicts, relationship cycles, malformed events, and origin mismatches receive explicit per-event outcomes.

Rejected input is recorded in `hapa_card_conflicts` with attribution and diagnostics. A poison event cannot roll back a successfully committed independent origin stream; mixed batches return HTTP 207 with per-event results.

CLI parity:

```bash
python3 -m hapa_overwind card-append-event --input event.json --origin hapa-dev-proto
python3 -m hapa_overwind card-append-batch --input events.json --origin hapa-dev-proto --origin hapa-catalog-node
```

`scripts/test_card_ingress_api.py` starts an authenticated temporary Overwind HTTP server backed by a disposable real PostgreSQL database and verifies unauthorized access, durable acknowledgement, retries, reordered batches, gaps, poison isolation, origin mismatch, CLI parity, conflict persistence, and event/receipt/outbox count equality.
