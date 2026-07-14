"""Immutable Universal Hapa Card event and lineage contract.

This module is the executable contract used by fixtures and tests. Durable
persistence is deliberately left to the Postgres ledger task; the rules here
must remain identical when the storage implementation lands.
"""

from __future__ import annotations

import base64
import hashlib
import json
from copy import deepcopy
from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, Mapping, Optional, Set, Tuple

from .card_contract import CardContractError, canonical_json, content_digest, recover_native_identity


EVENT_SCHEMA = "hapa.card.event.v1"
EVENT_ID_PREFIX = "hapa-card-event:v1"
EVENT_TYPES = {
    "card.created",
    "card.revised",
    "card.comment.appended",
    "card.comment.superseded",
    "card.comment.moderated",
    "card.comment.reaction.appended",
    "card.relationship.appended",
    "card.tombstoned",
    "card.restored",
    "card.superseded",
    "card.merged",
    "card.quarantined",
}
RELATION_TYPES = {"parent_of", "related_to", "derived_from", "references", "supersedes"}
RELATION_OPERATIONS = {"add", "tombstone"}


class CardEventError(CardContractError):
    """Raised when an event violates the immutable event contract."""


def _b64(value: str) -> str:
    if not isinstance(value, str) or not value:
        raise CardEventError("event identity components must be non-empty strings")
    return base64.urlsafe_b64encode(value.encode("utf-8")).decode("ascii").rstrip("=")


def event_content_digest(payload: Mapping[str, Any]) -> str:
    return content_digest(payload)


def event_digest(event: Mapping[str, Any]) -> str:
    packet = deepcopy(dict(event))
    packet.setdefault("digests", {}).pop("event", None)
    return "sha256:" + hashlib.sha256(canonical_json(packet).encode("utf-8")).hexdigest()


def deterministic_event_id(
    origin_node: str,
    origin_sequence: int,
    card_id: str,
    event_type: str,
    payload_digest: str,
) -> str:
    if not isinstance(origin_sequence, int) or origin_sequence < 1:
        raise CardEventError("origin_sequence must be a positive integer")
    seed = canonical_json([origin_node, origin_sequence, card_id, event_type, payload_digest])
    suffix = hashlib.sha256(seed.encode("utf-8")).hexdigest()[:24]
    return f"{EVENT_ID_PREFIX}:{_b64(origin_node)}:{origin_sequence:020d}:{suffix}"


def make_card_event(
    *,
    event_type: str,
    card_id: str,
    origin_node: str,
    origin_sequence: int,
    lamport: int,
    actor_id: str,
    actor_type: str,
    expected_revision: int,
    previous_event_digest: Optional[str],
    payload: Mapping[str, Any],
    occurred_at: str,
    received_at: str,
    correlation_id: str,
    causation_id: Optional[str] = None,
    visibility: str = "fleet",
) -> Dict[str, Any]:
    if event_type not in EVENT_TYPES:
        raise CardEventError(f"unsupported event type: {event_type}")
    if not isinstance(lamport, int) or lamport < 1:
        raise CardEventError("lamport must be a positive integer")
    if not isinstance(expected_revision, int) or expected_revision < 0:
        raise CardEventError("expected_revision must be a non-negative integer")
    body = deepcopy(dict(payload))
    body_digest = event_content_digest(body)
    event_id = deterministic_event_id(origin_node, origin_sequence, card_id, event_type, body_digest)
    packet: Dict[str, Any] = {
        "schema": EVENT_SCHEMA,
        "event_id": event_id,
        "event_type": event_type,
        "card_id": card_id,
        "origin": {"node": origin_node, "sequence": origin_sequence},
        "causality": {
            "correlation_id": correlation_id,
            "causation_id": causation_id,
            "lamport": lamport,
        },
        "actor": {"id": actor_id, "type": actor_type},
        "revision": {"expected": expected_revision, "resulting": expected_revision + 1},
        "digests": {
            "previous_event": previous_event_digest,
            "content": body_digest,
            "event": None,
        },
        "occurred_at": occurred_at,
        "received_at": received_at,
        "visibility": visibility,
        "payload": body,
    }
    packet["digests"]["event"] = event_digest(packet)
    validate_card_event(packet)
    return packet


