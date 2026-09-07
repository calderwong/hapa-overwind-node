"""Read-only source adapters that turn mutable fleet snapshots into immutable Card events.

These adapters never write an owning node's database. They remember each observed
source revision in a per-origin SQLite outbox and append revisions/tombstones to
the Overwind ledger, so replacement tables and file mirrors are not mistaken for
history.
"""
from __future__ import annotations

import json
import os
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, Mapping, Optional

from . import settings
from .card_contract import canonical_global_id, canonical_json, content_digest, normalize_card
from .card_events import make_card_event
from .origin_sdk import OriginCardAdapter

ANVIL_DB = Path(os.environ.get("HAPA_ANVIL_DB", "/Users/calderwong/Desktop/hapa-anvil-node/data/hapa_anvil_node.sqlite3"))
LORE_DB = Path(os.environ.get("HAPA_LORE_DB", "/Users/calderwong/Desktop/hapa-lore-node/data/lore/lore.db"))
AGENT_REGISTRY_DB = Path(os.environ.get("HAPA_AGENT_REGISTRY_DB", "/Users/calderwong/Desktop/hapa-agent-registry-node/storage/agent_registry.db"))
WIKI_ROOT = Path(os.environ.get("HAPA_WIKI_ROOT", "/Users/calderwong/Desktop/Hapa_Worldbuilding_Wiki"))
WISDOM_STUDIO_DB = Path(os.environ.get("HAPA_WISDOM_STUDIO_DB", str(Path.home() / ".hapa-wisdom-studio" / "wisdom-studio.sqlite3")))

PROFILES = {
    "hapa-anvil-node": {
        "mode": "read_only_snapshot_to_immutable_events",
        "events": ["card.created", "card.revised", "card.tombstoned"],
        "unsupported": ["comment", "relate"],
        "reason": "Anvil card rows expose create/update/delete but no native comments or relationship mutation log.",
    },
    "hapa-lore-node": {
        "mode": "read_only_snapshot_to_immutable_events",
        "events": ["card.created", "card.revised", "card.tombstoned"],
        "unsupported": ["comment", "relate"],
        "reason": "Lore references are retained inside the authoritative entry; the source has no comment/edge operation log.",
    },
    "hapa-second-brain": {
        "mode": "read_only_snapshot_to_immutable_events",
        "events": ["card.created", "card.revised", "card.tombstoned"],
        "unsupported": ["comment", "relate"],
        "reason": "Turn and wisdom tables are replaceable derived views; this adapter supplies immutable revision/tombstone history without taking write ownership.",
    },
    "hapa-second-brain-agent-notes": {
        "mode": "read_only_private_snapshot_to_immutable_events",
        "events": ["card.created", "card.revised", "card.tombstoned"],
        "unsupported": ["comment", "relate"],
        "reason": "Agent notes are attributed private memory records, not a collaborative Card editing surface.",
    },
    "hapa-wisdom-studio": {
        "mode": "read_only_snapshot_to_immutable_events",
        "events": ["card.created", "card.revised", "card.tombstoned"],
        "unsupported": ["comment", "relate"],
        "reason": "Wisdom Studio owns cards/card_revisions with native revision numbers; Overwind observes them as immutable events without taking write ownership of the studio store.",
    },
    "hapa-worldbuilding-wiki": {
        "mode": "read_only_content_projection",
        "events": [],
        "unsupported": ["create", "revise", "comment", "relate", "tombstone"],
        "reason": "Wiki Markdown has no universal Card mutation identity; Overwind mirrors it as content/wiki records and never claims the mirror is Card history.",
    },
    "hapa-agent-registry-node": {
        "mode": "read_only_registry_projection",
        "events": [],
        "unsupported": ["create", "revise", "comment", "relate", "tombstone"],
        "reason": "The registry owns agent identities and an append-only registry event log, not agent-authored Universal Cards.",
    },
}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _timestamp(value: Any) -> str:
    text = str(value or "").strip()
    if text:
        try:
            parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=timezone.utc)
            return parsed.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")
        except ValueError:
            pass
    return _now()


def _json(value: Any, fallback: Any) -> Any:
    if isinstance(value, (dict, list)):
        return value
    try:
        return json.loads(str(value or ""))
    except (TypeError, ValueError, json.JSONDecodeError):
        return fallback


