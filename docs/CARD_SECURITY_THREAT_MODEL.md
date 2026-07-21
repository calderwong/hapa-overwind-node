# Universal Card security threat model

Overwind is loopback-first and deny-by-default. `/health` and `/ready` remain public; Card reads, subscriptions, writes, comments, relationships, repairs, and agent tools require a valid bearer identity. An empty server token no longer disables authentication.

## Identity and authorization matrix

| Credential | Read | Write | Subscribe | Private | Admin | Origin / actor rule |
|---|---:|---:|---:|---:|---:|---|
| Local operator relay | Yes | Yes | Yes | Explicit header | Explicit header | Trusted local multi-origin relay; every requested origin and event actor remains ledger-attributed |
| Producer node | Yes | Yes | Yes | Only if granted | No | `origin.node` must be in the token's immutable origin claims; actor must match its actor claims |
| Agent tool | Yes | Yes | Yes | No | No | Exact agent origin and actor identity |
| Unknown, missing, or invalid token | No | No | No | No | No | Rejected with 401 |

Node token files are mode `0600` under `~/.hapa-overwind/identities/`. `card-identities.json` stores only SHA-256 token digests and scoped claims. The shared local operator token remains a deliberate trusted relay for migrations and repairs; node applications prefer their own scoped token.

The local Hapa Dev Proto operator workbench carries `read_all_cards` so its Card Library can inspect every acknowledged Card, including private local records, without receiving relay or cross-origin write authority. Search authorization is applied inside Elasticsearch/Postgres queries before totals, facets, and cursors are calculated; post-page filtering remains defense in depth only.

## Threats and controls

- **Origin or actor impersonation:** authenticated token claims are intersected with `X-Hapa-Origin-Node`; actor claims are checked before ingress. The ledger still validates the event origin, sequence, expected revision, actor type, and digests.
- **Replay:** same-key/same-content retries return `idempotent_duplicate`; changed-content key reuse is a 409 security conflict. Origin sequence gaps/reorders are quarantined.
- **Unauthorized private reads:** `private` and `node` Cards are denied unless claims match. Filtered search does not disclose hidden counts. Operator search documents contain only `[private Card]`, empty summary/tags, and a redacted provenance marker.
- **Projection leakage:** private Elasticsearch documents, Postgres fallback search documents, Lance current/events, and fleet cache payloads are redacted. Redis hot heads contain identifiers/digests only. Runtime projection files are `0600`; dataset directories are not group/world accessible.
- **Oversized or abusive requests:** Card HTTP bodies are capped at 2 MiB by default and identities are rate-limited per client address. Limits are configurable but cannot be disabled below safe floors.
- **Remote publication:** the service binds `127.0.0.1` by default. Remote exposure remains outside the supported promise and requires a separate network/TLS review.
- **Redaction chronology:** comment moderation uses append-only hide/redact/restore events. Card-level removal uses an attributed revised envelope containing redaction markers; immutable prior history remains accessible only inside the authorized Postgres boundary.

## Publication boundary

Public/exportable search and metrics surfaces must not contain raw local paths, `file://` references, secrets, private Card bodies, prompts, notes, or source blobs. The full smoke checks metrics and Card publication candidates. Redis, Elasticsearch, Lance, fleet caches, and clients are separately inspected in `scripts/test_card_security.py`.