def deterministic_order_key(event: Mapping[str, Any]) -> Tuple[Any, ...]:
    """Stable total order; causal validation still precedes this tie-breaker."""
    return (
        event["causality"]["lamport"],
        event["occurred_at"],
        event["origin"]["node"],
        event["origin"]["sequence"],
        event["event_id"],
    )


def validate_card_event(event: Mapping[str, Any]) -> None:
    if event.get("schema") != EVENT_SCHEMA:
        raise CardEventError(f"schema must be {EVENT_SCHEMA}")
    event_type = event.get("event_type")
    if event_type not in EVENT_TYPES:
        raise CardEventError("unsupported event_type")
    origin = event.get("origin")
    causality = event.get("causality")
    actor = event.get("actor")
    revision = event.get("revision")
    digests = event.get("digests")
    payload = event.get("payload")
    if not all(isinstance(value, Mapping) for value in [origin, causality, actor, revision, digests, payload]):
        raise CardEventError("origin, causality, actor, revision, digests, and payload must be objects")
    if not isinstance(origin.get("node"), str) or not origin["node"]:
        raise CardEventError("origin.node is required")
    if not isinstance(origin.get("sequence"), int) or origin["sequence"] < 1:
        raise CardEventError("origin.sequence must be positive")
    if not isinstance(causality.get("lamport"), int) or causality["lamport"] < 1:
        raise CardEventError("causality.lamport must be positive")
    if not isinstance(causality.get("correlation_id"), str) or not causality["correlation_id"]:
        raise CardEventError("causality.correlation_id is required")
    causation_id = causality.get("causation_id")
    if event_type == "card.created" and causation_id is not None:
        raise CardEventError("card.created cannot have a causation event")
    if event_type != "card.created" and (not isinstance(causation_id, str) or not causation_id):
        raise CardEventError("non-create events require causality.causation_id")
    if not isinstance(actor.get("id"), str) or not actor["id"] or actor.get("type") not in {"human", "agent", "service", "system"}:
        raise CardEventError("actor identity and supported type are required")
    expected = revision.get("expected")
    resulting = revision.get("resulting")
    if not isinstance(expected, int) or expected < 0 or resulting != expected + 1:
        raise CardEventError("revision must advance exactly once")
    if event_type == "card.created" and expected != 0:
        raise CardEventError("card.created must expect revision zero")
    if event_type != "card.created" and expected == 0:
        raise CardEventError("non-create events require an existing revision")
    if expected == 0 and digests.get("previous_event") is not None:
        raise CardEventError("first event cannot name a previous digest")
    if expected > 0 and not _is_digest(digests.get("previous_event")):
        raise CardEventError("non-first events require previous_event digest")
    expected_content_digest = event_content_digest(payload)
    if digests.get("content") != expected_content_digest:
        raise CardEventError("payload content digest mismatch")
    expected_event_id = deterministic_event_id(
        origin["node"], origin["sequence"], str(event.get("card_id") or ""), event_type, expected_content_digest
    )
    if event.get("event_id") != expected_event_id:
        raise CardEventError("event_id is not the deterministic event identity")
    if digests.get("event") != event_digest(event):
        raise CardEventError("event digest mismatch")
    if event.get("visibility") not in {"private", "node", "fleet", "organization", "public"}:
        raise CardEventError("unsupported visibility")
    try:
        recover_native_identity(str(event.get("card_id") or ""))
    except CardContractError as exc:
        raise CardEventError("card_id is not a canonical Universal Hapa Card ID") from exc
    if not _is_timestamp(event.get("occurred_at")) or not _is_timestamp(event.get("received_at")):
        raise CardEventError("occurred_at and received_at must be RFC3339 timestamps")
    _validate_payload(event_type, payload)


