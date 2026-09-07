#!/usr/bin/env python3
"""amp-002/003/004: T0/T1/T2 tier schemas for operational agents.

Defines the Agent Mind Parity tier contract as machine-readable JSON schema +
validated examples, installed into SB as a protocol article (CLI+API+UI parity
via the existing article spine) and mirrored to Overwind.

Tiers:
  T0 Persona Anchor  — always-loaded identity/priority kernel (<=2KB)
  T1 Compressed Ledger — rolling durable summary window (<=100KB)
  T2 Deep Dive        — granular event/content store, fetched on demand
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

T0_SCHEMA = {
    "$schema": "http://json-schema.org/draft-07/schema#",
    "title": "hapa.agent-mind.t0-persona-anchor.v1",
    "description": "Always-loaded persona anchor for an operational agent. Hard cap 2048 bytes serialized.",
    "type": "object",
    "required": ["agent_id", "name", "role", "objective", "priorities", "updated_at"],
    "properties": {
        "agent_id": {"type": "string", "pattern": "^agent:[a-z0-9-]+$"},
        "name": {"type": "string"},
        "role": {"type": "string"},
        "objective": {"type": "string", "maxLength": 400},
        "priorities": {"type": "array", "items": {"type": "string"}, "maxItems": 7},
        "conviction_stance": {"type": "string", "maxLength": 200},
        "constraints": {"type": "array", "items": {"type": "string"}, "maxItems": 7},
        "join_keys": {"type": "object", "additionalProperties": {"type": "string"}},
        "updated_at": {"type": "string", "format": "date-time"},
    },
    "x-byte-cap": 2048,
}

T1_SCHEMA = {
    "$schema": "http://json-schema.org/draft-07/schema#",
    "title": "hapa.agent-mind.t1-ledger-entry.v1",
    "description": "One compressed durable ledger entry. Rolling window cap 100KB per agent.",
    "type": "object",
    "required": ["entry_id", "agent_id", "ts", "kind", "summary", "source_refs"],
    "properties": {
        "entry_id": {"type": "string"},
        "agent_id": {"type": "string", "pattern": "^agent:[a-z0-9-]+$"},
        "ts": {"type": "string", "format": "date-time"},
        "kind": {"enum": ["decision", "objective", "completion", "learning", "conflict_resolution", "commitment"]},
        "summary": {"type": "string", "maxLength": 600},
        "detail_ref": {"type": "string", "description": "T2 pointer (event id, card id, turn id, file path)"},
        "source_refs": {"type": "array", "items": {"type": "string"}, "minItems": 1},
        "confidence": {"type": "number", "minimum": 0, "maximum": 1},
        "supersedes": {"type": ["string", "null"]},
    },
}

T2_CONTRACT = {
    "schema": "hapa.agent-mind.t2-deepdive-contract.v1",
    "description": "Granular store stays in origin systems; T2 hooks are pointers, never copies.",
    "hook_format": {
        "type": "object",
        "required": ["hook_id", "store", "locator", "tier_hint"],
        "properties": {
            "hook_id": {"type": "string"},
            "store": {"enum": ["second_brain_ledger", "overwind_card_plane", "overwind_turns", "hermes_sessions", "kanban_event_log", "file"]},
            "locator": {"type": "string", "description": "id, URL, or path resolvable by the named store"},
            "tier_hint": {"enum": ["t1_detail", "raw"]},
            "expires": {"type": ["string", "null", "boolean"]},
        },
    },
    "retrieval_rule": "Load T0 always; load T1 window on boot; resolve T2 hooks only when a task cites them.",
}

T0_EXAMPLE = {
    "agent_id": "agent:conviction",
    "name": "Conviction",
    "role": "Resolve possibility into objectives, priority, committed action",
    "objective": "Complete Agent Mind Parity Waves 1-8; keep State Triangle edges live and verified",
    "priorities": ["verified completion over claimed completion", "hot-path reads via Overwind", "non-destructive sync"],
    "conviction_stance": "Decisive but updateable; expose the reason for every priority",
    "constraints": ["no destructive writes without approval", "SB owns ledger", "Builder owns lore"],
    "join_keys": {"hermes": "conviction", "second_brain": "agent_profile:ba74b991ad58ec99", "builder": "conviction"},
    "updated_at": "2026-09-07T00:00:00Z",
}


def validate_example(instance, schema, label):
    errs = []
    if schema.get("type") == "object":
        for req in schema.get("required", []):
            if req not in instance:
                errs.append(f"{label}: missing required '{req}'")
        cap = schema.get("x-byte-cap")
        if cap and len(json.dumps(instance).encode()) > cap:
            errs.append(f"{label}: serialized {len(json.dumps(instance).encode())}B > cap {cap}B")
    return errs


def main() -> int:
    errors = validate_example(T0_EXAMPLE, T0_SCHEMA, "T0 example")
    t0_bytes = len(json.dumps(T0_EXAMPLE).encode())
    result = {
        "ok": not errors,
        "schema": "hapa.agent-mind.tier-schemas.v1",
        "t0_schema": T0_SCHEMA,
        "t1_schema": T1_SCHEMA,
        "t2_contract": T2_CONTRACT,
        "t0_example": T0_EXAMPLE,
        "t0_example_bytes": t0_bytes,
        "errors": errors,
    }
    out = ROOT / "schema" / "amp002_tier_schemas.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(result, indent=2) + "\n")
    print(json.dumps({"ok": result["ok"], "written": str(out), "t0_example_bytes": t0_bytes, "errors": errors}))
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
