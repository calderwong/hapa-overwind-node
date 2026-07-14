# Publication Boundary

`hapa-overwind-node` may publish source code, docs, schemas, fixtures with synthetic IDs, and smoke reports that do not contain secrets or private media bytes.

Do not publish or commit:

- `.node_token`, `.env`, bearer tokens, passwords, API keys, private keys.
- Postgres data dirs, Redis dumps, Elasticsearch data dirs.
- Local projection/runtime stores under `~/.hapa-overwind` or `.data/`.
- Source app SQLite DBs unless explicitly intended as public fixtures.
- Heavy/generated media copied from Avatar Builder, Music Viz, Song Registry, or Hapa assets.
- Raw private transcripts or private user files.

Allowed pointers:

- Local absolute paths may appear in operator docs and smoke evidence for local-first Hapa operation.
- Public projection/search/cache records for mirrored Second Brain turns and content should redact local filesystem paths and `file:///` URIs to `[local-path]` or `[local-file-ref]`.
- Projection records may include stable source IDs, local row IDs, source systems, and provenance refs, but not raw private transcript bodies or copied media payloads.

Productivity metrics boundary:

- Metric catalog, query, summary, freshness, and JSON/CSV export surfaces are aggregate publication bundles. They redact local filesystem paths and never include raw turn bodies.
- `GET /v1/metrics/sources` returns stable source IDs, adapter identity, privacy level, freshness, and watermark counts, but replaces `source_ref` with `[private-source-ref]` by default.
- Private source references require all three conditions: a configured `HAPA_OVERWIND_TOKEN`, a valid bearer token, and `X-Hapa-Private-Access: true`, plus `include_private_refs=true` on the source request.
- Dashboard, agent, and app integrations should use the aggregate default. Private source references are for local operator diagnosis only and must not be persisted into browser caches, public reports, Cards, or static exports.

Security defaults:

- Bind to `127.0.0.1` unless human explicitly approves otherwise.
- `/health`, `/ready`, and sanitized aggregate metrics GET surfaces are readable
  only from loopback so the static local dashboard can operate without storing a
  bearer token. Mutations, private source references, service/admin diagnostics,
  and non-metrics APIs require bearer auth when configured.
- Cache/search layers must be treated as rebuildable subscribers, not canon.
- `python3 -m hapa_overwind smoke` includes `publication_boundary` and `metrics_publication_boundary` checks. Together they probe projection/search candidates and every metrics publication surface for raw `/Users/`, `/var/folders/`, `/private/var/`, and `file:///` leaks.