def _rows(path: Path, sql: str) -> list[Dict[str, Any]]:
    if not path.exists():
        return []
    uri = f"file:{path}?mode=ro"
    try:
        db = sqlite3.connect(uri, uri=True)
        db.row_factory = sqlite3.Row
        return [dict(row) for row in db.execute(sql)]
    except sqlite3.OperationalError:
        # Live writers hold -wal/-shm locks we may not own (e.g. Wisdom Studio
        # runs under its own venv); plain ro fails at query time, so read a
        # consistent snapshot as immutable.
        db = sqlite3.connect(f"file:{path}?mode=ro&immutable=1", uri=True)
        try:
            db.row_factory = sqlite3.Row
            return [dict(row) for row in db.execute(sql)]
        finally:
            db.close()
    finally:
        try:
            db.close()
        except Exception:  # noqa: BLE001
            pass


@dataclass(frozen=True)
class SourceCard:
    local_id: str
    card_type: str
    title: str
    summary: str
    owner: str
    actor: str
    authoritative: Mapping[str, Any]
    created_at: str
    updated_at: str
    source_schema: str
    source_ref: str
    visibility: str = "node"


def load_anvil_cards(path: Path = ANVIL_DB) -> list[SourceCard]:
    result = []
    for row in _rows(path, "SELECT id,card_json,created_at,updated_at FROM cards ORDER BY id"):
        card = _json(row["card_json"], {})
        provenance = card.get("provenance") if isinstance(card.get("provenance"), Mapping) else {}
        result.append(SourceCard(
            local_id=str(row["id"]), card_type=str(card.get("type") or card.get("card_type") or "anvil_card"),
            title=str(card.get("title") or card.get("name") or row["id"]),
            summary=str(card.get("description") or card.get("lore") or ""),
            owner=str(card.get("owner") or provenance.get("owner") or "hapa-anvil-node"),
            actor=str(provenance.get("actor") or card.get("updated_by") or "hapa-anvil-node"),
            authoritative={"native_id": row["id"], "card": card, "forge_provenance": provenance},
            created_at=_timestamp(row["created_at"]), updated_at=_timestamp(row["updated_at"]),
            source_schema="hapa.anvil.card-row.v1", source_ref=f"sqlite://hapa-anvil-node/cards/{row['id']}",
        ))
    return result


def load_lore_cards(path: Path = LORE_DB) -> list[SourceCard]:
    result = []
    for row in _rows(path, "SELECT * FROM lore_entries ORDER BY id"):
        tags = _json(row.get("tags"), [])
        references = _json(row.get("references_json"), [])
        metadata = _json(row.get("metadata_json"), {})
        authoritative = {**row, "tags": tags, "references": references, "metadata": metadata}
        authoritative.pop("references_json", None); authoritative.pop("metadata_json", None)
        result.append(SourceCard(
            local_id=str(row["id"]), card_type=f"lore_{row['type']}", title=str(row["title"]),
            summary=str(row["content"]), owner="hapa-lore-node", actor=str(row["author"]), authoritative=authoritative,
            created_at=_timestamp(row["date_utc"]), updated_at=_timestamp(metadata.get("updated_at") or row["date_utc"]),
            source_schema="hapa.lore.entry.v1", source_ref=f"sqlite://hapa-lore-node/lore_entries/{row['id']}",
        ))
    return result


def load_second_brain_cards(path: Path = settings.DEFAULT_SECOND_BRAIN_DB) -> list[SourceCard]:
    result = []
    turn_sql = """SELECT c.*,t.platform,t.thread_id,t.model_slug,t.turn_type,t.objective,t.hapa_relevance_score
      FROM hapa_turn_cards c JOIN ai_chat_turns t ON t.turn_id=c.turn_id ORDER BY c.card_id"""
    for row in _rows(path, turn_sql):
        authoritative = dict(row)
        for field in ("tags_json", "metadata_json"):
            authoritative[field.removesuffix("_json")] = _json(authoritative.pop(field, None), [] if field == "tags_json" else {})
        result.append(SourceCard(
            local_id=f"turn-card/{row['card_id']}", card_type=str(row["card_type"]), title=str(row["title"]),
            summary=str(row.get("objective") or row.get("model_response_excerpt") or ""), owner="hapa-second-brain",
            actor=str(row.get("model_slug") or row.get("platform") or "hapa-second-brain"), authoritative=authoritative,
            created_at=_timestamp(row["created_at"]), updated_at=_timestamp(row["updated_at"]),
            source_schema="hapa.second-brain.turn-card.v1", source_ref=f"second-brain://turn-cards/{row['card_id']}", visibility="private",
        ))
    for row in _rows(path, "SELECT * FROM turn_wisdom_cards ORDER BY wisdom_card_id"):
        authoritative = dict(row)
        for field in ("source_turn_ids_json", "learning_link_ids_json", "result_link_ids_json", "tags_json"):
            authoritative[field.removesuffix("_json")] = _json(authoritative.pop(field, None), [])
        result.append(SourceCard(
            local_id=f"wisdom-card/{row['wisdom_card_id']}", card_type=str(row["card_type"]), title=str(row["title"]),
            summary=str(row["teaching_summary"]), owner="hapa-second-brain", actor="hapa-second-brain-lineage",
            authoritative=authoritative, created_at=_timestamp(row["created_at"]), updated_at=_timestamp(row["updated_at"]),
            source_schema="hapa.second-brain.wisdom-card.v1", source_ref=f"second-brain://wisdom-cards/{row['wisdom_card_id']}", visibility="private",
        ))
    return result


