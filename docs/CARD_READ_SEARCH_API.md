# Authoritative Card read, search, sort, and facets

Overwind is the subscriber source of truth for Card reads. Authenticated clients use `GET /v1/cards/{card_id}`, `GET /v1/cards`, and `GET /v1/cards/search`; they do not silently read an app-local database.

The point-read response contains both `card`, the optimized Redis/Postgres read document, and `envelope`, the complete canonical `hapa.card.envelope.v1`. Subscriber applications hydrate authoritative content from `envelope.content.authoritative`; any app-local media store is a named projection, never an alternate Card head.

Single-Card reads validate the Redis hot-head digest against the immutable Postgres head and hydrate the full Card from Postgres. A missing or stale Redis entry produces an explicit `postgres` authoritative fallback. List and search reads use the `hapa_cards_current` Elasticsearch alias only when its maximum ledger position is current with the Postgres origin watermark. An unavailable or stale index produces an explicit Postgres fallback and a machine-readable degraded reason.

Every response identifies the serving backend, consistency state, origin and projection watermarks, and an as-of time or ledger watermark. Every returned Card includes its stable Card ID and revision.

Search supports full text, ID, type, origin/source, owner, actor, status, tag, updated-time, direct-parent, and ancestor filters. Sorts can combine updated time, title, revision, ledger position, Card ID, source, type, and status. Card ID is always appended as the deterministic tie-breaker. Facets are calculated across the whole filtered result set, not merely the current page.

Pagination cursors bind the normalized query to a fixed ledger watermark and Elasticsearch `search_after` values. New writes after that watermark cannot enter later pages. Cursors cannot be replayed against a changed query. The v1 OpenAPI contract is in `schema/hapa-card-reads.openapi.json`.

Run `python3 scripts/test_card_reads.py` for pagination, multi-sort, facets, Redis miss, Elasticsearch outage, stale-projection, query-bound cursor, and lineage-filter acceptance fixtures.
