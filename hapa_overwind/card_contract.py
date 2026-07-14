"""Canonical identity and envelope helpers for Universal Hapa Cards.

The contract deliberately keeps origin-owned fields byte-for-byte recoverable
inside ``content.authoritative``. Search projections and derived annotations are
separate so a subscriber cannot accidentally present enrichment as origin truth.
"""

from __future__ import annotations

import base64
import hashlib
import json
from copy import deepcopy
from typing import Any, Dict, Iterable, Mapping, Optional, Tuple


SCHEMA = "hapa.card.envelope.v1"
GLOBAL_ID_PREFIX = "hapa-card:v1"
NATIVE_ALIAS_PREFIX = "hapa-native:v1"


class CardContractError(ValueError):
    """Raised when identity or envelope invariants are violated."""


def _b64(value: str) -> str:
    if not isinstance(value, str) or not value:
        raise CardContractError("identity components must be non-empty strings")
    return base64.urlsafe_b64encode(value.encode("utf-8")).decode("ascii").rstrip("=")


def _unb64(value: str) -> str:
    try:
        padded = value + ("=" * (-len(value) % 4))
        decoded = base64.urlsafe_b64decode(padded.encode("ascii")).decode("utf-8")
    except (ValueError, UnicodeDecodeError) as exc:
        raise CardContractError("invalid encoded identity component") from exc
    if not decoded:
        raise CardContractError("identity components must decode to non-empty strings")
    return decoded


def canonical_global_id(origin_node: str, origin_local_id: str) -> str:
    """Return a reversible, collision-safe ID scoped by origin node."""
    return f"{GLOBAL_ID_PREFIX}:{_b64(origin_node)}:{_b64(origin_local_id)}"


def native_alias(origin_node: str, origin_local_id: str) -> str:
    return f"{NATIVE_ALIAS_PREFIX}:{_b64(origin_node)}:{_b64(origin_local_id)}"


def recover_native_identity(identifier: str) -> Tuple[str, str]:
    parts = identifier.split(":")
    if len(parts) != 4 or ":".join(parts[:2]) not in {GLOBAL_ID_PREFIX, NATIVE_ALIAS_PREFIX}:
        raise CardContractError("identifier is not a Hapa Card v1 global ID or native alias")
    return _unb64(parts[2]), _unb64(parts[3])


def canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def content_digest(authoritative: Mapping[str, Any]) -> str:
    return "sha256:" + hashlib.sha256(canonical_json(authoritative).encode("utf-8")).hexdigest()


def normalize_card(
    *,
    origin_node: str,
    origin_local_id: str,
    authoritative: Mapping[str, Any],
    card_type: str,
    title: str,
    owner: str,
    actor: str,
    truth_state: str,
    visibility: str,
    revision: int,
    origin_created_at: str,
    origin_updated_at: str,
    acknowledged_at: str,
    source_schema: str,
    source_ref: str,
    summary: str = "",
    event_id: Optional[str] = None,
    previous_event_digest: Optional[str] = None,
    aliases: Iterable[str] = (),
    projections: Optional[Mapping[str, Any]] = None,
    derived: Optional[Mapping[str, Any]] = None,
) -> Dict[str, Any]:
    if not isinstance(authoritative, Mapping):
        raise CardContractError("authoritative content must be an object")
    if not isinstance(revision, int) or revision < 1:
        raise CardContractError("revision must be a positive integer")
    global_id = canonical_global_id(origin_node, origin_local_id)
    native = native_alias(origin_node, origin_local_id)
    alias_values = sorted({native, *[str(alias) for alias in aliases if str(alias)]})
    origin_fields = deepcopy(dict(authoritative))
    envelope: Dict[str, Any] = {
        "schema": SCHEMA,
        "card_id": global_id,
        "identity": {
            "global_id": global_id,
            "origin_node": origin_node,
            "origin_local_id": origin_local_id,
            "aliases": alias_values,
        },
        "card_type": card_type,
        "title": title,
        "summary": summary,
        "owner": owner,
        "actor": actor,
        "truth": {"state": truth_state, "record_owner": origin_node},
        "visibility": visibility,
        "revision": {"number": revision, "event_id": event_id},
        "provenance": {
            "created_by_node": origin_node,
            "source_schema": source_schema,
            "source_ref": source_ref,
        },
        "timestamps": {
            "origin_created_at": origin_created_at,
            "origin_updated_at": origin_updated_at,
            "acknowledged_at": acknowledged_at,
        },
        "content": {
            "authoritative": origin_fields,
            "digest": content_digest(origin_fields),
        },
        "projections": deepcopy(dict(projections or {})),
        "derived": deepcopy(dict(derived or {})),
    }
    if previous_event_digest:
        envelope["revision"]["previous_event_digest"] = previous_event_digest
    validate_card_envelope(envelope)
    return envelope


def denormalize_authoritative(envelope: Mapping[str, Any]) -> Dict[str, Any]:
    validate_card_envelope(envelope)
    return deepcopy(dict(envelope["content"]["authoritative"]))


def validate_card_envelope(envelope: Mapping[str, Any]) -> None:
    if envelope.get("schema") != SCHEMA:
        raise CardContractError(f"schema must be {SCHEMA}")
    identity = envelope.get("identity")
    if not isinstance(identity, Mapping):
        raise CardContractError("identity object is required")
    expected = canonical_global_id(str(identity.get("origin_node") or ""), str(identity.get("origin_local_id") or ""))
    if envelope.get("card_id") != expected or identity.get("global_id") != expected:
        raise CardContractError("card_id must equal the canonical origin-scoped global ID")
    recovered = recover_native_identity(expected)
    if recovered != (identity.get("origin_node"), identity.get("origin_local_id")):
        raise CardContractError("global ID is not reversible to the declared native identity")
    aliases = identity.get("aliases")
    if not isinstance(aliases, list) or native_alias(*recovered) not in aliases:
        raise CardContractError("canonical recoverable native alias is required")
    content = envelope.get("content")
    if not isinstance(content, Mapping) or not isinstance(content.get("authoritative"), Mapping):
        raise CardContractError("content.authoritative object is required")
    if content.get("digest") != content_digest(content["authoritative"]):
        raise CardContractError("content digest does not match authoritative fields")
    revision = envelope.get("revision")
    if not isinstance(revision, Mapping) or not isinstance(revision.get("number"), int) or revision["number"] < 1:
        raise CardContractError("revision.number must be a positive integer")
    for field in ("card_type", "title", "owner", "actor", "visibility"):
        if not isinstance(envelope.get(field), str) or not envelope[field]:
            raise CardContractError(f"{field} must be a non-empty string")
    if not isinstance(envelope.get("projections"), Mapping) or not isinstance(envelope.get("derived"), Mapping):
        raise CardContractError("projections and derived must be objects")


class AliasRegistry:
    """In-memory contract model; the durable implementation lands with the ledger."""

    def __init__(self) -> None:
        self._aliases: Dict[str, str] = {}

    def register(self, envelope: Mapping[str, Any]) -> None:
        validate_card_envelope(envelope)
        card_id = str(envelope["card_id"])
        for alias in [card_id, *envelope["identity"]["aliases"]]:
            current = self._aliases.get(alias)
            if current is not None and current != card_id:
                raise CardContractError(f"alias collision: {alias} already belongs to {current}")
            self._aliases[alias] = card_id

    def resolve(self, alias: str) -> Optional[str]:
        return self._aliases.get(alias)

    def as_dict(self) -> Dict[str, str]:
        return dict(sorted(self._aliases.items()))