def load_wisdom_studio_cards(path: Path = WISDOM_STUDIO_DB) -> list[SourceCard]:
    result = []
    for row in _rows(path, "SELECT * FROM cards ORDER BY id"):
        authoritative = dict(row)
        result.append(SourceCard(
            local_id=f"studio-card/{row['id']}", card_type=f"studio_{row['kind']}",
            title=str(row["name"]), summary=str(row.get("deck") or ""),
            owner="hapa-wisdom-studio", actor="hapa-wisdom-studio",
            authoritative=authoritative,
            created_at=_timestamp(row["created_at"]), updated_at=_timestamp(row["updated_at"]),
            source_schema="hapa.wisdom-studio.card-row.v1", source_ref=f"sqlite://hapa-wisdom-studio/cards/{row['id']}",
            visibility="private",
        ))
    return result


def load_agent_note_cards(path: Path = settings.DEFAULT_SECOND_BRAIN_DB) -> list[SourceCard]:
    result = []
    for row in _rows(path, "SELECT * FROM agent_notes ORDER BY note_id"):
        authoritative = dict(row)
        authoritative["provenance"] = _json(authoritative.pop("provenance_json", None), {})
        result.append(SourceCard(
            local_id=str(row["note_id"]), card_type=f"agent_note_{row['note_type']}",
            title=f"{row['agent_name']}: {row['note_type']} for {row['target_id']}", summary=str(row["body_md"]),
            owner=str(row["agent_name"]), actor=str(row["agent_name"]), authoritative=authoritative,
            created_at=_timestamp(row["created_at"]), updated_at=_timestamp(row["created_at"]),
            source_schema="hapa.second-brain.agent-note.v1", source_ref=f"second-brain://agent-notes/{row['note_id']}", visibility="private",
        ))
    return result


def _head(adapter: OriginCardAdapter, card_id: str) -> Optional[sqlite3.Row]:
    return adapter.db.execute("""SELECT s.*,o.event_digest FROM source_cards s
      LEFT JOIN card_outbox o ON o.event_id=s.last_event_id WHERE s.card_id=?""", (card_id,)).fetchone()


def _source_payload(card: SourceCard, *, present: bool = True) -> Dict[str, Any]:
    return {"present": present, "source_digest": content_digest(card.authoritative), "source": dict(card.authoritative)}


