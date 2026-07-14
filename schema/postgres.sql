-- Hapa Overwind initial Postgres schema
-- App-local SQLite/JSON stores remain writers/source truth. This schema is a rebuildable over-layer.

CREATE TABLE IF NOT EXISTS hapa_sources (
  id TEXT PRIMARY KEY,
  node TEXT NOT NULL,
  source_type TEXT NOT NULL,
  path TEXT NOT NULL,
  adapter_version TEXT NOT NULL,
  source_hash TEXT,
  last_seen_at TIMESTAMPTZ,
  sync_state JSONB NOT NULL DEFAULT '{}'::jsonb
);

CREATE TABLE IF NOT EXISTS hapa_entities (
  id TEXT PRIMARY KEY,
  entity_type TEXT NOT NULL,
  source_id TEXT NOT NULL REFERENCES hapa_sources(id),
  source_local_id TEXT NOT NULL,
  title TEXT NOT NULL DEFAULT '',
  summary TEXT NOT NULL DEFAULT '',
  provenance JSONB NOT NULL DEFAULT '{}'::jsonb,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  UNIQUE (source_id, source_local_id, entity_type)
);

CREATE INDEX IF NOT EXISTS idx_hapa_entities_type ON hapa_entities(entity_type);
CREATE INDEX IF NOT EXISTS idx_hapa_entities_title ON hapa_entities USING gin(to_tsvector('english', title || ' ' || summary));

CREATE TABLE IF NOT EXISTS hapa_entity_versions (
  id BIGSERIAL PRIMARY KEY,
  entity_id TEXT NOT NULL REFERENCES hapa_entities(id) ON DELETE CASCADE,
  source_hash TEXT NOT NULL,
  observed_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  sync_run_id TEXT NOT NULL,
  snapshot JSONB NOT NULL,
  UNIQUE (entity_id, source_hash)
);

CREATE TABLE IF NOT EXISTS hapa_edges (
  id TEXT PRIMARY KEY,
  edge_type TEXT NOT NULL,
  from_entity_id TEXT NOT NULL REFERENCES hapa_entities(id) ON DELETE CASCADE,
  to_entity_id TEXT NOT NULL REFERENCES hapa_entities(id) ON DELETE CASCADE,
  confidence TEXT NOT NULL DEFAULT 'verified',
  provenance JSONB NOT NULL DEFAULT '{}'::jsonb,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  UNIQUE (edge_type, from_entity_id, to_entity_id)
);

CREATE INDEX IF NOT EXISTS idx_hapa_edges_from ON hapa_edges(from_entity_id);
CREATE INDEX IF NOT EXISTS idx_hapa_edges_to ON hapa_edges(to_entity_id);
CREATE INDEX IF NOT EXISTS idx_hapa_edges_type ON hapa_edges(edge_type);

CREATE TABLE IF NOT EXISTS hapa_second_brain_mirror_runs (
  run_id TEXT PRIMARY KEY,
  source_db_path TEXT NOT NULL,
  source_hash TEXT,
  counts_json JSONB NOT NULL DEFAULT '{}'::jsonb,
  change_counts_json JSONB NOT NULL DEFAULT '{}'::jsonb,
  failed_rows_json JSONB NOT NULL DEFAULT '[]'::jsonb,
  status TEXT NOT NULL DEFAULT 'completed',
  duration_seconds DOUBLE PRECISION,
  source_lag_seconds DOUBLE PRECISION,
  latest_source_at TIMESTAMPTZ,
  started_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  finished_at TIMESTAMPTZ
);

ALTER TABLE hapa_second_brain_mirror_runs
  ADD COLUMN IF NOT EXISTS change_counts_json JSONB NOT NULL DEFAULT '{}'::jsonb;
ALTER TABLE hapa_second_brain_mirror_runs
  ADD COLUMN IF NOT EXISTS failed_rows_json JSONB NOT NULL DEFAULT '[]'::jsonb;
ALTER TABLE hapa_second_brain_mirror_runs
  ADD COLUMN IF NOT EXISTS duration_seconds DOUBLE PRECISION;
ALTER TABLE hapa_second_brain_mirror_runs
  ADD COLUMN IF NOT EXISTS source_lag_seconds DOUBLE PRECISION;
ALTER TABLE hapa_second_brain_mirror_runs
  ADD COLUMN IF NOT EXISTS latest_source_at TIMESTAMPTZ;

