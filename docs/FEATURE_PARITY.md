# Overwind interface coverage

Use the [Card release matrix](../docs/HAPA_SURFACE_PARITY.md) for the specific historical release. The checks below distinguish the Card service from the [local ledger](../docs/TURN_LEDGER_BRIDGE.md). Prefix ordinary commands with `python3 -m hapa_overwind`.

| Capability | API | CLI | UI | Data source | Auth | Verification | Status |
| --- | --- | --- | --- | --- | --- | --- | --- |
| Service identity | `GET /health`, `GET /ready`, `GET /capabilities` | `health`, `readiness`, `capabilities` | Local dashboard | Live process and dependency probes | Loopback for health and readiness, bearer for capabilities | Match the node identifier and check readiness separately from liveness | partial |
| Candidate retrieval | `GET /v1/lineage/candidates` | `lineage-candidates QUERY` | No distinct lineage search verified | Indexed mirror or marked development fallback | API bearer, trusted local CLI | Compare IDs and backend markers for the same query. A cache hit cannot prove acknowledgement. | partial |
| Validate an edition | No HTTP adapter | `python3 -m hapa_overwind.turn_ledger_bridge ingest --input FILE` | No operator form | Private bounded batch | Owner-only input file | Use the synthetic [bridge tests](../tests/test_turn_ledger_bridge.py) and confirm dry run returns no durable receipt | partial |
| Rebuild search views | No HTTP adapter | `python3 -m hapa_overwind.turn_ledger_projection project --edition ID` | No rebuild UI | Acknowledged Postgres records, Elasticsearch and Redis | Local operator. Apply requires permission for all three services. | [Projection tests](../tests/test_turn_ledger_projection.py) check readback with mocks. Verify a live checkpoint separately. | partial |

The two ledger commands above default to a dry run. The bridge's separate `verify` command can write records. Keep operational records and session output private.
