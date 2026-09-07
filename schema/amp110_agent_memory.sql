-- amp-110: agent memory mirror tables (SB SQLite -> Overwind Postgres)
-- Join key convention: agent:<normalized-name> links Hermes, SB, Avatar Builder.
-- Column shapes mirror the SB SQLite origin exactly.

CREATE TABLE IF NOT EXISTS hapa_agent_profiles (
  agent_id TEXT PRIMARY KEY,
  label TEXT NOT NULL,
  label_norm TEXT NOT NULL,
  agent_kind TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'active',
  owner_actor_id TEXT NOT NULL DEFAULT '',
  actor_id TEXT NOT NULL DEFAULT '',
  primary_harness_id TEXT NOT NULL DEFAULT '',
  provider TEXT NOT NULL DEFAULT '',
  model_profile TEXT NOT NULL DEFAULT '',
  description TEXT NOT NULL DEFAULT '',
  role_summary TEXT NOT NULL DEFAULT '',
  memory_policy_json TEXT NOT NULL DEFAULT '',
  capabilities_json TEXT NOT NULL DEFAULT '',
  skill_refs_json TEXT NOT NULL DEFAULT '',
  config_refs_json TEXT NOT NULL DEFAULT '',
  profile_links_json TEXT NOT NULL DEFAULT '',
  evidence_json TEXT NOT NULL DEFAULT '',
  score DOUBLE PRECISION NOT NULL DEFAULT 0,
  local_skill_count INTEGER NOT NULL DEFAULT 0,
  master_skill_count INTEGER NOT NULL DEFAULT 0,
  harness_count INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_hapa_agent_profiles_kind ON hapa_agent_profiles(agent_kind, status, score DESC);
CREATE INDEX IF NOT EXISTS idx_hapa_agent_profiles_label ON hapa_agent_profiles(label_norm);

CREATE TABLE IF NOT EXISTS hapa_agent_runs (
  run_id TEXT PRIMARY KEY,
  agent_name TEXT NOT NULL,
  task TEXT NOT NULL,
  status TEXT NOT NULL,
  started_at TEXT NOT NULL,
  finished_at TEXT NOT NULL DEFAULT '',
  metadata_json TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_hapa_agent_runs_agent ON hapa_agent_runs(agent_name, started_at DESC);

CREATE TABLE IF NOT EXISTS hapa_information_actors (
  actor_id TEXT PRIMARY KEY,
  display_name TEXT NOT NULL,
  display_norm TEXT NOT NULL,
  actor_type TEXT NOT NULL,
  owner_actor_id TEXT NOT NULL DEFAULT '',
  aliases_json TEXT NOT NULL DEFAULT '',
  description TEXT NOT NULL DEFAULT '',
  metadata_json TEXT NOT NULL DEFAULT '',
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_hapa_info_actors_type ON hapa_information_actors(actor_type, display_norm);

CREATE TABLE IF NOT EXISTS hapa_actor_memory_states (
  memory_id TEXT PRIMARY KEY,
  actor_id TEXT NOT NULL,
  target_type TEXT NOT NULL,
  target_id TEXT NOT NULL,
  encountered_at TEXT NOT NULL DEFAULT '',
  last_seen_at TEXT NOT NULL DEFAULT '',
  memory_state TEXT NOT NULL DEFAULT 'active',
  residency TEXT NOT NULL DEFAULT 'unknown',
  consumed_via TEXT NOT NULL DEFAULT '',
  run_id TEXT NOT NULL DEFAULT '',
  confidence DOUBLE PRECISION NOT NULL DEFAULT 0.65,
  notes TEXT NOT NULL DEFAULT '',
  metadata_json TEXT NOT NULL DEFAULT '',
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_hapa_actor_mem_actor ON hapa_actor_memory_states(actor_id, memory_state, last_seen_at DESC);
CREATE INDEX IF NOT EXISTS idx_hapa_actor_mem_target ON hapa_actor_memory_states(target_type, target_id, memory_state);

CREATE TABLE IF NOT EXISTS hapa_calder_twin_memory_events (
  event_id TEXT PRIMARY KEY,
  partition_id TEXT NOT NULL,
  agent_id TEXT NOT NULL,
  thread_id TEXT NOT NULL DEFAULT '',
  message_id TEXT NOT NULL DEFAULT '',
  event_type TEXT NOT NULL,
  memory_type TEXT NOT NULL,
  title TEXT NOT NULL,
  body_md TEXT NOT NULL,
  tags_json TEXT NOT NULL DEFAULT '',
  source_refs_json TEXT NOT NULL DEFAULT '',
  confidence DOUBLE PRECISION NOT NULL DEFAULT 0.7,
  truth_status TEXT NOT NULL DEFAULT 'verified_runtime',
  privacy TEXT NOT NULL DEFAULT 'local-private',
  created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_hapa_twin_events_agent ON hapa_calder_twin_memory_events(agent_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_hapa_twin_events_type ON hapa_calder_twin_memory_events(memory_type, created_at DESC);
