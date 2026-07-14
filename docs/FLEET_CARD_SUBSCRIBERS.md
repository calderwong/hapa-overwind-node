# Fleet Card subscribers

The declared Card consumer fleet uses authenticated Overwind snapshot/delta identities. Every registered consumer has a durable cursor, freshness SLO, explicit fallback policy, and a rebuildable local projection or cache. These projections never acquire source authorship.

| Subscriber | Role | Freshness SLO | Mode |
|---|---|---:|---|
| `hapa-lance-node` | Vector/columnar Card projection | 60s | Native Lance current, event, relationship, embedding, and checkpoint datasets |
| `hapa-anvil-node` | Forge input | 60s | Local append-only SQLite projection |
| `hapa-lore-node` | Lore Card view | 120s | Local append-only SQLite projection |
| `hapa-second-brain` | Card memory view | 120s | Local append-only SQLite projection |
| `hapa-worldbuilding-wiki` | Wiki Card view | 300s | Local append-only SQLite projection |
| `hapa-node-space` | Spatial Card browser | 60s | Direct Overwind API with rebuildable cache |
| `hapa-agent-tools` | Agent Card tools | 60s | Direct Overwind API with rebuildable cache |

Dev Proto/Atlas, Avatar Builder, and `.hapaCatalog` have application-owned subscriber implementations documented in their owning repositories. Redis and Elasticsearch are registered Overwind serving projections.

Fleet SQLite projections live under `~/.hapa-overwind/fleet-subscribers/`. They retain `card_events` append-only and reconstruct `card_heads` from the global event order. Lance uses the reserved `hapa_card_*` datasets and rejects generic overwrite/delete; only its explicit authenticated rebuild may replace those projection datasets.

## Promise-scope exceptions

- Legacy Avatar Builder NDJSON subscriber files are retired migration evidence.
- Generic app-local JSON bootstrap caches are unsupported as truth. They may only be clearly labeled bounded offline projections.
- Unknown or unregistered agents are outside the replication promise until they register an identity and durable checkpoint.
- Source owners remain writers. Subscriber rebuilds never confer mutation authority or canon ownership.

Run `python3 scripts/rebuild_fleet_subscribers.py` to rebuild declared generic projections and `python3 scripts/test_fleet_subscriber_cutover.py` to verify count, cursor, event-history, and canonical head-digest parity.
