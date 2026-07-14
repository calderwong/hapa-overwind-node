# Universal Hapa Card Elasticsearch Index

Elasticsearch is Overwind's rebuildable Card search subscriber. Only committed Postgres outbox delivery triggers incremental indexing. Documents are assembled from the authoritative Postgres Card head, comments, and active relationships, so retries and partial event payloads cannot produce partial search records.

The `hapa_cards_v1` template maps exact identity/source/owner/actor/status/tag fields, analyzed title and summary, dates, revision and ledger watermark, event digest, tombstone state, comment count, direct parent/child IDs, recursive ancestor IDs, and provenance. Incremental writes use the head ledger position as an external version and cannot regress.

Full rebuild creates a new versioned index, indexes every Postgres head, refreshes it, and atomically swaps the stable `hapa_cards_current` alias. Old indexes can then be retired. This removes stale documents without destructive edits to Card history.

Queries support full text, exact filters, ancestor filters, stable `search_after` pagination ordered by `updated_at` then `card_id`, and whole-result facets for status, source, Card type, and tags. Drift is measured by comparing Card ID, revision, digest, and tombstone state against Postgres; repair is a versioned rebuild and alias swap.