def _is_digest(value: Any) -> bool:
    return (
        isinstance(value, str)
        and value.startswith("sha256:")
        and len(value) == 71
        and all(ch in "0123456789abcdef" for ch in value[7:])
    )


def _is_timestamp(value: Any) -> bool:
    if not isinstance(value, str) or not value:
        return False
    try:
        from datetime import datetime
        datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return False
    return True


def _require_text(payload: Mapping[str, Any], key: str) -> None:
    if not isinstance(payload.get(key), str) or not payload[key]:
        raise CardEventError(f"payload.{key} is required")


def _validate_payload(event_type: str, payload: Mapping[str, Any]) -> None:
    if event_type in {"card.created", "card.revised"}:
        if not isinstance(payload.get("card"), Mapping):
            raise CardEventError("created/revised events require payload.card")
    elif event_type == "card.comment.appended":
        _require_text(payload, "comment_id")
        _require_text(payload, "body")
        reply = payload.get("reply_to_comment_id")
        if reply is not None and (not isinstance(reply, str) or not reply):
            raise CardEventError("reply_to_comment_id must be null or a non-empty string")
    elif event_type == "card.comment.superseded":
        _require_text(payload, "comment_id")
        _require_text(payload, "body")
        _require_text(payload, "supersedes_event_id")
    elif event_type == "card.comment.moderated":
        _require_text(payload, "comment_id")
        _require_text(payload, "reason")
        if payload.get("action") not in {"hide", "redact", "restore"}:
            raise CardEventError("comment moderation action must be hide, redact, or restore")
    elif event_type == "card.comment.reaction.appended":
        _require_text(payload, "comment_id")
        _require_text(payload, "reaction")
        if payload.get("operation") not in {"add", "remove"}:
            raise CardEventError("reaction operation must be add or remove")
    elif event_type == "card.relationship.appended":
        for key in ["relationship_id", "source_card_id", "target_card_id"]:
            _require_text(payload, key)
        if payload.get("relationship_type") not in RELATION_TYPES:
            raise CardEventError("unsupported relationship_type")
        if payload.get("operation") not in RELATION_OPERATIONS:
            raise CardEventError("relationship operation must be add or tombstone")
    elif event_type == "card.tombstoned":
        _require_text(payload, "reason")
    elif event_type == "card.restored":
        _require_text(payload, "reason")
    elif event_type == "card.superseded":
        _require_text(payload, "successor_card_id")
        _require_text(payload, "reason")
    elif event_type == "card.merged":
        sources = payload.get("source_event_ids")
        if not isinstance(sources, list) or len(sources) < 2 or not all(isinstance(v, str) and v for v in sources):
            raise CardEventError("merge requires at least two source_event_ids")
        if not isinstance(payload.get("resolution"), Mapping):
            raise CardEventError("merge requires payload.resolution")
    elif event_type == "card.quarantined":
        _require_text(payload, "reason_code")
        _require_text(payload, "evidence_ref")


@dataclass
class AppendDecision:
    outcome: str
    accepted: bool
    event_id: str
    revision: int
    state: str
    reason: Optional[str] = None

    def as_dict(self) -> Dict[str, Any]:
        return {
            "outcome": self.outcome,
            "accepted": self.accepted,
            "event_id": self.event_id,
            "revision": self.revision,
            "state": self.state,
            "reason": self.reason,
        }


