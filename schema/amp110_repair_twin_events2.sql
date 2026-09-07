-- amp-110 repair 2: add confidence column to twin events table.
ALTER TABLE hapa_calder_twin_memory_events ADD COLUMN IF NOT EXISTS confidence double precision;
