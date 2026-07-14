# Native Runtime Install

Status: installed and running via Homebrew on 2026-06-13.

## Services

| Service | Install | Service label | URL / DSN | Data | Logs |
|---|---|---|---|---|---|
| Postgres 16 | `brew install postgresql@16` | `homebrew.mxcl.postgresql@16` | `postgresql://127.0.0.1:5432/hapa_overwind` | `/opt/homebrew/var/postgresql@16` | Homebrew service logs |
| Redis 8.8 | `brew install redis` | `homebrew.mxcl.redis` | `redis://127.0.0.1:6379/0` | `/opt/homebrew/var/db/redis` | `/opt/homebrew/var/log/redis.log` if enabled |
| Elasticsearch 7.17.4 | `brew tap elastic/tap && brew install elastic/tap/elasticsearch-full` | `homebrew.mxcl.elasticsearch-full` | `http://127.0.0.1:9200` | `/opt/homebrew/var/lib/elasticsearch/` | `/opt/homebrew/var/log/elasticsearch/` and `/opt/homebrew/var/log/elasticsearch.log` |
| OpenJDK 17 | `brew install openjdk@17` | n/a | used by Elasticsearch | `/opt/homebrew/opt/openjdk@17` | n/a |

## Start / stop

```bash
brew services start postgresql@16
brew services start redis
brew services start elastic/tap/elasticsearch-full

brew services list | egrep 'postgresql@16|redis|elasticsearch'
```

## Local profile choices

- Postgres database: `hapa_overwind`.
- Postgres schema applied from `schema/postgres.sql`.
- Redis maxmemory: `17179869184` bytes (16 GiB), policy `allkeys-lru`.
- Elasticsearch bound to loopback, single-node, port `9200`.
- Elasticsearch ML disabled (`xpack.ml.enabled: false`) because the Homebrew 7.17.4 ML native code fails on this macOS/Apple Silicon runtime.
- Elasticsearch uses Homebrew OpenJDK 17 via LaunchAgent `EnvironmentVariables`; the bundled JDK was x86_64 and killed on this machine.
- Elasticsearch heap: `-Xms1g -Xmx1g` for conservative MVP.

## Verification

```bash
/opt/homebrew/opt/postgresql@16/bin/pg_isready -h 127.0.0.1 -p 5432 -d hapa_overwind
redis-cli ping
curl -fsS http://127.0.0.1:9200
cd /Users/calderwong/Desktop/hapa-overwind-node && python3 -m hapa_overwind smoke
```

Latest smoke after install: Postgres, Elasticsearch, and Redis all report `ok: true` through Overwind service status checks.

Native subscriber bootstrap:

```bash
cd /Users/calderwong/Desktop/hapa-overwind-node
python3 -m hapa_overwind native-sync
```

Native sync writes:

- Postgres `hapa_second_brain_*`: typed Second Brain thread, turn, card, result-link, wisdom-card, content item, content chunk, wiki article, and mirror-run rows.
- Postgres `hapa_second_brain_mirror_runs`: turn mirror telemetry with source counts, inserted/updated/deleted/unchanged changes, run duration, source lag, latest source timestamp, status, and failed-row evidence. The turn mirror treats Second Brain as the full source set and explicitly deletes stale turn mirror rows that disappear upstream.
- Elasticsearch `hapa_entities_v1`: compact entity docs for all projected sources.
- Elasticsearch `hapa_media_v1`: media asset docs.
- Elasticsearch `hapa_turns_v1`: compact Second Brain Hapa thread, turn, card, and wisdom-card docs.
- Elasticsearch `hapa_second_brain_content_v1`: compact Second Brain content item, content chunk, and wiki article docs.
- Redis `overwind:entity:*`: compact entity keys.
- Redis `overwind:turn:*`, `overwind:turn-card:*`, `overwind:thread:*`, and `overwind:wisdom-card:*`: hot keys for Hapa Turns mirror records.
- Redis seeded demo attach packs for `blue`, `red`, and `reaper`.
- Query checks:
  - `http://127.0.0.1:9200/hapa_entities_v1/_count?q=Blue`
  - `http://127.0.0.1:9200/hapa_turns_v1/_search?q=Overwind`
  - `http://127.0.0.1:9200/hapa_second_brain_content_v1/_search?q=Hapa%20Protocol`

Latest turn mirror evidence:

```bash
/opt/homebrew/bin/psql -h 127.0.0.1 -d hapa_overwind -X -A -t -c "SELECT json_build_object('run_id',run_id,'status',status,'counts',counts_json,'changes',change_counts_json,'duration_seconds',duration_seconds,'source_lag_seconds',source_lag_seconds,'latest_source_at',latest_source_at,'failed_rows',failed_rows_json)::text FROM hapa_second_brain_mirror_runs ORDER BY started_at DESC LIMIT 1;"
```

## Caveat

The services are installed and healthy, and native Elasticsearch/Redis bootstrap is working. `native-sync` writes the typed Second Brain Hapa Turns and content corpus mirrors into Postgres, then indexes/caches the projection through Elasticsearch and Redis. Universal Card ingress, acknowledgement, append-only Postgres history, Redis serving/streams, and Elasticsearch search are released. Separate generic non-Card entity/media write-through and continuous generic Postgres outbox subscribers remain pending. The Hapa Turns and content mirrors intentionally store compact summaries/excerpts in Overwind; full raw AI chat responses and full private source text remain in Second Brain.
