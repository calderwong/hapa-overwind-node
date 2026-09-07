# amp-104: Turn-mirror source migration decision

Status: **decision recorded** · Conviction · 2026-09-07

## Finding (verified live)
- The turn-mirror (`sync_postgres_second_brain`) reads legacy tables `ai_chat_threads` / `ai_chat_turns` from the SB SQLite DB.
- Those legacy tables stopped receiving writes at **2026-09-01T16:20:28Z**.
- The live write surface is now `content_items` (fresh to the second) and `calder_twin_memory_events` (fresh to the minute).
- Consequence: `source_lag_seconds` on `hapa_second_brain_mirror_runs` grows forever (~6.2 days at audit) even though the mirror runs cleanly. This is the root cause of the permanent turn-mirror SLO breach — not a scheduler failure.

## Options
1. **Point the mirror at `content_items`** (schema rewrite of `_load_second_brain_rows`; largest blast radius, touches the 23k-doc `hapa_turns_v1` index contract).
2. **Declare the legacy turn plane frozen** and make `calder_twin_memory_events` + amp-110 agent-memory mirror the forward turn plane (already live, lag 0.1s, verified).
3. **Resume legacy writes in SB** (requires editing the 36k-line `second_brain.py` ingest path — highest risk).

## Decision
**Option 2.** The twin-memory event plane (amp-121/101/010) already carries fresh turns, board states, and Hermes cache into the Card plane at sub-second lag. The legacy `ai_chat_*` mirror stays as a frozen historical archive.

## Sharpening condition
If any consumer still reads `hapa_turns_v1` for *live* (post-2026-09-01) turns, revisit option 1. Audit query: `select count(*) from hapa_second_brain_turns where source_updated_at > '2026-09-01'` must stay 0 and no service should 404 on newer turn lookups.
