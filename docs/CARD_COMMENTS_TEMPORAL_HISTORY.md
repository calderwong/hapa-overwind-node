# Card comments and temporal history

Comments and replies are immutable ledger events. `POST /v1/cards/{card_id}/comments` accepts `append`, `edit`, `moderate`, and `react` operations and routes each through the same expected-revision, attributed-origin, idempotent mutation transaction used by other Card writes.

An edit is a `card.comment.superseded` event naming the latest content event; it never changes the original comment row. Moderation actions (`hide`, `redact`, `restore`) and reaction add/remove actions are also events. The materialized comment view hides bodies in hidden/redacted states while the authenticated event history preserves the attributable chain. Replies must target a comment on the same Card, and stale supersession targets fail deterministically.

`GET /v1/cards/{card_id}/comments` returns the materialized thread at a fixed watermark. `GET .../history` and `GET .../revisions` return stable cursor-paginated ledger events with actor, origin, causation, visibility, revision, and digest. `GET .../as-of?event_id=...` or `?at=...` reconstructs Card content, lifecycle state, comments, redaction, and reactions at that boundary.

Every temporal response includes history length and a digest derived from the ordered immutable event-digest chain. Projection rebuild and subscriber resync cannot shorten or rewrite that chain. The OpenAPI surface is in `schema/hapa-card-comments-history.openapi.json`; `python3 scripts/test_card_comments_history.py` runs the disposable temporal and append-only acceptance suite.
