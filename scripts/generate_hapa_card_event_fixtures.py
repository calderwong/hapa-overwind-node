#!/usr/bin/env python3
"""Generate deterministic synthetic Card event and conflict fixtures."""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from hapa_overwind.card_contract import canonical_global_id  # noqa: E402
from hapa_overwind.card_events import make_card_event  # noqa: E402


STAMP = "2026-07-11T00:00:00Z"


def build(event_type, sequence, revision, previous, payload, causation=None):
    return make_card_event(
        event_type=event_type,
        card_id=canonical_global_id("fixture-origin", "card-001"),
        origin_node="fixture-origin",
        origin_sequence=sequence,
        lamport=sequence,
        actor_id="fixture-agent",
        actor_type="agent",
        expected_revision=revision,
        previous_event_digest=previous,
        payload=payload,
        occurred_at=STAMP,
        received_at=STAMP,
        correlation_id="corr-card-001",
        causation_id=causation,
    )


def main() -> int:
    examples = ROOT / "schema" / "examples"
    examples.mkdir(parents=True, exist_ok=True)
    card_id = canonical_global_id("fixture-origin", "card-001")
    other_id = canonical_global_id("fixture-origin", "card-002")
    events = []

    created = build("card.created", 1, 0, None, {"card": {"card_id": card_id, "title": "Synthetic event fixture"}})
    events.append(created)
    revised = build("card.revised", 2, 1, created["digests"]["event"], {"card": {"card_id": card_id, "title": "Synthetic event fixture v2"}}, created["event_id"])
    events.append(revised)
    comment = build("card.comment.appended", 3, 2, revised["digests"]["event"], {"comment_id": "comment-001", "body": "Append-only comment", "reply_to_comment_id": None}, revised["event_id"])
    events.append(comment)
    comment_superseded = build("card.comment.superseded", 10, 3, comment["digests"]["event"], {"comment_id": "comment-001", "supersedes_event_id": comment["event_id"], "body": "Edited append-only comment"}, comment["event_id"])
    events.append(comment_superseded)
    comment_moderated = build("card.comment.moderated", 11, 4, comment_superseded["digests"]["event"], {"comment_id": "comment-001", "action": "redact", "reason": "Synthetic moderation"}, comment_superseded["event_id"])
    events.append(comment_moderated)
    comment_reaction = build("card.comment.reaction.appended", 12, 5, comment_moderated["digests"]["event"], {"comment_id": "comment-001", "reaction": "heart", "operation": "add"}, comment_moderated["event_id"])
    events.append(comment_reaction)
    relationship = build("card.relationship.appended", 4, 3, comment["digests"]["event"], {"relationship_id": "rel-001", "relationship_type": "parent_of", "operation": "add", "source_card_id": card_id, "target_card_id": other_id}, comment["event_id"])
    events.append(relationship)
    tombstoned = build("card.tombstoned", 5, 4, relationship["digests"]["event"], {"reason": "Synthetic retirement"}, relationship["event_id"])
    events.append(tombstoned)
    restored = build("card.restored", 6, 5, tombstoned["digests"]["event"], {"reason": "Synthetic restoration"}, tombstoned["event_id"])
    events.append(restored)
    superseded = build("card.superseded", 7, 6, restored["digests"]["event"], {"successor_card_id": other_id, "reason": "Synthetic successor"}, restored["event_id"])
    events.append(superseded)
    quarantined = build("card.quarantined", 8, 1, created["digests"]["event"], {"reason_code": "fixture_fork", "evidence_ref": "fixture://fork-evidence"}, created["event_id"])
    events.append(quarantined)
    merged = build("card.merged", 9, 2, quarantined["digests"]["event"], {"source_event_ids": [revised["event_id"], quarantined["event_id"]], "resolution": {"strategy": "field-wise-human-approved", "winner": revised["event_id"]}}, quarantined["event_id"])
    events.append(merged)

    for event in events:
        slug = event["event_type"].replace("card.", "").replace(".", "-")
        (examples / f"hapa-card-event-{slug}.json").write_text(json.dumps(event, indent=2) + "\n", encoding="utf-8")

    truth_table = {
        "schema": "hapa.card.conflict-truth-table.v1",
        "scenarios": [
            {"condition": "same_event_id_same_digest", "outcome": "idempotent_duplicate", "projection_mutates": False},
            {"condition": "same_origin_sequence_different_event", "outcome": "origin_sequence_fork", "projection_mutates": False},
            {"condition": "expected_revision_ahead", "outcome": "pending_revision_gap", "projection_mutates": False},
            {"condition": "expected_revision_behind", "outcome": "stale_revision", "projection_mutates": False},
            {"condition": "previous_digest_mismatch", "outcome": "forked_head", "projection_mutates": False},
            {"condition": "lamport_not_greater_than_head", "outcome": "non_monotonic_lamport", "projection_mutates": False},
            {"condition": "digest_or_envelope_invalid", "outcome": "invalid_event", "projection_mutates": False},
            {"condition": "mutation_after_tombstone", "outcome": "mutation_after_tombstone", "projection_mutates": False},
            {"condition": "restore_without_tombstone", "outcome": "restore_without_tombstone", "projection_mutates": False},
            {"condition": "missing_comment_parent", "outcome": "pending_comment_reference", "projection_mutates": False},
            {"condition": "missing_relationship_endpoint", "outcome": "pending_reference", "projection_mutates": False},
            {"condition": "parent_child_cycle", "outcome": "quarantined_cycle", "projection_mutates": False}
        ]
    }
    (examples / "hapa-card-conflict-truth-table.json").write_text(json.dumps(truth_table, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"ok": True, "event_fixtures": len(events), "conflict_scenarios": len(truth_table["scenarios"])}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