CREATE TABLE IF NOT EXISTS hapa_second_brain_threads (
  thread_id TEXT PRIMARY KEY,
  platform TEXT NOT NULL,
  external_thread_id TEXT,
  source_id TEXT,
  title TEXT NOT NULL DEFAULT '',
  model_display TEXT,
  source_path TEXT,
  source_link TEXT,
  message_count INTEGER NOT NULL DEFAULT 0,
  turn_count INTEGER NOT NULL DEFAULT 0,
  metadata_json JSONB NOT NULL DEFAULT '{}'::jsonb,
  source_created_at TIMESTAMPTZ,
  source_updated_at TIMESTAMPTZ,
  mirrored_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_hapa_second_brain_threads_platform ON hapa_second_brain_threads(platform, source_updated_at DESC);
CREATE INDEX IF NOT EXISTS idx_hapa_second_brain_threads_search ON hapa_second_brain_threads USING gin(to_tsvector('english', title || ' ' || COALESCE(model_display, '')));

CREATE TABLE IF NOT EXISTS hapa_second_brain_turns (
  turn_id TEXT PRIMARY KEY,
  thread_id TEXT NOT NULL REFERENCES hapa_second_brain_threads(thread_id) ON DELETE CASCADE,
  platform TEXT NOT NULL,
  turn_index INTEGER NOT NULL,
  previous_turn_id TEXT,
  next_turn_id TEXT,
  model_slug TEXT,
  objective TEXT,
  turn_type TEXT,
  user_prompt_excerpt TEXT,
  response_summary TEXT,
  response_excerpt TEXT,
  full_response_ref TEXT,
  decision_summary TEXT,
  work_summary TEXT,
  reusable_insight TEXT,
  skill_signal TEXT,
  topic_labels_json JSONB NOT NULL DEFAULT '[]'::jsonb,
  knowledge_labels_json JSONB NOT NULL DEFAULT '[]'::jsonb,
  top_learning_links_json JSONB NOT NULL DEFAULT '[]'::jsonb,
  learning_link_count INTEGER NOT NULL DEFAULT 0,
  hapa_relevance_score DOUBLE PRECISION NOT NULL DEFAULT 0,
  metadata_json JSONB NOT NULL DEFAULT '{}'::jsonb,
  source_started_at TIMESTAMPTZ,
  source_completed_at TIMESTAMPTZ,
  source_updated_at TIMESTAMPTZ,
  mirrored_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_hapa_second_brain_turns_thread ON hapa_second_brain_turns(thread_id, turn_index);
CREATE INDEX IF NOT EXISTS idx_hapa_second_brain_turns_platform_type ON hapa_second_brain_turns(platform, turn_type);
CREATE INDEX IF NOT EXISTS idx_hapa_second_brain_turns_score ON hapa_second_brain_turns(hapa_relevance_score DESC);
CREATE INDEX IF NOT EXISTS idx_hapa_second_brain_turns_search ON hapa_second_brain_turns USING gin(to_tsvector('english',
  COALESCE(objective, '') || ' ' ||
  COALESCE(response_summary, '') || ' ' ||
  COALESCE(response_excerpt, '') || ' ' ||
  COALESCE(reusable_insight, '') || ' ' ||
  COALESCE(skill_signal, '')
));

CREATE TABLE IF NOT EXISTS hapa_second_brain_turn_cards (
  card_id TEXT PRIMARY KEY,
  turn_id TEXT NOT NULL REFERENCES hapa_second_brain_turns(turn_id) ON DELETE CASCADE,
  title TEXT NOT NULL,
  card_type TEXT NOT NULL,
  card_order INTEGER NOT NULL DEFAULT 0,
  image_prompt TEXT NOT NULL DEFAULT '',
  prompt_style TEXT,
  tags_json JSONB NOT NULL DEFAULT '[]'::jsonb,
  source_ref TEXT,
  metadata_json JSONB NOT NULL DEFAULT '{}'::jsonb,
  source_updated_at TIMESTAMPTZ,
  mirrored_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_hapa_second_brain_turn_cards_turn ON hapa_second_brain_turn_cards(turn_id);
CREATE INDEX IF NOT EXISTS idx_hapa_second_brain_turn_cards_type ON hapa_second_brain_turn_cards(card_type);
CREATE INDEX IF NOT EXISTS idx_hapa_second_brain_turn_cards_search ON hapa_second_brain_turn_cards USING gin(to_tsvector('english', title || ' ' || image_prompt));

CREATE TABLE IF NOT EXISTS hapa_second_brain_turn_result_links (
  link_id TEXT PRIMARY KEY,
  turn_id TEXT NOT NULL REFERENCES hapa_second_brain_turns(turn_id) ON DELETE CASCADE,
  result_type TEXT NOT NULL,
  result_id TEXT NOT NULL,
  result_title TEXT,
  relation_type TEXT NOT NULL,
  score DOUBLE PRECISION NOT NULL DEFAULT 0,
  match_terms_json JSONB NOT NULL DEFAULT '[]'::jsonb,
  evidence_text TEXT,
  metadata_json JSONB NOT NULL DEFAULT '{}'::jsonb,
  source_created_at TIMESTAMPTZ,
  mirrored_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_hapa_second_brain_turn_result_links_turn ON hapa_second_brain_turn_result_links(turn_id);
CREATE INDEX IF NOT EXISTS idx_hapa_second_brain_turn_result_links_result ON hapa_second_brain_turn_result_links(result_type, result_id);

CREATE TABLE IF NOT EXISTS hapa_second_brain_wisdom_cards (
  wisdom_card_id TEXT PRIMARY KEY,
  title TEXT NOT NULL,
  card_type TEXT NOT NULL,
  teaching_summary TEXT NOT NULL,
  principle TEXT,
  why_it_matters TEXT,
  prompt_text TEXT,
  source_turn_ids_json JSONB NOT NULL DEFAULT '[]'::jsonb,
  learning_link_ids_json JSONB NOT NULL DEFAULT '[]'::jsonb,
  result_link_ids_json JSONB NOT NULL DEFAULT '[]'::jsonb,
  tags_json JSONB NOT NULL DEFAULT '[]'::jsonb,
  score DOUBLE PRECISION NOT NULL DEFAULT 0,
  source_updated_at TIMESTAMPTZ,
  mirrored_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_hapa_second_brain_wisdom_cards_score ON hapa_second_brain_wisdom_cards(score DESC);
CREATE INDEX IF NOT EXISTS idx_hapa_second_brain_wisdom_cards_search ON hapa_second_brain_wisdom_cards USING gin(to_tsvector('english',
  title || ' ' || teaching_summary || ' ' || COALESCE(principle, '') || ' ' || COALESCE(why_it_matters, '')
));

CREATE TABLE IF NOT EXISTS hapa_second_brain_content_items (
  item_id TEXT PRIMARY KEY,
  source_system TEXT NOT NULL,
  external_id TEXT,
  kind TEXT NOT NULL,
  medium TEXT NOT NULL,
  title TEXT NOT NULL DEFAULT '',
  creator_display TEXT,
  canonical_url TEXT,
  image_url TEXT,
  description TEXT,
  exposure_count INTEGER NOT NULL DEFAULT 0,
  personal_relevance DOUBLE PRECISION NOT NULL DEFAULT 0,
  source_confidence DOUBLE PRECISION NOT NULL DEFAULT 0,
  metadata_json JSONB NOT NULL DEFAULT '{}'::jsonb,
  source_updated_at TIMESTAMPTZ,
  mirrored_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_hapa_second_brain_content_items_source ON hapa_second_brain_content_items(source_system, medium, kind);
CREATE INDEX IF NOT EXISTS idx_hapa_second_brain_content_items_score ON hapa_second_brain_content_items(personal_relevance DESC, exposure_count DESC);
CREATE INDEX IF NOT EXISTS idx_hapa_second_brain_content_items_search ON hapa_second_brain_content_items USING gin(to_tsvector('english',
  title || ' ' || COALESCE(creator_display, '') || ' ' || COALESCE(description, '')
));

CREATE TABLE IF NOT EXISTS hapa_second_brain_content_chunks (
  chunk_id TEXT PRIMARY KEY,
  item_id TEXT NOT NULL REFERENCES hapa_second_brain_content_items(item_id) ON DELETE CASCADE,
  source_system TEXT NOT NULL,
  medium TEXT NOT NULL,
  kind TEXT NOT NULL,
  title TEXT NOT NULL DEFAULT '',
  creator_display TEXT,
  seq INTEGER NOT NULL DEFAULT 0,
  char_start INTEGER,
  char_end INTEGER,
  text_excerpt TEXT NOT NULL DEFAULT '',
  summary TEXT,
  personal_relevance DOUBLE PRECISION NOT NULL DEFAULT 0,
  source_updated_at TIMESTAMPTZ,
  mirrored_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_hapa_second_brain_content_chunks_item ON hapa_second_brain_content_chunks(item_id, seq);
CREATE INDEX IF NOT EXISTS idx_hapa_second_brain_content_chunks_source ON hapa_second_brain_content_chunks(source_system, medium, kind);
CREATE INDEX IF NOT EXISTS idx_hapa_second_brain_content_chunks_score ON hapa_second_brain_content_chunks(personal_relevance DESC);
CREATE INDEX IF NOT EXISTS idx_hapa_second_brain_content_chunks_search ON hapa_second_brain_content_chunks USING gin(to_tsvector('english',
  title || ' ' || COALESCE(creator_display, '') || ' ' || COALESCE(summary, '') || ' ' || text_excerpt
));

CREATE TABLE IF NOT EXISTS hapa_second_brain_wiki_articles (
  article_id TEXT PRIMARY KEY,
  slug TEXT NOT NULL UNIQUE,
  title TEXT NOT NULL DEFAULT '',
  article_type TEXT NOT NULL,
  summary TEXT,
  body_excerpt TEXT NOT NULL DEFAULT '',
  related_json JSONB NOT NULL DEFAULT '[]'::jsonb,
  source_updated_at TIMESTAMPTZ,
  mirrored_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_hapa_second_brain_wiki_articles_type ON hapa_second_brain_wiki_articles(article_type);
CREATE INDEX IF NOT EXISTS idx_hapa_second_brain_wiki_articles_search ON hapa_second_brain_wiki_articles USING gin(to_tsvector('english',
  title || ' ' || COALESCE(summary, '') || ' ' || body_excerpt
));

CREATE TABLE IF NOT EXISTS hapa_agent_archetypes (
  entity_id TEXT PRIMARY KEY REFERENCES hapa_entities(id) ON DELETE CASCADE,
  slug TEXT NOT NULL,
  label TEXT NOT NULL,
  lifecycle_phase TEXT NOT NULL,
  prompt_path TEXT,
  output_schema_path TEXT,
  contract_json JSONB NOT NULL DEFAULT '{}'::jsonb,
  observed_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  UNIQUE (slug)
);

CREATE INDEX IF NOT EXISTS idx_hapa_agent_archetypes_phase ON hapa_agent_archetypes(lifecycle_phase);

CREATE TABLE IF NOT EXISTS hapa_avatar_agent_outputs (
  id TEXT PRIMARY KEY,
  archetype_entity_id TEXT REFERENCES hapa_entities(id) ON DELETE SET NULL,
  avatar_name TEXT NOT NULL,
  output_kind TEXT NOT NULL,
  source_run_id TEXT,
  payload JSONB NOT NULL,
  provenance JSONB NOT NULL DEFAULT '{}'::jsonb,
  status TEXT NOT NULL DEFAULT 'active',
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_hapa_avatar_agent_outputs_avatar ON hapa_avatar_agent_outputs(avatar_name, output_kind, updated_at DESC);

CREATE TABLE IF NOT EXISTS hapa_media_assets (
  id TEXT PRIMARY KEY,
  entity_id TEXT REFERENCES hapa_entities(id) ON DELETE SET NULL,
  source_id TEXT NOT NULL REFERENCES hapa_sources(id),
  path TEXT NOT NULL,
  mime_type TEXT NOT NULL DEFAULT '',
  sha256 TEXT,
  byte_size BIGINT NOT NULL DEFAULT 0,
  width INTEGER,
  height INTEGER,
  duration_seconds DOUBLE PRECISION,
  thumbnail_path TEXT,
  provenance JSONB NOT NULL DEFAULT '{}'::jsonb,
  observed_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_hapa_media_entity ON hapa_media_assets(entity_id);
CREATE INDEX IF NOT EXISTS idx_hapa_media_sha ON hapa_media_assets(sha256);

CREATE TABLE IF NOT EXISTS hapa_outbox (
  id BIGSERIAL PRIMARY KEY,
  event_type TEXT NOT NULL,
  entity_id TEXT,
  edge_id TEXT,
  media_id TEXT,
  payload JSONB NOT NULL,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  delivered_elasticsearch_at TIMESTAMPTZ,
  delivered_redis_at TIMESTAMPTZ
);

CREATE INDEX IF NOT EXISTS idx_hapa_outbox_pending_es ON hapa_outbox(id) WHERE delivered_elasticsearch_at IS NULL;
CREATE INDEX IF NOT EXISTS idx_hapa_outbox_pending_redis ON hapa_outbox(id) WHERE delivered_redis_at IS NULL;

-- Productivity Metrics warehouse
-- These tables are the durable Overwind layer for the Hapa Productivity Metrics Dashboard.
-- Source ledgers/files remain canonical; static dashboard JSON/CSV exports are compatibility artifacts.

CREATE TABLE IF NOT EXISTS hapa_metric_sources (
  source_id TEXT PRIMARY KEY,
  source_system TEXT NOT NULL,
  source_type TEXT NOT NULL,
  source_ref TEXT NOT NULL,
  adapter_name TEXT NOT NULL,
  adapter_version TEXT NOT NULL DEFAULT 'v1',
  privacy_level TEXT NOT NULL DEFAULT 'private',
  source_hash TEXT,
  source_metadata_json JSONB NOT NULL DEFAULT '{}'::jsonb,
  last_seen_at TIMESTAMPTZ,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_hapa_metric_sources_system ON hapa_metric_sources(source_system, source_type);
CREATE INDEX IF NOT EXISTS idx_hapa_metric_sources_seen ON hapa_metric_sources(last_seen_at DESC);

CREATE TABLE IF NOT EXISTS hapa_metric_catalog (
  metric_id TEXT PRIMARY KEY,
  label TEXT NOT NULL,
  metric_group TEXT NOT NULL,
  persona_type TEXT NOT NULL,
  entity_type TEXT NOT NULL,
  unit TEXT NOT NULL,
  default_operation TEXT NOT NULL DEFAULT 'sum',
  chart_family TEXT NOT NULL DEFAULT 'time_series',
  owner TEXT NOT NULL DEFAULT 'hapa-overwind-node',
  description TEXT NOT NULL DEFAULT '',
  accent TEXT,
  active BOOLEAN NOT NULL DEFAULT true,
  definition_json JSONB NOT NULL DEFAULT '{}'::jsonb,
  source_policy_json JSONB NOT NULL DEFAULT '{}'::jsonb,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_hapa_metric_catalog_group ON hapa_metric_catalog(metric_group, active);
CREATE INDEX IF NOT EXISTS idx_hapa_metric_catalog_persona ON hapa_metric_catalog(persona_type, entity_type);
CREATE INDEX IF NOT EXISTS idx_hapa_metric_catalog_search ON hapa_metric_catalog USING gin(to_tsvector('english',
  metric_id || ' ' || label || ' ' || metric_group || ' ' || description
));

CREATE TABLE IF NOT EXISTS hapa_metric_definitions (
  definition_id TEXT PRIMARY KEY,
  metric_id TEXT NOT NULL REFERENCES hapa_metric_catalog(metric_id) ON DELETE CASCADE,
  version TEXT NOT NULL DEFAULT 'v1',
  operation TEXT NOT NULL,
  formula_text TEXT NOT NULL DEFAULT '',
  numerator_metric_id TEXT,
  denominator_metric_id TEXT,
  grain_strategy TEXT NOT NULL DEFAULT 'bucket_sum',
  cumulative_strategy TEXT NOT NULL DEFAULT 'running_total',
  index_base_strategy TEXT,
  confidence TEXT NOT NULL DEFAULT 'derived',
  definition_json JSONB NOT NULL DEFAULT '{}'::jsonb,
  active BOOLEAN NOT NULL DEFAULT true,
  effective_from DATE,
  effective_to DATE,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  UNIQUE (metric_id, version)
);

CREATE INDEX IF NOT EXISTS idx_hapa_metric_definitions_metric ON hapa_metric_definitions(metric_id, active);
CREATE INDEX IF NOT EXISTS idx_hapa_metric_definitions_operation ON hapa_metric_definitions(operation, grain_strategy);

CREATE TABLE IF NOT EXISTS hapa_metric_definition_cards (
  card_id TEXT PRIMARY KEY,
  metric_id TEXT NOT NULL REFERENCES hapa_metric_catalog(metric_id) ON DELETE CASCADE,
  card_type TEXT NOT NULL DEFAULT 'metric_definition',
  title TEXT NOT NULL,
  summary TEXT NOT NULL DEFAULT '',
  owner TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'active',
  version TEXT NOT NULL,
  unit TEXT NOT NULL,
  operation TEXT NOT NULL,
  chart_family TEXT NOT NULL,
  source_id TEXT REFERENCES hapa_metric_sources(source_id) ON DELETE SET NULL,
  confidence TEXT NOT NULL DEFAULT 'derived',
  content_json JSONB NOT NULL DEFAULT '{}'::jsonb,
  provenance_json JSONB NOT NULL DEFAULT '{}'::jsonb,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  UNIQUE (metric_id, version)
);

CREATE INDEX IF NOT EXISTS idx_hapa_metric_definition_cards_metric ON hapa_metric_definition_cards(metric_id, status);
CREATE INDEX IF NOT EXISTS idx_hapa_metric_definition_cards_source ON hapa_metric_definition_cards(source_id, status);
CREATE INDEX IF NOT EXISTS idx_hapa_metric_definition_cards_content ON hapa_metric_definition_cards USING gin(content_json);

CREATE TABLE IF NOT EXISTS hapa_metric_time_buckets (
  bucket_id TEXT PRIMARY KEY,
  grain TEXT NOT NULL CHECK (grain IN ('day', 'week', 'month', 'year', 'trailing')),
  bucket_start_date DATE NOT NULL,
  bucket_end_date DATE NOT NULL,
  period_day DATE,
  period_week DATE,
  period_month DATE,
  period_year INTEGER,
  trailing_unit TEXT,
  trailing_count INTEGER,
  label TEXT NOT NULL DEFAULT '',
  created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE UNIQUE INDEX IF NOT EXISTS idx_hapa_metric_time_buckets_unique
  ON hapa_metric_time_buckets(grain, bucket_start_date, bucket_end_date, COALESCE(trailing_unit, ''), COALESCE(trailing_count, 0));
CREATE INDEX IF NOT EXISTS idx_hapa_metric_time_buckets_range ON hapa_metric_time_buckets(grain, bucket_start_date, bucket_end_date);

CREATE TABLE IF NOT EXISTS hapa_metric_facts (
  fact_id TEXT PRIMARY KEY,
  metric_id TEXT NOT NULL REFERENCES hapa_metric_catalog(metric_id) ON DELETE CASCADE,
  bucket_id TEXT REFERENCES hapa_metric_time_buckets(bucket_id) ON DELETE SET NULL,
  observed_date DATE NOT NULL,
  bucket_grain TEXT NOT NULL CHECK (bucket_grain IN ('day', 'week', 'month', 'year', 'trailing')),
  period_day DATE,
  period_week DATE,
  period_month DATE,
  period_year INTEGER,
  persona_type TEXT NOT NULL,
  entity_type TEXT NOT NULL,
  entity_id TEXT,
  segment TEXT NOT NULL DEFAULT 'all',
  value NUMERIC NOT NULL DEFAULT 0,
  cumulative_value NUMERIC,
  unit TEXT NOT NULL,
  operation TEXT NOT NULL DEFAULT 'sum',
  source_id TEXT REFERENCES hapa_metric_sources(source_id) ON DELETE SET NULL,
  source_row_ref TEXT,
  confidence NUMERIC NOT NULL DEFAULT 1.0,
  notes TEXT NOT NULL DEFAULT '',
  metadata_json JSONB NOT NULL DEFAULT '{}'::jsonb,
  observed_at TIMESTAMPTZ,
  loaded_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_hapa_metric_facts_metric_date ON hapa_metric_facts(metric_id, bucket_grain, observed_date);
CREATE INDEX IF NOT EXISTS idx_hapa_metric_facts_persona_entity ON hapa_metric_facts(persona_type, entity_type, entity_id);
CREATE INDEX IF NOT EXISTS idx_hapa_metric_facts_segment ON hapa_metric_facts(metric_id, segment, observed_date);
CREATE INDEX IF NOT EXISTS idx_hapa_metric_facts_source ON hapa_metric_facts(source_id, loaded_at DESC);
CREATE INDEX IF NOT EXISTS idx_hapa_metric_facts_metadata ON hapa_metric_facts USING gin(metadata_json);

CREATE TABLE IF NOT EXISTS hapa_metric_watermarks (
  watermark_id TEXT PRIMARY KEY,
  source_id TEXT NOT NULL REFERENCES hapa_metric_sources(source_id) ON DELETE CASCADE,
  adapter_name TEXT NOT NULL,
  cursor_json JSONB NOT NULL DEFAULT '{}'::jsonb,
  last_attempted_at TIMESTAMPTZ,
  last_success_at TIMESTAMPTZ,
  latest_source_at TIMESTAMPTZ,
  rows_scanned BIGINT NOT NULL DEFAULT 0,
  rows_changed BIGINT NOT NULL DEFAULT 0,
  status TEXT NOT NULL DEFAULT 'pending',
  error_summary TEXT NOT NULL DEFAULT '',
  updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  UNIQUE (source_id, adapter_name)
);

CREATE INDEX IF NOT EXISTS idx_hapa_metric_watermarks_status ON hapa_metric_watermarks(status, updated_at DESC);
CREATE INDEX IF NOT EXISTS idx_hapa_metric_watermarks_success ON hapa_metric_watermarks(last_success_at DESC);

CREATE TABLE IF NOT EXISTS hapa_metric_freshness (
  freshness_id TEXT PRIMARY KEY,
  metric_id TEXT NOT NULL REFERENCES hapa_metric_catalog(metric_id) ON DELETE CASCADE,
  source_id TEXT REFERENCES hapa_metric_sources(source_id) ON DELETE SET NULL,
  last_value_at TIMESTAMPTZ,
  last_refresh_at TIMESTAMPTZ,
  lag_seconds DOUBLE PRECISION,
  completeness NUMERIC NOT NULL DEFAULT 1.0,
  divergence_flag BOOLEAN NOT NULL DEFAULT false,
  divergence_summary TEXT NOT NULL DEFAULT '',
  status TEXT NOT NULL DEFAULT 'unknown',
  evidence_json JSONB NOT NULL DEFAULT '{}'::jsonb,
  updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  UNIQUE (metric_id, source_id)
);

CREATE INDEX IF NOT EXISTS idx_hapa_metric_freshness_metric ON hapa_metric_freshness(metric_id, status);
CREATE INDEX IF NOT EXISTS idx_hapa_metric_freshness_stale ON hapa_metric_freshness(status, lag_seconds DESC);

CREATE TABLE IF NOT EXISTS hapa_metric_reconciliation_runs (
  run_id TEXT PRIMARY KEY,
  source_id TEXT NOT NULL REFERENCES hapa_metric_sources(source_id) ON DELETE CASCADE,
  source_count BIGINT NOT NULL DEFAULT 0,
  mirror_count BIGINT NOT NULL DEFAULT 0,
  matched_count BIGINT NOT NULL DEFAULT 0,
  missing_in_mirror_count BIGINT NOT NULL DEFAULT 0,
  extra_in_mirror_count BIGINT NOT NULL DEFAULT 0,
  divergent_count BIGINT NOT NULL DEFAULT 0,
  completeness NUMERIC NOT NULL DEFAULT 0,
  status TEXT NOT NULL,
  evidence_json JSONB NOT NULL DEFAULT '{}'::jsonb,
  started_at TIMESTAMPTZ NOT NULL,
  finished_at TIMESTAMPTZ NOT NULL,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_hapa_metric_reconciliation_source
  ON hapa_metric_reconciliation_runs(source_id, finished_at DESC);
CREATE INDEX IF NOT EXISTS idx_hapa_metric_reconciliation_status
  ON hapa_metric_reconciliation_runs(status, finished_at DESC);

CREATE TABLE IF NOT EXISTS hapa_metric_file_roots (
  root_id TEXT PRIMARY KEY,
  source_id TEXT NOT NULL REFERENCES hapa_metric_sources(source_id) ON DELETE CASCADE,
  root_label TEXT NOT NULL,
  root_path TEXT NOT NULL,
  root_scope TEXT NOT NULL,
  discovery_method TEXT NOT NULL,
  exclude_names_json JSONB NOT NULL DEFAULT '[]'::jsonb,
  file_count BIGINT NOT NULL DEFAULT 0,
  total_bytes BIGINT NOT NULL DEFAULT 0,
  latest_file_at TIMESTAMPTZ,
  status TEXT NOT NULL DEFAULT 'pending',
  metadata_json JSONB NOT NULL DEFAULT '{}'::jsonb,
  last_indexed_at TIMESTAMPTZ,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_hapa_metric_file_roots_source
  ON hapa_metric_file_roots(source_id, root_scope, root_label);
CREATE INDEX IF NOT EXISTS idx_hapa_metric_file_roots_status
  ON hapa_metric_file_roots(status, last_indexed_at DESC);

CREATE TABLE IF NOT EXISTS hapa_metric_file_index (
  file_id TEXT PRIMARY KEY,
  root_id TEXT NOT NULL REFERENCES hapa_metric_file_roots(root_id) ON DELETE CASCADE,
  relative_path TEXT NOT NULL,
  extension TEXT NOT NULL DEFAULT '',
  file_kind TEXT NOT NULL,
  is_document BOOLEAN NOT NULL DEFAULT false,
  is_code BOOLEAN NOT NULL DEFAULT false,
  is_media BOOLEAN NOT NULL DEFAULT false,
  media_kind TEXT,
  byte_size BIGINT NOT NULL DEFAULT 0,
  line_count BIGINT NOT NULL DEFAULT 0,
  word_count BIGINT NOT NULL DEFAULT 0,
  source_created_at TIMESTAMPTZ,
  source_modified_at TIMESTAMPTZ,
  content_hash TEXT,
  metadata_json JSONB NOT NULL DEFAULT '{}'::jsonb,
  indexed_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  UNIQUE (root_id, relative_path)
);

ALTER TABLE hapa_metric_file_index ALTER COLUMN extension DROP NOT NULL;

CREATE INDEX IF NOT EXISTS idx_hapa_metric_file_index_root_kind
  ON hapa_metric_file_index(root_id, file_kind, extension);
CREATE INDEX IF NOT EXISTS idx_hapa_metric_file_index_flags
  ON hapa_metric_file_index(root_id, is_document, is_code, is_media);
CREATE INDEX IF NOT EXISTS idx_hapa_metric_file_index_modified
  ON hapa_metric_file_index(source_modified_at DESC);
CREATE INDEX IF NOT EXISTS idx_hapa_metric_file_index_size
  ON hapa_metric_file_index(file_kind, byte_size DESC);

CREATE TABLE IF NOT EXISTS hapa_metric_exports (
  export_id TEXT PRIMARY KEY,
  export_kind TEXT NOT NULL,
  target_ref TEXT NOT NULL,
  row_count BIGINT NOT NULL DEFAULT 0,
  file_hash TEXT,
  source_query_json JSONB NOT NULL DEFAULT '{}'::jsonb,
  generated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  status TEXT NOT NULL DEFAULT 'completed',
  error_summary TEXT NOT NULL DEFAULT ''
);

CREATE INDEX IF NOT EXISTS idx_hapa_metric_exports_kind ON hapa_metric_exports(export_kind, generated_at DESC);

CREATE TABLE IF NOT EXISTS hapa_metric_outbox (
  id BIGSERIAL PRIMARY KEY,
  event_type TEXT NOT NULL,
  metric_id TEXT,
  fact_id TEXT,
  payload JSONB NOT NULL,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  delivered_elasticsearch_at TIMESTAMPTZ,
  delivered_redis_at TIMESTAMPTZ
);

CREATE INDEX IF NOT EXISTS idx_hapa_metric_outbox_pending_es ON hapa_metric_outbox(id) WHERE delivered_elasticsearch_at IS NULL;
CREATE INDEX IF NOT EXISTS idx_hapa_metric_outbox_pending_redis ON hapa_metric_outbox(id) WHERE delivered_redis_at IS NULL;

-- Universal Hapa Card Plane v1: immutable event ledger and rebuildable projections.
CREATE TABLE IF NOT EXISTS hapa_card_events (
  ledger_position BIGSERIAL PRIMARY KEY,
  event_id TEXT NOT NULL UNIQUE,
  card_id TEXT NOT NULL,
  event_type TEXT NOT NULL,
  origin_node TEXT NOT NULL,
  origin_sequence BIGINT NOT NULL,
  lamport BIGINT NOT NULL,
  correlation_id TEXT NOT NULL,
  causation_id TEXT,
  actor_id TEXT NOT NULL,
  actor_type TEXT NOT NULL,
  expected_revision BIGINT NOT NULL,
  resulting_revision BIGINT NOT NULL,
  previous_event_digest TEXT,
  content_digest TEXT NOT NULL,
  event_digest TEXT NOT NULL UNIQUE,
  occurred_at TIMESTAMPTZ NOT NULL,
  received_at TIMESTAMPTZ NOT NULL,
  visibility TEXT NOT NULL,
  payload JSONB NOT NULL,
  event_json JSONB NOT NULL,
  accepted_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  UNIQUE (origin_node, origin_sequence),
  CHECK (resulting_revision = expected_revision + 1),
  CHECK (origin_sequence > 0),
  CHECK (lamport > 0)
);

CREATE UNIQUE INDEX IF NOT EXISTS idx_hapa_card_events_card_revision
  ON hapa_card_events(card_id, resulting_revision);
CREATE INDEX IF NOT EXISTS idx_hapa_card_events_card_history
  ON hapa_card_events(card_id, ledger_position);
CREATE INDEX IF NOT EXISTS idx_hapa_card_events_origin
  ON hapa_card_events(origin_node, origin_sequence);
CREATE INDEX IF NOT EXISTS idx_hapa_card_events_correlation
  ON hapa_card_events(correlation_id, ledger_position);

DO $$
BEGIN
  ALTER TABLE hapa_card_events DROP CONSTRAINT IF EXISTS chk_hapa_card_events_type;
  ALTER TABLE hapa_card_events ADD CONSTRAINT chk_hapa_card_events_type CHECK (
    event_type IN ('card.created','card.revised','card.comment.appended','card.comment.superseded','card.comment.moderated','card.comment.reaction.appended','card.relationship.appended','card.tombstoned','card.restored','card.superseded','card.merged','card.quarantined')
  );
  IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'chk_hapa_card_events_actor_type') THEN
    ALTER TABLE hapa_card_events ADD CONSTRAINT chk_hapa_card_events_actor_type CHECK (actor_type IN ('human','agent','service','system'));
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'chk_hapa_card_events_visibility') THEN
    ALTER TABLE hapa_card_events ADD CONSTRAINT chk_hapa_card_events_visibility CHECK (visibility IN ('private','node','fleet','organization','public'));
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'chk_hapa_card_events_identity_shape') THEN
    ALTER TABLE hapa_card_events ADD CONSTRAINT chk_hapa_card_events_identity_shape CHECK (
      event_id ~ '^hapa-card-event:v1:[A-Za-z0-9_-]+:[0-9]{20}:[a-f0-9]{24}$'
      AND card_id ~ '^hapa-card:v1:[A-Za-z0-9_-]+:[A-Za-z0-9_-]+$'
    );
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'chk_hapa_card_events_digest_shape') THEN
    ALTER TABLE hapa_card_events ADD CONSTRAINT chk_hapa_card_events_digest_shape CHECK (
      content_digest ~ '^sha256:[a-f0-9]{64}$'
      AND event_digest ~ '^sha256:[a-f0-9]{64}$'
      AND (previous_event_digest IS NULL OR previous_event_digest ~ '^sha256:[a-f0-9]{64}$')
    );
  END IF;
END;
$$;

CREATE TABLE IF NOT EXISTS hapa_card_heads (
  card_id TEXT PRIMARY KEY,
  revision BIGINT NOT NULL,
  state TEXT NOT NULL,
  head_event_id TEXT NOT NULL REFERENCES hapa_card_events(event_id),
  head_event_digest TEXT NOT NULL,
  lamport BIGINT NOT NULL,
  origin_node TEXT NOT NULL,
  origin_local_id TEXT,
  title TEXT NOT NULL DEFAULT '',
  summary TEXT NOT NULL DEFAULT '',
  card_json JSONB NOT NULL DEFAULT '{}'::jsonb,
  successor_card_id TEXT,
  tombstoned_at TIMESTAMPTZ,
  updated_at TIMESTAMPTZ NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_hapa_card_heads_state ON hapa_card_heads(state, updated_at DESC);
CREATE INDEX IF NOT EXISTS idx_hapa_card_heads_title ON hapa_card_heads USING gin(to_tsvector('english', title || ' ' || summary));

CREATE TABLE IF NOT EXISTS hapa_card_aliases (
  alias TEXT PRIMARY KEY,
  card_id TEXT NOT NULL,
  origin_node TEXT NOT NULL,
  origin_local_id TEXT,
  alias_kind TEXT NOT NULL,
  created_event_id TEXT NOT NULL REFERENCES hapa_card_events(event_id),
  created_at TIMESTAMPTZ NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_hapa_card_aliases_card ON hapa_card_aliases(card_id, alias_kind);

CREATE TABLE IF NOT EXISTS hapa_card_comments (
  card_id TEXT NOT NULL,
  comment_id TEXT NOT NULL,
  event_id TEXT NOT NULL UNIQUE REFERENCES hapa_card_events(event_id),
  reply_to_comment_id TEXT,
  actor_id TEXT NOT NULL,
  body TEXT NOT NULL,
  visibility TEXT NOT NULL,
  occurred_at TIMESTAMPTZ NOT NULL,
  PRIMARY KEY (card_id, comment_id)
);

CREATE INDEX IF NOT EXISTS idx_hapa_card_comments_thread ON hapa_card_comments(card_id, occurred_at, comment_id);

CREATE TABLE IF NOT EXISTS hapa_card_comment_events (
  event_id TEXT PRIMARY KEY REFERENCES hapa_card_events(event_id),
  card_id TEXT NOT NULL,
  comment_id TEXT NOT NULL,
  event_type TEXT NOT NULL,
  card_revision BIGINT NOT NULL,
  actor_id TEXT NOT NULL,
  visibility TEXT NOT NULL,
  payload JSONB NOT NULL,
  occurred_at TIMESTAMPTZ NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_hapa_card_comment_events_thread ON hapa_card_comment_events(card_id, comment_id, card_revision, event_id);

CREATE TABLE IF NOT EXISTS hapa_card_relationship_events (
  event_id TEXT PRIMARY KEY REFERENCES hapa_card_events(event_id),
  relationship_id TEXT NOT NULL,
  relationship_type TEXT NOT NULL,
  operation TEXT NOT NULL,
  source_card_id TEXT NOT NULL,
  target_card_id TEXT NOT NULL,
  occurred_at TIMESTAMPTZ NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_hapa_card_relationship_events_relation
  ON hapa_card_relationship_events(relationship_id, occurred_at, event_id);
CREATE INDEX IF NOT EXISTS idx_hapa_card_relationship_events_source
  ON hapa_card_relationship_events(source_card_id, relationship_type, occurred_at);
CREATE INDEX IF NOT EXISTS idx_hapa_card_relationship_events_target
  ON hapa_card_relationship_events(target_card_id, relationship_type, occurred_at);

CREATE TABLE IF NOT EXISTS hapa_card_relationships (
  relationship_id TEXT PRIMARY KEY,
  relationship_type TEXT NOT NULL,
  source_card_id TEXT NOT NULL,
  target_card_id TEXT NOT NULL,
  active BOOLEAN NOT NULL,
  first_event_id TEXT NOT NULL REFERENCES hapa_card_events(event_id),
  last_event_id TEXT NOT NULL REFERENCES hapa_card_events(event_id),
  updated_at TIMESTAMPTZ NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_hapa_card_relationships_source
  ON hapa_card_relationships(source_card_id, relationship_type, active);
CREATE INDEX IF NOT EXISTS idx_hapa_card_relationships_target
  ON hapa_card_relationships(target_card_id, relationship_type, active);

CREATE TABLE IF NOT EXISTS hapa_card_receipts (
  receipt_id TEXT PRIMARY KEY,
  event_id TEXT NOT NULL UNIQUE REFERENCES hapa_card_events(event_id),
  card_id TEXT NOT NULL,
  card_revision BIGINT NOT NULL,
  origin_node TEXT NOT NULL,
  origin_sequence BIGINT NOT NULL,
  ledger_position BIGINT NOT NULL UNIQUE,
  event_digest TEXT NOT NULL,
  committed_at TIMESTAMPTZ NOT NULL
);

CREATE TABLE IF NOT EXISTS hapa_card_producer_watermarks (
  origin_node TEXT PRIMARY KEY,
  last_origin_sequence BIGINT NOT NULL,
  last_event_id TEXT NOT NULL REFERENCES hapa_card_events(event_id),
  last_ledger_position BIGINT NOT NULL,
  updated_at TIMESTAMPTZ NOT NULL
);

CREATE TABLE IF NOT EXISTS hapa_card_subscriber_checkpoints (
  subscriber_id TEXT NOT NULL,
  stream_name TEXT NOT NULL,
  last_ledger_position BIGINT NOT NULL DEFAULT 0,
  last_event_id TEXT,
  state JSONB NOT NULL DEFAULT '{}'::jsonb,
  updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  PRIMARY KEY (subscriber_id, stream_name)
);

CREATE TABLE IF NOT EXISTS hapa_card_subscription_clients (
  subscriber_id TEXT PRIMARY KEY,
  active BOOLEAN NOT NULL DEFAULT true,
  max_batch INTEGER NOT NULL DEFAULT 100,
  backpressure_threshold INTEGER NOT NULL DEFAULT 5000,
  config JSONB NOT NULL DEFAULT '{}'::jsonb,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  CHECK (max_batch BETWEEN 1 AND 500),
  CHECK (backpressure_threshold > 0)
);

CREATE TABLE IF NOT EXISTS hapa_card_conflicts (
  conflict_id BIGSERIAL PRIMARY KEY,
  origin_node TEXT,
  origin_sequence BIGINT,
  card_id TEXT,
  event_id TEXT,
  reason_code TEXT NOT NULL,
  diagnostics JSONB NOT NULL DEFAULT '{}'::jsonb,
  event_json JSONB NOT NULL,
  status TEXT NOT NULL DEFAULT 'quarantined',
  recorded_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  resolved_by_event_id TEXT
);

CREATE TABLE IF NOT EXISTS hapa_card_mutation_idempotency (
  origin_node TEXT NOT NULL,
  idempotency_key TEXT NOT NULL,
  request_digest TEXT NOT NULL,
  event_id TEXT NOT NULL UNIQUE REFERENCES hapa_card_events(event_id),
  response JSONB NOT NULL,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  PRIMARY KEY (origin_node, idempotency_key),
  CHECK (request_digest ~ '^sha256:[a-f0-9]{64}$')
);

CREATE TABLE IF NOT EXISTS hapa_card_admin_actions (
  action_id BIGSERIAL PRIMARY KEY,
  actor_id TEXT NOT NULL,
  operation TEXT NOT NULL,
  scope TEXT NOT NULL,
  idempotency_key TEXT NOT NULL,
  request_digest TEXT NOT NULL,
  request JSONB NOT NULL,
  result JSONB NOT NULL,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  UNIQUE(actor_id,idempotency_key),
  CHECK (request_digest ~ '^sha256:[a-f0-9]{64}$')
);

CREATE INDEX IF NOT EXISTS idx_hapa_card_conflicts_status ON hapa_card_conflicts(status, recorded_at);

CREATE TABLE IF NOT EXISTS hapa_card_dead_letters (
  dead_letter_id BIGSERIAL PRIMARY KEY,
  subscriber_id TEXT NOT NULL,
  event_id TEXT,
  reason_code TEXT NOT NULL,
  attempts INTEGER NOT NULL DEFAULT 0,
  payload JSONB NOT NULL,
  next_attempt_at TIMESTAMPTZ,
  recorded_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  resolved_at TIMESTAMPTZ
);

CREATE INDEX IF NOT EXISTS idx_hapa_card_dead_letters_pending
  ON hapa_card_dead_letters(subscriber_id, next_attempt_at) WHERE resolved_at IS NULL;

CREATE TABLE IF NOT EXISTS hapa_card_outbox (
  outbox_id BIGSERIAL PRIMARY KEY,
  event_id TEXT NOT NULL UNIQUE REFERENCES hapa_card_events(event_id),
  ledger_position BIGINT NOT NULL UNIQUE,
  card_id TEXT NOT NULL,
  event_type TEXT NOT NULL,
  payload JSONB NOT NULL,
  status TEXT NOT NULL DEFAULT 'pending',
  attempts INTEGER NOT NULL DEFAULT 0,
  available_at TIMESTAMPTZ NOT NULL,
  leased_by TEXT,
  lease_expires_at TIMESTAMPTZ,
  delivered_at TIMESTAMPTZ,
  last_error TEXT,
  created_at TIMESTAMPTZ NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_hapa_card_outbox_pending
  ON hapa_card_outbox(available_at, outbox_id) WHERE delivered_at IS NULL;

CREATE TABLE IF NOT EXISTS hapa_card_subscribers (
  subscriber_id TEXT PRIMARY KEY,
  subscriber_kind TEXT NOT NULL,
  active BOOLEAN NOT NULL DEFAULT true,
  config JSONB NOT NULL DEFAULT '{}'::jsonb,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  CHECK (subscriber_kind IN ('redis', 'elasticsearch', 'feed'))
);

CREATE TABLE IF NOT EXISTS hapa_card_outbox_deliveries (
  subscriber_id TEXT NOT NULL REFERENCES hapa_card_subscribers(subscriber_id),
  outbox_id BIGINT NOT NULL REFERENCES hapa_card_outbox(outbox_id),
  event_id TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'pending',
  attempts INTEGER NOT NULL DEFAULT 0,
  available_at TIMESTAMPTZ NOT NULL,
  leased_by TEXT,
  lease_expires_at TIMESTAMPTZ,
  delivered_at TIMESTAMPTZ,
  last_error TEXT,
  effect_digest TEXT,
  updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  PRIMARY KEY (subscriber_id, outbox_id),
  UNIQUE (subscriber_id, event_id),
  CHECK (status IN ('pending','leased','retry','delivered','dead_letter'))
);

CREATE INDEX IF NOT EXISTS idx_hapa_card_outbox_deliveries_claim
  ON hapa_card_outbox_deliveries(subscriber_id, available_at, outbox_id)
  WHERE delivered_at IS NULL AND status IN ('pending','retry','leased');

CREATE TABLE IF NOT EXISTS hapa_card_delivery_effects (
  subscriber_id TEXT NOT NULL REFERENCES hapa_card_subscribers(subscriber_id),
  event_id TEXT NOT NULL,
  outbox_id BIGINT NOT NULL,
  effect_digest TEXT NOT NULL,
  effect_ref TEXT NOT NULL,
  applied_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  PRIMARY KEY (subscriber_id, event_id)
);

CREATE TABLE IF NOT EXISTS hapa_card_feed_events (
  subscriber_id TEXT NOT NULL REFERENCES hapa_card_subscribers(subscriber_id),
  event_id TEXT NOT NULL,
  outbox_id BIGINT NOT NULL,
  ledger_position BIGINT NOT NULL,
  card_id TEXT NOT NULL,
  event_type TEXT NOT NULL,
  event_json JSONB NOT NULL,
  created_at TIMESTAMPTZ NOT NULL,
  PRIMARY KEY (subscriber_id, event_id)
);

INSERT INTO hapa_card_subscribers(subscriber_id, subscriber_kind, config)
VALUES
  ('redis-card-plane', 'redis', '{"key_prefix":"hapa:card:relay"}'::jsonb),
  ('elasticsearch-card-index', 'elasticsearch', '{"index":"hapa_cards_relay_v1"}'::jsonb),
  ('card-feed', 'feed', '{}'::jsonb)
ON CONFLICT (subscriber_id) DO NOTHING;

CREATE OR REPLACE FUNCTION hapa_seed_card_outbox_deliveries()
RETURNS trigger
LANGUAGE plpgsql
AS $$
BEGIN
  INSERT INTO hapa_card_outbox_deliveries(subscriber_id, outbox_id, event_id, available_at)
  SELECT subscriber_id, NEW.outbox_id, NEW.event_id, NEW.available_at
  FROM hapa_card_subscribers WHERE active
  ON CONFLICT DO NOTHING;
  RETURN NEW;
END;
$$;

DROP TRIGGER IF EXISTS trg_hapa_seed_card_outbox_deliveries ON hapa_card_outbox;
CREATE TRIGGER trg_hapa_seed_card_outbox_deliveries
AFTER INSERT ON hapa_card_outbox
FOR EACH ROW EXECUTE FUNCTION hapa_seed_card_outbox_deliveries();

INSERT INTO hapa_card_outbox_deliveries(subscriber_id, outbox_id, event_id, available_at)
SELECT s.subscriber_id, o.outbox_id, o.event_id, o.available_at
FROM hapa_card_subscribers s CROSS JOIN hapa_card_outbox o
WHERE s.active
ON CONFLICT DO NOTHING;

CREATE OR REPLACE FUNCTION hapa_claim_card_outbox(
  p_subscriber_id TEXT,
  p_worker_id TEXT,
  p_limit INTEGER DEFAULT 100,
  p_lease_seconds INTEGER DEFAULT 60
)
RETURNS JSONB
LANGUAGE plpgsql
AS $$
DECLARE
  v_result JSONB;
BEGIN
  IF NOT EXISTS (SELECT 1 FROM hapa_card_subscribers WHERE subscriber_id = p_subscriber_id AND active) THEN
    RAISE EXCEPTION 'unknown or inactive Card subscriber %', p_subscriber_id;
  END IF;
  INSERT INTO hapa_card_outbox_deliveries(subscriber_id, outbox_id, event_id, available_at)
  SELECT p_subscriber_id, o.outbox_id, o.event_id, o.available_at
  FROM hapa_card_outbox o
  ON CONFLICT DO NOTHING;

  WITH candidates AS (
    SELECT d.subscriber_id, d.outbox_id
    FROM hapa_card_outbox_deliveries d
    JOIN hapa_card_outbox o ON o.outbox_id = d.outbox_id
    WHERE d.subscriber_id = p_subscriber_id
      AND d.delivered_at IS NULL
      AND d.status IN ('pending','retry','leased')
      AND d.available_at <= now()
      AND (d.status <> 'leased' OR d.lease_expires_at <= now())
    ORDER BY o.outbox_id
    FOR UPDATE OF d SKIP LOCKED
    LIMIT GREATEST(1, LEAST(p_limit, 1000))
  ), claimed AS (
    UPDATE hapa_card_outbox_deliveries d
    SET status = 'leased', leased_by = p_worker_id,
        lease_expires_at = now() + make_interval(secs => GREATEST(1, p_lease_seconds)),
        attempts = d.attempts + 1, updated_at = now()
    FROM candidates c
    WHERE d.subscriber_id = c.subscriber_id AND d.outbox_id = c.outbox_id
    RETURNING d.*
  )
  SELECT COALESCE(jsonb_agg(jsonb_build_object(
    'subscriber_id', c.subscriber_id,
    'subscriber_kind', s.subscriber_kind,
    'subscriber_config', s.config,
    'outbox_id', o.outbox_id,
    'event_id', o.event_id,
    'ledger_position', o.ledger_position,
    'card_id', o.card_id,
    'event_type', o.event_type,
    'event', o.payload,
    'attempts', c.attempts,
    'lease_expires_at', c.lease_expires_at
  ) ORDER BY o.outbox_id), '[]'::jsonb)
  INTO v_result
  FROM claimed c
  JOIN hapa_card_outbox o ON o.outbox_id = c.outbox_id
  JOIN hapa_card_subscribers s ON s.subscriber_id = c.subscriber_id;
  RETURN jsonb_build_object('ok', true, 'subscriber_id', p_subscriber_id, 'worker_id', p_worker_id, 'items', v_result);
END;
$$;

CREATE OR REPLACE FUNCTION hapa_ack_card_outbox(
  p_subscriber_id TEXT,
  p_event_id TEXT,
  p_worker_id TEXT,
  p_effect_digest TEXT
)
RETURNS JSONB
LANGUAGE plpgsql
AS $$
DECLARE
  v_delivery hapa_card_outbox_deliveries%ROWTYPE;
  v_outbox hapa_card_outbox%ROWTYPE;
BEGIN
  SELECT * INTO v_delivery FROM hapa_card_outbox_deliveries
  WHERE subscriber_id = p_subscriber_id AND event_id = p_event_id FOR UPDATE;
  IF NOT FOUND THEN RAISE EXCEPTION 'delivery not found'; END IF;
  IF v_delivery.delivered_at IS NOT NULL THEN
    RETURN jsonb_build_object('ok', true, 'outcome', 'idempotent_ack', 'event_id', p_event_id);
  END IF;
  IF v_delivery.status <> 'leased' OR v_delivery.leased_by <> p_worker_id THEN
    RAISE EXCEPTION 'delivery lease is not owned by worker';
  END IF;
  SELECT * INTO v_outbox FROM hapa_card_outbox WHERE outbox_id = v_delivery.outbox_id;
  UPDATE hapa_card_outbox_deliveries
  SET status='delivered', delivered_at=now(), effect_digest=p_effect_digest,
      leased_by=NULL, lease_expires_at=NULL, last_error=NULL, updated_at=now()
  WHERE subscriber_id=p_subscriber_id AND outbox_id=v_delivery.outbox_id;
  INSERT INTO hapa_card_subscriber_checkpoints(subscriber_id, stream_name, last_ledger_position, last_event_id, state, updated_at)
  VALUES (p_subscriber_id, 'hapa-card-events', v_outbox.ledger_position, p_event_id,
          jsonb_build_object('effect_digest', p_effect_digest), now())
  ON CONFLICT (subscriber_id, stream_name) DO UPDATE SET
    last_ledger_position = GREATEST(hapa_card_subscriber_checkpoints.last_ledger_position, EXCLUDED.last_ledger_position),
    last_event_id = CASE WHEN EXCLUDED.last_ledger_position >= hapa_card_subscriber_checkpoints.last_ledger_position THEN EXCLUDED.last_event_id ELSE hapa_card_subscriber_checkpoints.last_event_id END,
    state = CASE WHEN EXCLUDED.last_ledger_position >= hapa_card_subscriber_checkpoints.last_ledger_position THEN EXCLUDED.state ELSE hapa_card_subscriber_checkpoints.state END,
    updated_at = now();
  RETURN jsonb_build_object('ok', true, 'outcome', 'acknowledged', 'event_id', p_event_id, 'ledger_position', v_outbox.ledger_position);
END;
$$;

CREATE OR REPLACE FUNCTION hapa_nack_card_outbox(
  p_subscriber_id TEXT,
  p_event_id TEXT,
  p_worker_id TEXT,
  p_error TEXT,
  p_max_attempts INTEGER DEFAULT 5
)
RETURNS JSONB
LANGUAGE plpgsql
AS $$
DECLARE
  v_delivery hapa_card_outbox_deliveries%ROWTYPE;
  v_outbox hapa_card_outbox%ROWTYPE;
  v_dead BOOLEAN;
BEGIN
  SELECT * INTO v_delivery FROM hapa_card_outbox_deliveries
  WHERE subscriber_id=p_subscriber_id AND event_id=p_event_id FOR UPDATE;
  IF NOT FOUND OR v_delivery.leased_by IS DISTINCT FROM p_worker_id THEN
    RAISE EXCEPTION 'delivery lease is not owned by worker';
  END IF;
  SELECT * INTO v_outbox FROM hapa_card_outbox WHERE outbox_id=v_delivery.outbox_id;
  v_dead := v_delivery.attempts >= GREATEST(1, p_max_attempts);
  UPDATE hapa_card_outbox_deliveries
  SET status=CASE WHEN v_dead THEN 'dead_letter' ELSE 'retry' END,
      available_at=CASE WHEN v_dead THEN available_at ELSE now() + make_interval(secs => LEAST(300, CAST(power(2, attempts) AS INTEGER))) END,
      leased_by=NULL, lease_expires_at=NULL, last_error=p_error, updated_at=now()
  WHERE subscriber_id=p_subscriber_id AND outbox_id=v_delivery.outbox_id;
  IF v_dead THEN
    INSERT INTO hapa_card_dead_letters(subscriber_id, event_id, reason_code, attempts, payload, recorded_at)
    VALUES (p_subscriber_id, p_event_id, 'delivery_attempts_exhausted', v_delivery.attempts, v_outbox.payload, now());
  END IF;
  RETURN jsonb_build_object('ok', true, 'outcome', CASE WHEN v_dead THEN 'dead_letter' ELSE 'retry' END, 'event_id', p_event_id, 'attempts', v_delivery.attempts);
END;
$$;

CREATE OR REPLACE FUNCTION hapa_reject_card_ledger_mutation()
RETURNS trigger
LANGUAGE plpgsql
AS $$
BEGIN
  RAISE EXCEPTION 'Universal Hapa Card ledger rows are append-only; % is forbidden on %', TG_OP, TG_TABLE_NAME
    USING ERRCODE = '55000';
END;
$$;

DROP TRIGGER IF EXISTS trg_hapa_card_events_immutable ON hapa_card_events;
CREATE TRIGGER trg_hapa_card_events_immutable
BEFORE UPDATE OR DELETE ON hapa_card_events
FOR EACH ROW EXECUTE FUNCTION hapa_reject_card_ledger_mutation();

DROP TRIGGER IF EXISTS trg_hapa_card_relationship_events_immutable ON hapa_card_relationship_events;
CREATE TRIGGER trg_hapa_card_relationship_events_immutable
BEFORE UPDATE OR DELETE ON hapa_card_relationship_events
FOR EACH ROW EXECUTE FUNCTION hapa_reject_card_ledger_mutation();

DROP TRIGGER IF EXISTS trg_hapa_card_comment_events_immutable ON hapa_card_comment_events;
CREATE TRIGGER trg_hapa_card_comment_events_immutable
BEFORE UPDATE OR DELETE ON hapa_card_comment_events
FOR EACH ROW EXECUTE FUNCTION hapa_reject_card_ledger_mutation();

DROP TRIGGER IF EXISTS trg_hapa_card_admin_actions_immutable ON hapa_card_admin_actions;
CREATE TRIGGER trg_hapa_card_admin_actions_immutable
BEFORE UPDATE OR DELETE ON hapa_card_admin_actions
FOR EACH ROW EXECUTE FUNCTION hapa_reject_card_ledger_mutation();

CREATE OR REPLACE FUNCTION hapa_project_card_event(
  p_event JSONB,
  p_ledger_position BIGINT,
  p_accepted_at TIMESTAMPTZ
)
RETURNS VOID
LANGUAGE plpgsql
AS $$
DECLARE
  v_event_id TEXT := p_event->>'event_id';
  v_event_type TEXT := p_event->>'event_type';
  v_card_id TEXT := p_event->>'card_id';
  v_origin_node TEXT := p_event->'origin'->>'node';
  v_origin_sequence BIGINT := (p_event->'origin'->>'sequence')::BIGINT;
  v_revision BIGINT := (p_event->'revision'->>'resulting')::BIGINT;
  v_lamport BIGINT := (p_event->'causality'->>'lamport')::BIGINT;
  v_event_digest TEXT := p_event->'digests'->>'event';
  v_occurred_at TIMESTAMPTZ := (p_event->>'occurred_at')::TIMESTAMPTZ;
  v_received_at TIMESTAMPTZ := (p_event->>'received_at')::TIMESTAMPTZ;
  v_card JSONB;
  v_state TEXT;
  v_successor TEXT;
  v_alias TEXT;
  v_relationship_id TEXT;
BEGIN
  SELECT card_json, state, successor_card_id
    INTO v_card, v_state, v_successor
    FROM hapa_card_heads WHERE card_id = v_card_id;

  IF v_event_type IN ('card.created', 'card.revised') THEN
    v_card := p_event->'payload'->'card';
  ELSIF v_event_type = 'card.merged' AND jsonb_typeof(p_event->'payload'->'resolution'->'card') = 'object' THEN
    v_card := p_event->'payload'->'resolution'->'card';
  END IF;
  v_card := COALESCE(v_card, '{}'::jsonb);

  v_state := CASE
    WHEN v_event_type = 'card.created' THEN 'active'
    WHEN v_event_type = 'card.tombstoned' THEN 'tombstoned'
    WHEN v_event_type = 'card.restored' THEN 'active'
    WHEN v_event_type = 'card.superseded' THEN 'superseded'
    WHEN v_event_type = 'card.quarantined' THEN 'quarantined'
    WHEN v_event_type = 'card.merged' THEN 'active'
    ELSE COALESCE(v_state, 'active')
  END;
  IF v_event_type = 'card.superseded' THEN
    v_successor := p_event->'payload'->>'successor_card_id';
  END IF;

  INSERT INTO hapa_card_heads (
    card_id, revision, state, head_event_id, head_event_digest, lamport,
    origin_node, origin_local_id, title, summary, card_json,
    successor_card_id, tombstoned_at, updated_at
  ) VALUES (
    v_card_id, v_revision, v_state, v_event_id, v_event_digest, v_lamport,
    COALESCE(v_card->'identity'->>'origin_node', v_origin_node),
    v_card->'identity'->>'origin_local_id',
    COALESCE(v_card->>'title', ''), COALESCE(v_card->>'summary', ''), v_card,
    v_successor,
    CASE WHEN v_event_type = 'card.tombstoned' THEN v_occurred_at
         WHEN v_event_type = 'card.restored' THEN NULL
         ELSE (SELECT tombstoned_at FROM hapa_card_heads WHERE card_id = v_card_id) END,
    v_received_at
  )
  ON CONFLICT (card_id) DO UPDATE SET
    revision = EXCLUDED.revision,
    state = EXCLUDED.state,
    head_event_id = EXCLUDED.head_event_id,
    head_event_digest = EXCLUDED.head_event_digest,
    lamport = EXCLUDED.lamport,
    origin_node = EXCLUDED.origin_node,
    origin_local_id = COALESCE(EXCLUDED.origin_local_id, hapa_card_heads.origin_local_id),
    title = EXCLUDED.title,
    summary = EXCLUDED.summary,
    card_json = EXCLUDED.card_json,
    successor_card_id = EXCLUDED.successor_card_id,
    tombstoned_at = EXCLUDED.tombstoned_at,
    updated_at = EXCLUDED.updated_at;

  INSERT INTO hapa_card_aliases(alias, card_id, origin_node, origin_local_id, alias_kind, created_event_id, created_at)
  VALUES (v_card_id, v_card_id, v_origin_node, v_card->'identity'->>'origin_local_id', 'global', v_event_id, v_occurred_at)
  ON CONFLICT (alias) DO NOTHING;
  IF EXISTS (SELECT 1 FROM hapa_card_aliases WHERE alias = v_card_id AND card_id <> v_card_id) THEN
    RAISE EXCEPTION 'global Card alias collision for %', v_card_id;
  END IF;
  IF jsonb_typeof(v_card->'identity'->'aliases') = 'array' THEN
    FOR v_alias IN SELECT jsonb_array_elements_text(v_card->'identity'->'aliases') LOOP
      INSERT INTO hapa_card_aliases(alias, card_id, origin_node, origin_local_id, alias_kind, created_event_id, created_at)
      VALUES (v_alias, v_card_id, v_origin_node, v_card->'identity'->>'origin_local_id', 'origin', v_event_id, v_occurred_at)
      ON CONFLICT (alias) DO NOTHING;
      IF EXISTS (SELECT 1 FROM hapa_card_aliases WHERE alias = v_alias AND card_id <> v_card_id) THEN
        RAISE EXCEPTION 'origin Card alias collision for %', v_alias;
      END IF;
    END LOOP;
  END IF;

  IF v_event_type = 'card.comment.appended' THEN
    INSERT INTO hapa_card_comments(card_id, comment_id, event_id, reply_to_comment_id, actor_id, body, visibility, occurred_at)
    VALUES (v_card_id, p_event->'payload'->>'comment_id', v_event_id,
            p_event->'payload'->>'reply_to_comment_id', p_event->'actor'->>'id',
            p_event->'payload'->>'body', p_event->>'visibility', v_occurred_at);
  END IF;
  IF v_event_type IN ('card.comment.appended','card.comment.superseded','card.comment.moderated','card.comment.reaction.appended') THEN
    INSERT INTO hapa_card_comment_events(event_id,card_id,comment_id,event_type,card_revision,actor_id,visibility,payload,occurred_at)
    VALUES (v_event_id,v_card_id,p_event->'payload'->>'comment_id',v_event_type,v_revision,p_event->'actor'->>'id',p_event->>'visibility',p_event->'payload',v_occurred_at);
  END IF;

  IF v_event_type = 'card.relationship.appended' THEN
    v_relationship_id := p_event->'payload'->>'relationship_id';
    INSERT INTO hapa_card_relationship_events(event_id, relationship_id, relationship_type, operation, source_card_id, target_card_id, occurred_at)
    VALUES (v_event_id, v_relationship_id, p_event->'payload'->>'relationship_type',
            p_event->'payload'->>'operation', p_event->'payload'->>'source_card_id',
            p_event->'payload'->>'target_card_id', v_occurred_at);
    INSERT INTO hapa_card_relationships(relationship_id, relationship_type, source_card_id, target_card_id, active, first_event_id, last_event_id, updated_at)
    VALUES (v_relationship_id, p_event->'payload'->>'relationship_type',
            p_event->'payload'->>'source_card_id', p_event->'payload'->>'target_card_id',
            (p_event->'payload'->>'operation') = 'add', v_event_id, v_event_id, v_occurred_at)
    ON CONFLICT (relationship_id) DO UPDATE SET
      active = EXCLUDED.active,
      last_event_id = EXCLUDED.last_event_id,
      updated_at = EXCLUDED.updated_at;
  END IF;

  INSERT INTO hapa_card_receipts(receipt_id, event_id, card_id, card_revision, origin_node, origin_sequence, ledger_position, event_digest, committed_at)
  VALUES ('receipt:' || v_event_id, v_event_id, v_card_id, v_revision, v_origin_node,
          v_origin_sequence, p_ledger_position, v_event_digest, p_accepted_at);

  INSERT INTO hapa_card_producer_watermarks(origin_node, last_origin_sequence, last_event_id, last_ledger_position, updated_at)
  VALUES (v_origin_node, v_origin_sequence, v_event_id, p_ledger_position, v_received_at)
  ON CONFLICT (origin_node) DO UPDATE SET
    last_origin_sequence = EXCLUDED.last_origin_sequence,
    last_event_id = EXCLUDED.last_event_id,
    last_ledger_position = EXCLUDED.last_ledger_position,
    updated_at = EXCLUDED.updated_at
  WHERE EXCLUDED.last_origin_sequence >= hapa_card_producer_watermarks.last_origin_sequence;

  INSERT INTO hapa_card_outbox(event_id, ledger_position, card_id, event_type, payload, available_at, created_at)
  VALUES (v_event_id, p_ledger_position, v_card_id, v_event_type, p_event, v_received_at, v_received_at);
END;
$$;

CREATE OR REPLACE FUNCTION hapa_append_card_event(p_event JSONB)
RETURNS JSONB
LANGUAGE plpgsql
AS $$
DECLARE
  v_event_id TEXT := p_event->>'event_id';
  v_card_id TEXT := p_event->>'card_id';
  v_event_type TEXT := p_event->>'event_type';
  v_origin_node TEXT := p_event->'origin'->>'node';
  v_origin_sequence BIGINT := (p_event->'origin'->>'sequence')::BIGINT;
  v_lamport BIGINT := (p_event->'causality'->>'lamport')::BIGINT;
  v_expected BIGINT := (p_event->'revision'->>'expected')::BIGINT;
  v_resulting BIGINT := (p_event->'revision'->>'resulting')::BIGINT;
  v_previous_digest TEXT := p_event->'digests'->>'previous_event';
  v_event_digest TEXT := p_event->'digests'->>'event';
  v_existing hapa_card_events%ROWTYPE;
  v_head hapa_card_heads%ROWTYPE;
  v_watermark hapa_card_producer_watermarks%ROWTYPE;
  v_inserted hapa_card_events%ROWTYPE;
BEGIN
  IF p_event->>'schema' <> 'hapa.card.event.v1' THEN
    RAISE EXCEPTION 'unsupported Card event schema';
  END IF;
  IF v_event_id IS NULL OR v_card_id IS NULL OR v_event_type IS NULL OR v_origin_node IS NULL THEN
    RAISE EXCEPTION 'missing required Card event identity';
  END IF;
  IF v_resulting <> v_expected + 1 THEN
    RAISE EXCEPTION 'resulting revision must equal expected revision plus one';
  END IF;

  PERFORM pg_advisory_xact_lock(hashtext(v_card_id));
  SELECT * INTO v_existing FROM hapa_card_events WHERE event_id = v_event_id;
  IF FOUND THEN
    IF v_existing.event_digest = v_event_digest THEN
      RETURN jsonb_build_object(
        'ok', true, 'outcome', 'idempotent_duplicate', 'event_id', v_event_id,
        'card_id', v_card_id, 'revision', v_existing.resulting_revision,
        'ledger_position', v_existing.ledger_position,
        'receipt_id', 'receipt:' || v_event_id
      );
    END IF;
    RAISE EXCEPTION 'event ID collision with different digest';
  END IF;

  SELECT * INTO v_existing FROM hapa_card_events WHERE origin_node = v_origin_node AND origin_sequence = v_origin_sequence;
  IF FOUND THEN
    RAISE EXCEPTION 'origin sequence fork: origin % sequence % already belongs to event %', v_origin_node, v_origin_sequence, v_existing.event_id;
  END IF;

  SELECT * INTO v_head FROM hapa_card_heads WHERE card_id = v_card_id FOR UPDATE;
  IF v_event_type = 'card.created' THEN
    IF FOUND OR v_expected <> 0 OR v_previous_digest IS NOT NULL THEN
      RAISE EXCEPTION 'illegal Card create against existing or nonzero stream';
    END IF;
  ELSE
    IF NOT FOUND THEN
      RAISE EXCEPTION 'Card stream does not exist';
    END IF;
    IF v_expected <> v_head.revision THEN
      RAISE EXCEPTION 'stale or gapped expected revision: expected %, head %', v_expected, v_head.revision;
    END IF;
    IF v_previous_digest IS DISTINCT FROM v_head.head_event_digest THEN
      RAISE EXCEPTION 'previous event digest does not match head';
    END IF;
    IF v_lamport <= v_head.lamport THEN
      RAISE EXCEPTION 'Lamport clock must advance';
    END IF;
  END IF;

  SELECT * INTO v_watermark FROM hapa_card_producer_watermarks WHERE origin_node = v_origin_node FOR UPDATE;
  IF FOUND THEN
    IF v_origin_sequence <> v_watermark.last_origin_sequence + 1 THEN
      RAISE EXCEPTION 'origin sequence gap or reorder: expected %, received %', v_watermark.last_origin_sequence + 1, v_origin_sequence;
    END IF;
  ELSIF v_origin_sequence <> 1 THEN
    RAISE EXCEPTION 'origin sequence must begin at 1; received %', v_origin_sequence;
  END IF;

  IF v_event_type = 'card.relationship.appended'
  THEN
    IF p_event->'payload'->>'source_card_id' <> v_card_id THEN
      RAISE EXCEPTION 'relationship source must equal the event Card stream';
    END IF;
    IF p_event->'payload'->>'operation' = 'add' AND (
      NOT EXISTS (SELECT 1 FROM hapa_card_heads WHERE card_id=p_event->'payload'->>'source_card_id') OR
      NOT EXISTS (SELECT 1 FROM hapa_card_heads WHERE card_id=p_event->'payload'->>'target_card_id')
    ) THEN
      RAISE EXCEPTION 'dangling relationship reference';
    END IF;
    IF EXISTS (
      SELECT 1 FROM hapa_card_relationships r
      WHERE r.relationship_id=p_event->'payload'->>'relationship_id'
        AND (r.relationship_type<>p_event->'payload'->>'relationship_type' OR r.source_card_id<>p_event->'payload'->>'source_card_id' OR r.target_card_id<>p_event->'payload'->>'target_card_id')
    ) THEN
      RAISE EXCEPTION 'relationship identity collision';
    END IF;
    IF p_event->'payload'->>'operation' = 'tombstone' AND NOT EXISTS (
      SELECT 1 FROM hapa_card_relationships r WHERE r.relationship_id=p_event->'payload'->>'relationship_id' AND r.active
    ) THEN
      RAISE EXCEPTION 'relationship is absent or already tombstoned';
    END IF;
  END IF;

  IF v_event_type = 'card.relationship.appended'
     AND p_event->'payload'->>'operation' = 'add'
     AND p_event->'payload'->>'relationship_type' = 'parent_of' THEN
    IF p_event->'payload'->>'source_card_id' = p_event->'payload'->>'target_card_id'
       OR EXISTS (
         WITH RECURSIVE walk(card_id) AS (
           SELECT p_event->'payload'->>'target_card_id'
           UNION
           SELECT r.target_card_id
           FROM hapa_card_relationships r
           JOIN walk w ON r.source_card_id = w.card_id
           WHERE r.active AND r.relationship_type = 'parent_of'
         )
         SELECT 1 FROM walk WHERE card_id = p_event->'payload'->>'source_card_id'
       ) THEN
      RAISE EXCEPTION 'parent-child relationship would create a cycle';
    END IF;
  END IF;

  INSERT INTO hapa_card_events(
    event_id, card_id, event_type, origin_node, origin_sequence, lamport,
    correlation_id, causation_id, actor_id, actor_type,
    expected_revision, resulting_revision, previous_event_digest,
    content_digest, event_digest, occurred_at, received_at, visibility,
    payload, event_json
  ) VALUES (
    v_event_id, v_card_id, v_event_type, v_origin_node, v_origin_sequence, v_lamport,
    p_event->'causality'->>'correlation_id', p_event->'causality'->>'causation_id',
    p_event->'actor'->>'id', p_event->'actor'->>'type', v_expected, v_resulting,
    v_previous_digest, p_event->'digests'->>'content', v_event_digest,
    (p_event->>'occurred_at')::TIMESTAMPTZ, (p_event->>'received_at')::TIMESTAMPTZ,
    p_event->>'visibility', p_event->'payload', p_event
  ) RETURNING * INTO v_inserted;

  PERFORM hapa_project_card_event(p_event, v_inserted.ledger_position, v_inserted.accepted_at);
  RETURN jsonb_build_object(
    'ok', true, 'outcome', 'accepted', 'event_id', v_event_id,
    'card_id', v_card_id, 'revision', v_resulting,
    'origin_ack', jsonb_build_object('node', v_origin_node, 'sequence', v_origin_sequence),
    'overwind_watermark', v_inserted.ledger_position,
    'ledger_position', v_inserted.ledger_position,
    'receipt_id', 'receipt:' || v_event_id,
    'event_digest', v_event_digest
  );
END;
$$;

CREATE OR REPLACE FUNCTION hapa_append_card_mutation(
  p_origin_node TEXT,
  p_idempotency_key TEXT,
  p_request_digest TEXT,
  p_event JSONB
) RETURNS JSONB
LANGUAGE plpgsql
AS $$
DECLARE
  v_existing hapa_card_mutation_idempotency%ROWTYPE;
  v_response JSONB;
BEGIN
  IF p_origin_node IS NULL OR p_origin_node = '' OR p_idempotency_key IS NULL OR p_idempotency_key = '' THEN
    RAISE EXCEPTION 'origin and idempotency key are required';
  END IF;
  PERFORM pg_advisory_xact_lock(hashtext(p_origin_node || ':' || p_idempotency_key));
  SELECT * INTO v_existing FROM hapa_card_mutation_idempotency
    WHERE origin_node=p_origin_node AND idempotency_key=p_idempotency_key;
  IF FOUND THEN
    IF v_existing.request_digest <> p_request_digest THEN
      RAISE EXCEPTION 'idempotency key content conflict';
    END IF;
    RETURN v_existing.response || jsonb_build_object('outcome','idempotent_duplicate');
  END IF;
  v_response := hapa_append_card_event(p_event);
  INSERT INTO hapa_card_mutation_idempotency(origin_node,idempotency_key,request_digest,event_id,response)
  VALUES (p_origin_node,p_idempotency_key,p_request_digest,p_event->>'event_id',v_response);
  RETURN v_response;
END;
$$;

CREATE OR REPLACE FUNCTION hapa_record_card_admin_action(
  p_actor_id TEXT,p_operation TEXT,p_scope TEXT,p_idempotency_key TEXT,p_request_digest TEXT,p_request JSONB,p_result JSONB
) RETURNS JSONB LANGUAGE plpgsql AS $$
DECLARE v_existing hapa_card_admin_actions%ROWTYPE;v_id BIGINT;
BEGIN
  PERFORM pg_advisory_xact_lock(hashtext(p_actor_id||':'||p_idempotency_key));
  SELECT * INTO v_existing FROM hapa_card_admin_actions WHERE actor_id=p_actor_id AND idempotency_key=p_idempotency_key;
  IF FOUND THEN
    IF v_existing.request_digest<>p_request_digest THEN RAISE EXCEPTION 'admin idempotency key content conflict'; END IF;
    RETURN v_existing.result||jsonb_build_object('action_id',v_existing.action_id,'outcome','idempotent_duplicate');
  END IF;
  INSERT INTO hapa_card_admin_actions(actor_id,operation,scope,idempotency_key,request_digest,request,result)
  VALUES(p_actor_id,p_operation,p_scope,p_idempotency_key,p_request_digest,p_request,p_result) RETURNING action_id INTO v_id;
  RETURN p_result||jsonb_build_object('action_id',v_id,'outcome','recorded');
END;$$;

CREATE OR REPLACE FUNCTION hapa_rebuild_card_projections()
RETURNS JSONB
LANGUAGE plpgsql
AS $$
DECLARE
  v_event hapa_card_events%ROWTYPE;
  v_count BIGINT := 0;
BEGIN
  TRUNCATE TABLE
    hapa_card_aliases,
    hapa_card_comments,
    hapa_card_comment_events,
    hapa_card_relationship_events,
    hapa_card_relationships,
    hapa_card_receipts,
    hapa_card_producer_watermarks,
    hapa_card_subscriber_checkpoints,
    hapa_card_delivery_effects,
    hapa_card_feed_events,
    hapa_card_outbox_deliveries,
    hapa_card_outbox,
    hapa_card_heads
    RESTART IDENTITY;
  FOR v_event IN SELECT * FROM hapa_card_events ORDER BY ledger_position LOOP
    PERFORM hapa_project_card_event(v_event.event_json, v_event.ledger_position, v_event.accepted_at);
    v_count := v_count + 1;
  END LOOP;
  RETURN jsonb_build_object('ok', true, 'events_replayed', v_count);
END;
$$;
