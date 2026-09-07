-- amp-110 repair: align hapa_calder_twin_memory_events with the SB origin shape.
ALTER TABLE hapa_calder_twin_memory_events ADD COLUMN IF NOT EXISTS partition_id TEXT NOT NULL DEFAULT '';
ALTER TABLE hapa_calder_twin_memory_events ADD COLUMN IF NOT EXISTS thread_id TEXT NOT NULL DEFAULT '';
ALTER TABLE hapa_calder_twin_memory_events ADD COLUMN IF NOT EXISTS message_id TEXT NOT NULL DEFAULT '';
ALTER TABLE hapa_calder_twin_memory_events ADD COLUMN IF NOT EXISTS memory_type TEXT NOT NULL DEFAULT '';
ALTER TABLE hapa_calder_twin_memory_events ADD COLUMN IF NOT EXISTS title TEXT NOT NULL DEFAULT '';
ALTER TABLE hapa_calder_twin_memory_events ADD COLUMN IF NOT EXISTS body_md TEXT NOT NULL DEFAULT '';
ALTER TABLE hapa_calder_twin_memory_events ADD COLUMN IF NOT EXISTS tags_json TEXT NOT NULL DEFAULT '';
ALTER TABLE hapa_calder_twin_memory_events ADD COLUMN IF NOT EXISTS source_refs_json TEXT NOT NULL DEFAULT '';
ALTER TABLE hapa_calder_twin_memory_events ADD COLUMN IF NOT EXISTS truth_status TEXT NOT NULL DEFAULT 'verified_runtime';
ALTER TABLE hapa_calder_twin_memory_events ADD COLUMN IF NOT EXISTS privacy TEXT NOT NULL DEFAULT 'local-private';
ALTER TABLE hapa_calder_twin_memory_events DROP COLUMN IF EXISTS summary;
ALTER TABLE hapa_calder_twin_memory_events DROP COLUMN IF EXISTS payload_json;
ALTER TABLE hapa_calder_twin_memory_events DROP COLUMN IF EXISTS source;
CREATE INDEX IF NOT EXISTS idx_hapa_twin_events_type ON hapa_calder_twin_memory_events(memory_type, created_at DESC);
