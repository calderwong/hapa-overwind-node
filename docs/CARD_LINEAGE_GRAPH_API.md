# Card relationship and lineage graph

Relationship changes use `POST /v1/cards/{source_card_id}/relationships` and append `card.relationship.appended` events. Add and tombstone operations advance the source Card revision and return the normal durable event, receipt, and Overwind watermark acknowledgement. The ledger rejects missing source/target Cards, relationship-ID collisions, repeated tombstones, and `parent_of` cycles.

`GET /v1/cards/{card_id}/lineage` reconstructs the graph from relationship events at a fixed ledger boundary. It returns sorted direct parents and children, transitive ancestors and descendants, roots, relationship records, and the Card’s causal event lineage with actors, origins, causation IDs, revisions, and event digests. `event_id` or `at` selects a historical boundary; `include_inactive=true` includes currently tombstoned edges and their terminal event.

The graph projection is rebuildable. Historical relationship events are immutable, so a removed edge is active in an as-of read before its tombstone and inactive—but still attributable—in current history. The OpenAPI surface is `schema/hapa-card-lineage.openapi.json`; run `python3 scripts/test_card_lineage_api.py` for multi-generation traversal, dangling/cycle rejection, historical edge, causal lineage, and rebuild fixtures.