def reconcile_origin(origin_node: str, cards: Iterable[SourceCard], path: Path) -> Dict[str, Any]:
    adapter = OriginCardAdapter(path, origin_node)
    desired = sorted(cards, key=lambda item: item.local_id)
    seen: set[str] = set()
    created = revised = tombstoned = unchanged = quarantined = 0
    try:
        for card in desired:
            card_id = canonical_global_id(origin_node, card.local_id)
            if card_id in seen:
                adapter.record_unpaired_source_mutation(card_id, 1, {"collision": card.local_id})
                quarantined += 1
                continue
            seen.add(card_id)
            head = _head(adapter, card_id)
            source = _source_payload(card)
            previous = _json(head["source_payload"], {}) if head else {}
            if head and previous.get("source_digest") == source["source_digest"] and previous.get("present", True):
                unchanged += 1
                continue
            sequence = adapter.db.execute("SELECT coalesce(max(origin_sequence),0)+1 FROM card_outbox").fetchone()[0]
            revision = int(head["revision"] if head else 0) + 1
            envelope = normalize_card(
                origin_node=origin_node, origin_local_id=card.local_id, authoritative=card.authoritative,
                card_type=card.card_type, title=card.title, summary=card.summary, owner=card.owner, actor=card.actor,
                truth_state="origin-observed", visibility=card.visibility, revision=revision,
                origin_created_at=card.created_at, origin_updated_at=card.updated_at, acknowledged_at=_now(),
                source_schema=card.source_schema, source_ref=card.source_ref,
                previous_event_digest=head["event_digest"] if head else None,
            )
            event = make_card_event(
                event_type="card.created" if not head else "card.revised", card_id=card_id,
                origin_node=origin_node, origin_sequence=sequence, lamport=sequence,
                actor_id=card.actor, actor_type="agent" if origin_node.endswith("agent-notes") else "service",
                expected_revision=revision - 1, previous_event_digest=head["event_digest"] if head else None,
                payload={"card": envelope}, occurred_at=card.updated_at, received_at=_now(),
                correlation_id=f"fleet-origin-reconcile:{origin_node}:{card.local_id}",
                causation_id=head["last_event_id"] if head else None, visibility=card.visibility,
            )
            adapter.commit_mutation(event, source)
            if head: revised += 1
            else: created += 1
        active = adapter.db.execute("SELECT card_id,revision,last_event_id,source_payload FROM source_cards ORDER BY card_id").fetchall()
        for head in active:
            previous = _json(head["source_payload"], {})
            if head["card_id"] in seen or not previous.get("present", True):
                continue
            sequence = adapter.db.execute("SELECT coalesce(max(origin_sequence),0)+1 FROM card_outbox").fetchone()[0]
            prior = adapter.db.execute("SELECT event_digest FROM card_outbox WHERE event_id=?", (head["last_event_id"],)).fetchone()
            event = make_card_event(
                event_type="card.tombstoned", card_id=head["card_id"], origin_node=origin_node,
                origin_sequence=sequence, lamport=sequence, actor_id=origin_node, actor_type="service",
                expected_revision=int(head["revision"]), previous_event_digest=prior["event_digest"],
                payload={"reason":"absent from authoritative source snapshot"}, occurred_at=_now(), received_at=_now(),
                correlation_id=f"fleet-origin-reconcile:{origin_node}:tombstone", causation_id=head["last_event_id"], visibility="private",
            )
            adapter.commit_mutation(event, {**previous, "present":False})
            tombstoned += 1
        result = {"ok":quarantined == 0, "origin_node":origin_node, "source_count":len(desired),
                  "created":created,"revised":revised,"tombstoned":tombstoned,"unchanged":unchanged,
                  "quarantined":quarantined,"health":adapter.health()}
        return result
    finally:
        adapter.close()


def reconcile_all(root: Optional[Path] = None) -> Dict[str, Any]:
    output = root or (settings.DATA_DIR / "fleet-origins")
    output.mkdir(parents=True, exist_ok=True)
    runs = [
        reconcile_origin("hapa-anvil-node", load_anvil_cards(), output / "hapa-anvil-node.sqlite3"),
        reconcile_origin("hapa-lore-node", load_lore_cards(), output / "hapa-lore-node.sqlite3"),
        reconcile_origin("hapa-second-brain", load_second_brain_cards(), output / "hapa-second-brain.sqlite3"),
        reconcile_origin("hapa-second-brain-agent-notes", load_agent_note_cards(), output / "hapa-second-brain-agent-notes.sqlite3"),
        reconcile_origin("hapa-wisdom-studio", load_wisdom_studio_cards(), output / "hapa-wisdom-studio.sqlite3"),
    ]
    read_only_profiles = {
        "hapa-worldbuilding-wiki": {**PROFILES["hapa-worldbuilding-wiki"], "available":WIKI_ROOT.exists()},
        "hapa-agent-registry-node": {**PROFILES["hapa-agent-registry-node"], "available":AGENT_REGISTRY_DB.exists()},
    }
    return {"ok":all(run["ok"] for run in runs) and all(p["available"] for p in read_only_profiles.values()),
            "schema":"hapa.overwind.fleet-origin-reconciliation.v1", "root":str(output), "runs":runs,
            "profiles":PROFILES, "read_only_profiles":read_only_profiles}


def upload_all(base_url: str, token: str, root: Optional[Path] = None, batch_size: int = 50) -> Dict[str, Any]:
    output = root or (settings.DATA_DIR / "fleet-origins")
    reports = []
    for origin_node in ("hapa-anvil-node", "hapa-lore-node", "hapa-second-brain", "hapa-second-brain-agent-notes", "hapa-wisdom-studio"):
        adapter = OriginCardAdapter(output / f"{origin_node}.sqlite3", origin_node)
        batches = acknowledged = 0
        try:
            while adapter.health()["pending_count"]:
                result = adapter.upload_http(base_url, token, limit=batch_size, timeout=120)
                batches += 1; acknowledged += int(result["acknowledged"])
                if not result["ok"]:
                    break
            health = adapter.health()
            reports.append({"origin_node":origin_node,"ok":health["pending_count"] == 0,"batches":batches,
                            "acknowledged":acknowledged,"health":health})
        finally:
            adapter.close()
    return {"ok":all(report["ok"] for report in reports), "reports":reports}