@dataclass
class CardEventStream:
    card_id: str
    revision: int = 0
    head_digest: Optional[str] = None
    head_lamport: int = 0
    state: str = "absent"
    events: Dict[str, Dict[str, Any]] = field(default_factory=dict)
    origin_sequences: Dict[Tuple[str, int], str] = field(default_factory=dict)
    comments: Set[str] = field(default_factory=set)
    pending: Dict[str, Dict[str, Any]] = field(default_factory=dict)
    quarantined: Dict[str, Dict[str, Any]] = field(default_factory=dict)

    def append(self, event: Mapping[str, Any]) -> AppendDecision:
        event_id = str(event.get("event_id") or "")
        try:
            validate_card_event(event)
        except CardEventError as exc:
            return self._quarantine(event_id, event, "invalid_event", str(exc))
        if event.get("card_id") != self.card_id:
            return self._quarantine(event_id, event, "wrong_stream", "event card_id does not match stream")
        digest = event["digests"]["event"]
        existing = self.events.get(event_id)
        if existing is not None:
            if existing["digests"]["event"] == digest:
                return AppendDecision("idempotent_duplicate", False, event_id, self.revision, self.state)
            return self._quarantine(event_id, event, "event_id_collision", "same event ID has different bytes")
        sequence_key = (event["origin"]["node"], event["origin"]["sequence"])
        prior_for_sequence = self.origin_sequences.get(sequence_key)
        if prior_for_sequence is not None:
            return self._quarantine(event_id, event, "origin_sequence_fork", f"sequence already used by {prior_for_sequence}")
        expected = event["revision"]["expected"]
        if expected > self.revision:
            self.pending[event_id] = deepcopy(dict(event))
            return AppendDecision("pending_revision_gap", False, event_id, self.revision, self.state, "missing predecessor")
        if expected < self.revision:
            return self._quarantine(event_id, event, "stale_revision", "event targets an older stream revision")
        if event["digests"]["previous_event"] != self.head_digest:
            return self._quarantine(event_id, event, "forked_head", "previous digest does not match current head")
        if event["causality"]["lamport"] <= self.head_lamport:
            return self._quarantine(event_id, event, "non_monotonic_lamport", "Lamport clock must advance within a Card stream")
        event_type = event["event_type"]
        legality = self._state_legality(event_type, event["payload"])
        if legality is not None:
            return self._quarantine(event_id, event, legality, "event is not legal in the current Card state")
        if event_type == "card.comment.appended":
            reply_to = event["payload"].get("reply_to_comment_id")
            if reply_to and reply_to not in self.comments:
                self.pending[event_id] = deepcopy(dict(event))
                return AppendDecision("pending_comment_reference", False, event_id, self.revision, self.state, reply_to)
        self.events[event_id] = deepcopy(dict(event))
        self.origin_sequences[sequence_key] = event_id
        self.revision = event["revision"]["resulting"]
        self.head_digest = digest
        self.head_lamport = event["causality"]["lamport"]
        if event_type == "card.created":
            self.state = "active"
        elif event_type == "card.tombstoned":
            self.state = "tombstoned"
        elif event_type == "card.restored":
            self.state = "active"
        elif event_type == "card.superseded":
            self.state = "superseded"
        elif event_type == "card.quarantined":
            self.state = "quarantined"
        elif event_type == "card.merged":
            self.state = "active"
        if event_type == "card.comment.appended":
            self.comments.add(event["payload"]["comment_id"])
        return AppendDecision("accepted", True, event_id, self.revision, self.state)

    def _state_legality(self, event_type: str, payload: Mapping[str, Any]) -> Optional[str]:
        if self.state == "absent":
            return None if event_type == "card.created" else "missing_create"
        if event_type == "card.created":
            return "duplicate_create"
        if self.state == "tombstoned" and event_type not in {"card.restored", "card.comment.appended", "card.quarantined"}:
            return "mutation_after_tombstone"
        if event_type == "card.restored" and self.state != "tombstoned":
            return "restore_without_tombstone"
        if self.state == "superseded" and event_type not in {"card.comment.appended", "card.quarantined"}:
            return "mutation_after_supersession"
        if self.state == "quarantined" and event_type not in {"card.merged", "card.comment.appended"}:
            return "quarantine_requires_merge"
        return None

    def _quarantine(self, event_id: str, event: Mapping[str, Any], outcome: str, reason: str) -> AppendDecision:
        key = event_id or f"invalid:{len(self.quarantined) + 1}"
        self.quarantined[key] = {"event": deepcopy(dict(event)), "reason": reason, "outcome": outcome}
        return AppendDecision(outcome, False, event_id, self.revision, self.state, reason)


