-- amp-111: durable mirror-run registry for the agent-memory mirror edge.
-- Same shape as hapa_second_brain_mirror_runs so freshness telemetry (amp-113)
-- can query both edges uniformly.
CREATE TABLE IF NOT EXISTS hapa_agent_memory_mirror_runs (
    run_id text PRIMARY KEY,
    db_path text NOT NULL DEFAULT '',
    source_hash text NOT NULL DEFAULT '',
    status text NOT NULL DEFAULT 'running',
    started_at text NOT NULL,
    finished_at text,
    duration_seconds double precision,
    latest_source_at text,
    source_lag_seconds double precision,
    counts_json text NOT NULL DEFAULT '{}',
    error_json text NOT NULL DEFAULT '{}'
);
CREATE INDEX IF NOT EXISTS idx_agent_memory_mirror_runs_status
    ON hapa_agent_memory_mirror_runs (status, finished_at DESC);