@dataclass
class CardRelationshipGraph:
    known_cards: Set[str] = field(default_factory=set)
    active_relationships: Dict[str, Dict[str, Any]] = field(default_factory=dict)
    parent_children: Dict[str, Set[str]] = field(default_factory=dict)
    pending: Dict[str, Dict[str, Any]] = field(default_factory=dict)
    history: list = field(default_factory=list)

    def register_cards(self, cards: Iterable[str]) -> None:
        self.known_cards.update(cards)

    def apply(self, event: Mapping[str, Any]) -> Dict[str, Any]:
        validate_card_event(event)
        if event["event_type"] != "card.relationship.appended":
            raise CardEventError("relationship graph only accepts relationship events")
        payload = deepcopy(dict(event["payload"]))
        relationship_id = payload["relationship_id"]
        source = payload["source_card_id"]
        target = payload["target_card_id"]
        if source not in self.known_cards or target not in self.known_cards:
            self.pending[relationship_id] = deepcopy(dict(event))
            return {"outcome": "pending_reference", "accepted": False, "relationship_id": relationship_id}
        if payload["operation"] == "add" and payload["relationship_type"] == "parent_of":
            if source == target or self._reachable(target, source):
                self.history.append({"event_id": event["event_id"], "outcome": "quarantined_cycle", "payload": payload})
                return {"outcome": "quarantined_cycle", "accepted": False, "relationship_id": relationship_id}
        prior = self.active_relationships.get(relationship_id)
        if payload["operation"] == "add":
            if prior == payload:
                return {"outcome": "idempotent_relationship", "accepted": False, "relationship_id": relationship_id}
            if prior is not None and prior != payload:
                return {"outcome": "quarantined_relationship_id_collision", "accepted": False, "relationship_id": relationship_id}
            self.active_relationships[relationship_id] = payload
            if payload["relationship_type"] == "parent_of":
                self.parent_children.setdefault(source, set()).add(target)
        else:
            prior = self.active_relationships.pop(relationship_id, None)
            if prior and prior["relationship_type"] == "parent_of":
                self.parent_children.get(prior["source_card_id"], set()).discard(prior["target_card_id"])
        self.history.append({"event_id": event["event_id"], "outcome": "accepted", "payload": payload})
        return {"outcome": "accepted", "accepted": True, "relationship_id": relationship_id}

    def ancestors(self, card_id: str) -> list:
        parents: Dict[str, Set[str]] = {}
        for parent, children in self.parent_children.items():
            for child in children:
                parents.setdefault(child, set()).add(parent)
        result: Set[str] = set()
        stack = list(parents.get(card_id, set()))
        while stack:
            current = stack.pop()
            if current in result:
                continue
            result.add(current)
            stack.extend(parents.get(current, set()))
        return sorted(result)

    def descendants(self, card_id: str) -> list:
        result: Set[str] = set()
        stack = list(self.parent_children.get(card_id, set()))
        while stack:
            current = stack.pop()
            if current in result:
                continue
            result.add(current)
            stack.extend(self.parent_children.get(current, set()))
        return sorted(result)

    def _reachable(self, start: str, target: str) -> bool:
        if start == target:
            return True
        seen: Set[str] = set()
        stack = [start]
        while stack:
            current = stack.pop()
            if current in seen:
                continue
            seen.add(current)
            if current == target:
                return True
            stack.extend(self.parent_children.get(current, set()))
        return False
