from __future__ import annotations

import hashlib
import json
import mimetypes
import re
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List

from . import VERSION
from . import settings

VIDEO_EXTS = {".mp4", ".mov", ".webm", ".m4v"}
IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg"}
PRIVATE_REF_MARKERS = ("/Users/", "/private/var/", "/var/folders/", "file:///")
FILE_URI_RE = re.compile(r"file://[^\s\]})>\"']+")
LOCAL_PATH_RE = re.compile(r"(?:~|/Users|/private/var|/var/folders|/Volumes|/tmp|/opt/homebrew|/Applications|/System|/Library)(?:/[^\s\]})>\"']*)?")


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def sha1_text(text: str) -> str:
    return hashlib.sha1(text.encode("utf-8", errors="ignore")).hexdigest()


def stable_id(prefix: str, *parts: Any) -> str:
    raw = "|".join(str(p) for p in parts if p is not None)
    return f"{prefix}-{sha1_text(raw)[:16]}"


def file_fingerprint(path: Path, *, bytes_limit: int = 1024 * 1024) -> Dict[str, Any]:
    try:
        stat = path.stat()
    except OSError:
        return {"exists": False, "bytes": 0, "sha256": ""}
    digest = hashlib.sha256()
    try:
        with path.open("rb") as handle:
            remaining = bytes_limit
            while remaining > 0:
                chunk = handle.read(min(65536, remaining))
                if not chunk:
                    break
                digest.update(chunk)
                remaining -= len(chunk)
    except OSError:
        return {"exists": True, "bytes": stat.st_size, "sha256": ""}
    return {"exists": True, "bytes": stat.st_size, "sha256": digest.hexdigest(), "mtime": stat.st_mtime}


def read_json(path: Path) -> Dict[str, Any]:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}


def parse_json_field(value: Any, default: Any = None) -> Any:
    if value is None or value == "":
        return [] if default is None else default
    if isinstance(value, (dict, list)):
        return value
    try:
        return json.loads(str(value))
    except json.JSONDecodeError:
        return [] if default is None else default


def compact_text(value: Any, *, limit: int = 700) -> str:
    text = " ".join(str(value or "").split())
    if len(text) <= limit:
        return text
    return text[: max(0, limit - 3)].rstrip() + "..."


def redact_private_refs(value: Any) -> str:
    text = str(value or "")
    if not text:
        return ""
    text = FILE_URI_RE.sub("[local-file-ref]", text)
    text = LOCAL_PATH_RE.sub("[local-path]", text)
    return " ".join(text.split())


def public_excerpt(value: Any, *, limit: int = 700) -> str:
    return compact_text(redact_private_refs(value), limit=limit)


def public_value(value: Any) -> Any:
    if isinstance(value, dict):
        return {str(key): public_value(nested) for key, nested in value.items()}
    if isinstance(value, list):
        return [public_value(item) for item in value]
    if isinstance(value, tuple):
        return [public_value(item) for item in value]
    if isinstance(value, str):
        return redact_private_refs(value)
    return value


def contains_private_ref(value: Any) -> bool:
    if isinstance(value, dict):
        return any(contains_private_ref(item) for item in value.values())
    if isinstance(value, (list, tuple)):
        return any(contains_private_ref(item) for item in value)
    if value is None:
        return False
    text = str(value)
    return any(marker in text for marker in PRIVATE_REF_MARKERS)


def source_record(source_id: str, node: str, source_type: str, path: Path) -> Dict[str, Any]:
    fp = file_fingerprint(path, bytes_limit=512 * 1024) if path.is_file() else {"sha256": "", "bytes": 0, "exists": path.exists()}
    return {
        "id": source_id,
        "node": node,
        "source_type": source_type,
        "path": str(path),
        "adapter_version": VERSION,
        "source_hash": fp.get("sha256", ""),
        "last_seen_at": now_iso(),
        "sync_state": {"exists": fp.get("exists", False), "bytes": fp.get("bytes", 0)},
    }


def media_entity(source_id: str, path_value: Any, owner_entity_id: str = "") -> Dict[str, Any] | None:
    if not path_value:
        return None
    path = Path(str(path_value)).expanduser()
    if not path.is_absolute():
        # Keep unresolved relative paths as provenance but do not claim file stats.
        path_abs = path
    else:
        path_abs = path
    ext = path_abs.suffix.lower()
    if ext and ext not in VIDEO_EXTS and ext not in IMAGE_EXTS:
        return None
    fp = file_fingerprint(path_abs) if path_abs.is_file() else {"exists": False, "bytes": 0, "sha256": ""}
    media_id = stable_id("media", source_id, str(path_value), owner_entity_id)
    return {
        "id": media_id,
        "entity_id": owner_entity_id,
        "source_id": source_id,
        "path": str(path_value),
        "mime_type": mimetypes.guess_type(str(path_value))[0] or "",
        "sha256": fp.get("sha256", ""),
        "byte_size": fp.get("bytes", 0),
        "provenance": {"source_id": source_id, "exists": fp.get("exists", False)},
    }


def collect_path_values(value: Any) -> Iterable[str]:
    if isinstance(value, dict):
        for key, nested in value.items():
            lk = str(key).lower()
            if lk in {"path", "filepath", "file", "url", "src", "thumbnail", "thumbnailsource"} and isinstance(nested, str):
                yield nested
            else:
                yield from collect_path_values(nested)
    elif isinstance(value, list):
        for item in value:
            yield from collect_path_values(item)


def entity(entity_type: str, source_id: str, local_id: str, title: str, summary: str, snapshot: Dict[str, Any]) -> Dict[str, Any]:
    eid = stable_id("ent", source_id, entity_type, local_id)
    public_title = public_excerpt(title or str(local_id), limit=700)
    public_summary = public_excerpt(summary or "", limit=1200)
    public_snapshot = public_value(snapshot)
    return {
        "id": eid,
        "entity_type": entity_type,
        "source_id": source_id,
        "source_local_id": str(local_id),
        "title": public_title,
        "summary": public_summary,
        "search_text": public_excerpt(" ".join(str(x or "") for x in [public_title, public_summary, public_snapshot.get("primaryName"), public_snapshot.get("name"), public_snapshot.get("aliases")]), limit=4000),
        "provenance": {"source_id": source_id, "confidence": "verified_from_source_file"},
        "snapshot": public_snapshot,
        "updated_at": now_iso(),
    }


def edge(edge_type: str, source_id: str, from_id: str, to_id: str, confidence: str = "verified") -> Dict[str, Any]:
    return {
        "id": stable_id("edge", edge_type, from_id, to_id),
        "edge_type": edge_type,
        "from_entity_id": from_id,
        "to_entity_id": to_id,
        "confidence": confidence,
        "provenance": {"source_id": source_id},
    }


def adapt_avatar_dashboard(index_path: Path = settings.DEFAULT_AVATAR_DASHBOARD_INDEX) -> Dict[str, Any]:
    source_id = "avatar-dashboard-index"
    data = read_json(index_path)
    entities: List[Dict[str, Any]] = []
    media: List[Dict[str, Any]] = []
    edges: List[Dict[str, Any]] = []
    for item in data.get("avatars", []) if isinstance(data.get("avatars"), list) else []:
        local_id = item.get("id") or item.get("name") or stable_id("avatar", json.dumps(item, sort_keys=True)[:1000])
        title = item.get("name") or item.get("primaryName") or str(local_id)
        summary = item.get("summary") or item.get("dossierText") or item.get("imageTextSummary") or ""
        ent = entity("avatar", source_id, local_id, title, summary, item)
        entities.append(ent)
        for path_value in collect_path_values(item):
            m = media_entity(source_id, path_value, ent["id"])
            if m:
                media.append(m)
                media_ent = entity("media", source_id, m["id"], Path(m["path"]).name, "Avatar Dashboard media asset", m)
                entities.append(media_ent)
                edges.append(edge("avatar_has_media", source_id, ent["id"], media_ent["id"]))
    return {"sources": [source_record(source_id, "hapa-avatar-dashboard", "avatar-index", index_path)], "entities": entities, "edges": edges, "media": media}


def adapt_avatar_builder_avatar_store(store_path: Path = settings.DEFAULT_AVATAR_BUILDER_STORE) -> Dict[str, Any]:
    source_id = "avatar-builder-avatar-store"
    data = read_json(store_path)
    entities: List[Dict[str, Any]] = []
    media: List[Dict[str, Any]] = []
    edges: List[Dict[str, Any]] = []
    for item in data.get("avatars", []) if isinstance(data.get("avatars"), list) else []:
        local_id = item.get("id") or item.get("primaryName") or stable_id("builder-avatar", json.dumps(item, sort_keys=True)[:1000])
        title = item.get("primaryName") or item.get("name") or str(local_id)
        summary = item.get("summary") or item.get("operatorNotes") or ""
        ent = entity("avatar", source_id, local_id, title, summary, item)
        entities.append(ent)
        for path_value in collect_path_values(item):
            m = media_entity(source_id, path_value, ent["id"])
            if m:
                media.append(m)
                media_ent = entity("media", source_id, m["id"], Path(m["path"]).name, "Avatar Builder media asset", m)
                entities.append(media_ent)
                edges.append(edge("avatar_has_media", source_id, ent["id"], media_ent["id"]))
    return {"sources": [source_record(source_id, "hapa-avatar-builder", "avatar-store", store_path)], "entities": entities, "edges": edges, "media": media}


def adapt_avatar_builder_scene_store(scene_path: Path = settings.DEFAULT_AVATAR_BUILDER_SCENE_STORE) -> Dict[str, Any]:
    source_id = "avatar-builder-scene-store"
    data = read_json(scene_path)
    entities: List[Dict[str, Any]] = []
    media: List[Dict[str, Any]] = []
    edges: List[Dict[str, Any]] = []
    place_entities: Dict[str, str] = {}
    for item in data.get("places", []) if isinstance(data.get("places"), list) else []:
        local_id = item.get("id") or item.get("name") or stable_id("place", json.dumps(item, sort_keys=True)[:1000])
        ent = entity("place", source_id, local_id, item.get("name") or str(local_id), item.get("summary") or "", item)
        entities.append(ent)
        place_entities[str(local_id)] = ent["id"]
    for item in data.get("scenes", []) if isinstance(data.get("scenes"), list) else []:
        local_id = item.get("id") or item.get("name") or stable_id("scene", json.dumps(item, sort_keys=True)[:1000])
        ent = entity("scene", source_id, local_id, item.get("name") or item.get("title") or str(local_id), item.get("summary") or item.get("description") or "", item)
        entities.append(ent)
        place_id = item.get("placeId") or item.get("place_id")
        if place_id and str(place_id) in place_entities:
            edges.append(edge("scene_in_place", source_id, ent["id"], place_entities[str(place_id)]))
        for avatar_id in item.get("avatarIds", []) if isinstance(item.get("avatarIds"), list) else []:
            avatar_ent_id = stable_id("ent", "avatar-builder-avatar-store", "avatar", avatar_id)
            edges.append(edge("scene_has_avatar", source_id, ent["id"], avatar_ent_id, "source_reference"))
        for path_value in collect_path_values(item):
            m = media_entity(source_id, path_value, ent["id"])
            if m:
                media.append(m)
                media_ent = entity("media", source_id, m["id"], Path(m["path"]).name, "Avatar Builder scene media asset", m)
                entities.append(media_ent)
                edges.append(edge("scene_has_media", source_id, ent["id"], media_ent["id"]))
    return {"sources": [source_record(source_id, "hapa-avatar-builder", "scene-store", scene_path)], "entities": entities, "edges": edges, "media": media}


def adapt_avatar_agent_contract(contract_path: Path = settings.DEFAULT_AVATAR_AGENT_CONTRACT) -> Dict[str, Any]:
    source_id = "second-brain-avatar-agent-contract"
    data = read_json(contract_path)
    entities: List[Dict[str, Any]] = []
    edges: List[Dict[str, Any]] = []
    if not isinstance(data, dict):
        data = {}

    seen_entities: set[str] = set()

    def add_entity(row: Dict[str, Any]) -> Dict[str, Any]:
        if row["id"] not in seen_entities:
            entities.append(row)
            seen_entities.add(row["id"])
        return row

    source = source_record(source_id, "hapa-second-brain", "avatar-agent-contract", contract_path)
    for item in data.get("archetypes", []) if isinstance(data.get("archetypes"), list) else []:
        slug = item.get("slug") or item.get("label") or stable_id("avatar-agent", json.dumps(item, sort_keys=True)[:1000])
        label = item.get("label") or str(slug)
        summary = item.get("description") or ""
        archetype_ent = add_entity(entity("agent_archetype", source_id, slug, label, summary, item))

        prompt_path = item.get("prompt_path")
        if prompt_path:
            prompt_ent = add_entity(
                entity(
                    "prompt_contract",
                    source_id,
                    f"{slug}:prompt:{prompt_path}",
                    Path(str(prompt_path)).name,
                    f"Prompt contract for {label}",
                    {"path": prompt_path, "archetype": slug, "source_prompt": item.get("source_prompt")},
                )
            )
            edges.append(edge("agent_archetype_uses_prompt", source_id, archetype_ent["id"], prompt_ent["id"]))

        schema_path = item.get("output_schema_path")
        if schema_path:
            schema_ent = add_entity(
                entity(
                    "schema",
                    source_id,
                    f"{slug}:schema:{schema_path}",
                    Path(str(schema_path)).name,
                    f"Output JSON schema for {label}",
                    {"path": schema_path, "archetype": slug, "required_outputs": item.get("required_outputs")},
                )
            )
            edges.append(edge("agent_archetype_emits_schema", source_id, archetype_ent["id"], schema_ent["id"]))

        for binding in item.get("harness_bindings", []) if isinstance(item.get("harness_bindings"), list) else []:
            harness_key = binding.get("harness_key") or binding.get("harness_id") or stable_id("harness", binding)
            harness_ent = add_entity(
                entity(
                    "harness",
                    source_id,
                    harness_key,
                    binding.get("harness_label") or str(harness_key),
                    binding.get("role") or "Avatar-agent harness binding",
                    binding,
                )
            )
            edges.append(edge("agent_archetype_uses_harness", source_id, archetype_ent["id"], harness_ent["id"]))

        for target in item.get("persistence_targets", []) if isinstance(item.get("persistence_targets"), list) else []:
            local_id = f"{slug}:persistence:{target.get('target') or target.get('path_or_table')}"
            target_ent = add_entity(
                entity(
                    "persistence_target",
                    source_id,
                    local_id,
                    target.get("target") or "persistence target",
                    target.get("mode") or "",
                    target,
                )
            )
            edges.append(edge("agent_archetype_writes_persistence_target", source_id, archetype_ent["id"], target_ent["id"]))

    return {"sources": [source], "entities": entities, "edges": edges, "media": []}


def adapt_second_brain_hapa_turns(db_path: Path = settings.DEFAULT_SECOND_BRAIN_DB) -> Dict[str, Any]:
    source_id = "second-brain-hapa-turns"
    source = source_record(source_id, "hapa-second-brain", "sqlite-hapa-turns", db_path)
    entities: List[Dict[str, Any]] = []
    edges: List[Dict[str, Any]] = []
    if not db_path.is_file():
        source["sync_state"].update({"ok": False, "error": "second_brain_db_not_found"})
        return {"sources": [source], "entities": entities, "edges": edges, "media": []}

    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    try:
        counts = {
            "threads": conn.execute("SELECT COUNT(*) FROM ai_chat_threads").fetchone()[0],
            "turns": conn.execute("SELECT COUNT(*) FROM ai_chat_turns").fetchone()[0],
            "turn_cards": conn.execute("SELECT COUNT(*) FROM hapa_turn_cards").fetchone()[0],
            "turn_result_links": conn.execute("SELECT COUNT(*) FROM turn_result_links").fetchone()[0],
            "turn_learning_links": conn.execute("SELECT COUNT(*) FROM turn_learning_links").fetchone()[0],
            "wisdom_cards": conn.execute("SELECT COUNT(*) FROM turn_wisdom_cards").fetchone()[0],
        }
        source["sync_state"].update({"ok": True, **counts})

        learning_summary: Dict[str, Dict[str, Any]] = {}
        for row in conn.execute(
            """
            SELECT turn_id, source_type, source_id, source_title, relation_type, score
            FROM turn_learning_links
            ORDER BY score DESC, source_title
            """
        ):
            bucket = learning_summary.setdefault(row["turn_id"], {"count": 0, "top": []})
            bucket["count"] += 1
            if len(bucket["top"]) < 8:
                bucket["top"].append(
                    {
                        "source_type": row["source_type"],
                        "source_id": row["source_id"],
                        "title": public_excerpt(row["source_title"], limit=420),
                        "relation_type": row["relation_type"],
                        "score": row["score"],
                    }
                )

        thread_entities: Dict[str, str] = {}
        for row in conn.execute(
            """
            SELECT thread_id, platform, external_thread_id, source_id, title, model_display,
                   created_at_source, updated_at_source, source_path, source_link,
                   message_count, turn_count, metadata_json, updated_at
            FROM ai_chat_threads
            ORDER BY platform, updated_at_source DESC, thread_id
            """
        ):
            title = public_excerpt(row["title"] or f"{row['platform']} thread {row['thread_id']}", limit=420)
            summary = f"{row['platform']} thread with {row['turn_count']} turns and {row['message_count']} messages"
            snapshot = {
                "thread_id": row["thread_id"],
                "platform": row["platform"],
                "external_thread_id": row["external_thread_id"],
                "source_id": row["source_id"],
                "model_display": row["model_display"],
                "created_at_source": row["created_at_source"],
                "updated_at_source": row["updated_at_source"],
                "source_path": row["source_path"],
                "source_link": row["source_link"],
                "message_count": row["message_count"],
                "turn_count": row["turn_count"],
                "metadata": parse_json_field(row["metadata_json"], {}),
            }
            ent = entity("hapa_thread", source_id, row["thread_id"], title, summary, snapshot)
            ent["updated_at"] = row["updated_at"] or ent["updated_at"]
            ent["search_text"] = public_excerpt(" ".join(str(x or "") for x in [ent["title"], ent["summary"], row["platform"], row["model_display"]]), limit=4000)
            entities.append(ent)
            thread_entities[row["thread_id"]] = ent["id"]

        turn_entities: Dict[str, str] = {}
        for row in conn.execute(
            """
            SELECT turn_id, thread_id, platform, turn_index, previous_turn_id, next_turn_id,
                   turn_started_at, turn_completed_at, user_text, model_response_summary,
                   model_response_excerpt, full_response_ref, model_slug, objective, turn_type,
                   topic_labels_json, knowledge_labels_json, decision_summary, work_summary,
                   reusable_insight, personality_signal, taste_signal, skill_signal,
                   relationship_signal, hapa_relevance_score, metadata_json, updated_at
            FROM ai_chat_turns
            ORDER BY thread_id, turn_index
            """
        ):
            topic_labels = parse_json_field(row["topic_labels_json"], [])
            knowledge_labels = parse_json_field(row["knowledge_labels_json"], [])
            learning = learning_summary.get(row["turn_id"], {"count": 0, "top": []})
            title = public_excerpt(row["objective"] or f"{row['platform']} turn {row['turn_index']}", limit=180)
            summary = public_excerpt(
                row["model_response_summary"] or row["work_summary"] or row["decision_summary"] or row["model_response_excerpt"],
                limit=520,
            )
            snapshot = {
                "turn_id": row["turn_id"],
                "thread_id": row["thread_id"],
                "platform": row["platform"],
                "turn_index": row["turn_index"],
                "previous_turn_id": row["previous_turn_id"],
                "next_turn_id": row["next_turn_id"],
                "turn_started_at": row["turn_started_at"],
                "turn_completed_at": row["turn_completed_at"],
                "user_prompt_excerpt": public_excerpt(row["user_text"], limit=700),
                "model_response_excerpt": public_excerpt(row["model_response_excerpt"], limit=700),
                "full_response_ref": public_excerpt(row["full_response_ref"], limit=420),
                "model_slug": row["model_slug"],
                "objective": public_excerpt(row["objective"], limit=520),
                "turn_type": row["turn_type"],
                "topic_labels": topic_labels,
                "knowledge_labels": knowledge_labels,
                "decision_summary": public_excerpt(row["decision_summary"], limit=520),
                "work_summary": public_excerpt(row["work_summary"], limit=520),
                "reusable_insight": public_excerpt(row["reusable_insight"], limit=520),
                "personality_signal": public_excerpt(row["personality_signal"], limit=360),
                "taste_signal": public_excerpt(row["taste_signal"], limit=360),
                "skill_signal": public_excerpt(row["skill_signal"], limit=520),
                "relationship_signal": public_excerpt(row["relationship_signal"], limit=360),
                "hapa_relevance_score": row["hapa_relevance_score"],
                "learning_link_count": learning["count"],
                "top_learning_links": learning["top"],
                "metadata": parse_json_field(row["metadata_json"], {}),
            }
            ent = entity("hapa_turn", source_id, row["turn_id"], title, summary, snapshot)
            ent["updated_at"] = row["updated_at"] or ent["updated_at"]
            ent["provenance"] = {
                "source_id": source_id,
                "confidence": "verified_from_second_brain_sqlite",
                "raw_response_policy": "full assistant_text remains in Second Brain; Overwind projection stores compact excerpts and refs",
            }
            public_snapshot = ent["snapshot"]
            ent["search_text"] = public_excerpt(" ".join(
                str(x or "")
                for x in [
                    ent["title"],
                    ent["summary"],
                    public_snapshot["user_prompt_excerpt"],
                    public_snapshot["model_response_excerpt"],
                    public_snapshot["reusable_insight"],
                    public_snapshot["skill_signal"],
                    " ".join(map(str, topic_labels)),
                    " ".join(map(str, knowledge_labels)),
                    " ".join(str(link.get("title") or "") for link in learning["top"]),
                ]
            ), limit=6000)
            entities.append(ent)
            turn_entities[row["turn_id"]] = ent["id"]
            thread_entity_id = thread_entities.get(row["thread_id"])
            if thread_entity_id:
                edges.append(edge("thread_has_turn", source_id, thread_entity_id, ent["id"]))
            if row["previous_turn_id"]:
                previous_id = stable_id("ent", source_id, "hapa_turn", row["previous_turn_id"])
                edges.append(edge("turn_follows_turn", source_id, ent["id"], previous_id, "source_reference"))

        card_entities: Dict[str, str] = {}
        for row in conn.execute(
            """
            SELECT card_id, turn_id, title, card_type, card_order, image_prompt,
                   prompt_style, tags_json, source_ref, metadata_json, updated_at
            FROM hapa_turn_cards
            ORDER BY card_order, updated_at DESC, card_id
            """
        ):
            tags = parse_json_field(row["tags_json"], [])
            snapshot = {
                "card_id": row["card_id"],
                "turn_id": row["turn_id"],
                "card_type": row["card_type"],
                "card_order": row["card_order"],
                "image_prompt": public_excerpt(row["image_prompt"], limit=900),
                "prompt_style": row["prompt_style"],
                "tags": tags,
                "source_ref": public_excerpt(row["source_ref"], limit=420),
                "metadata": parse_json_field(row["metadata_json"], {}),
            }
            ent = entity("hapa_turn_card", source_id, row["card_id"], row["title"], public_excerpt(row["image_prompt"], limit=520), snapshot)
            ent["updated_at"] = row["updated_at"] or ent["updated_at"]
            ent["search_text"] = public_excerpt(" ".join(str(x or "") for x in [ent["title"], row["card_type"], ent["snapshot"].get("image_prompt"), row["prompt_style"], " ".join(map(str, tags))]), limit=6000)
            entities.append(ent)
            card_entities[row["card_id"]] = ent["id"]
            turn_entity_id = turn_entities.get(row["turn_id"])
            if turn_entity_id:
                edges.append(edge("turn_compressed_into_card", source_id, turn_entity_id, ent["id"]))

        for row in conn.execute(
            """
            SELECT turn_id, result_id, relation_type, score
            FROM turn_result_links
            WHERE result_type = 'hapa_turn_card'
            """
        ):
            turn_entity_id = turn_entities.get(row["turn_id"])
            card_entity_id = card_entities.get(row["result_id"])
            if turn_entity_id and card_entity_id:
                edges.append(edge(row["relation_type"] or "turn_result_link", source_id, turn_entity_id, card_entity_id, f"score:{row['score']}"))

        for row in conn.execute(
            """
            SELECT wisdom_card_id, title, card_type, teaching_summary, principle,
                   why_it_matters, prompt_text, source_turn_ids_json, learning_link_ids_json,
                   result_link_ids_json, tags_json, score, updated_at
            FROM turn_wisdom_cards
            ORDER BY score DESC, title
            """
        ):
            source_turn_ids = parse_json_field(row["source_turn_ids_json"], [])
            tags = parse_json_field(row["tags_json"], [])
            snapshot = {
                "wisdom_card_id": row["wisdom_card_id"],
                "card_type": row["card_type"],
                "teaching_summary": public_excerpt(row["teaching_summary"], limit=700),
                "principle": public_excerpt(row["principle"], limit=520),
                "why_it_matters": public_excerpt(row["why_it_matters"], limit=520),
                "prompt_text": public_excerpt(row["prompt_text"], limit=700),
                "source_turn_ids": source_turn_ids,
                "learning_link_ids": parse_json_field(row["learning_link_ids_json"], []),
                "result_link_ids": parse_json_field(row["result_link_ids_json"], []),
                "tags": tags,
                "score": row["score"],
            }
            ent = entity("hapa_wisdom_card", source_id, row["wisdom_card_id"], row["title"], public_excerpt(row["teaching_summary"], limit=520), snapshot)
            ent["updated_at"] = row["updated_at"] or ent["updated_at"]
            ent["search_text"] = public_excerpt(" ".join(str(x or "") for x in [ent["title"], row["card_type"], ent["snapshot"].get("teaching_summary"), ent["snapshot"].get("principle"), ent["snapshot"].get("why_it_matters"), ent["snapshot"].get("prompt_text"), " ".join(map(str, tags))]), limit=6000)
            entities.append(ent)
            for turn_id in source_turn_ids:
                turn_entity_id = turn_entities.get(str(turn_id))
                if turn_entity_id:
                    edges.append(edge("turn_supports_wisdom_card", source_id, turn_entity_id, ent["id"], "computed_lineage"))
    finally:
        conn.close()

    return {"sources": [source], "entities": entities, "edges": edges, "media": []}


def collect_all() -> Dict[str, Any]:
    parts = [
        adapt_avatar_dashboard(),
        adapt_avatar_builder_avatar_store(),
        adapt_avatar_builder_scene_store(),
        adapt_avatar_agent_contract(),
        adapt_second_brain_hapa_turns(),
    ]
    out = {"sources": [], "entities": [], "edges": [], "media": []}
    seen = {"sources": set(), "entities": set(), "edges": set(), "media": set()}
    for part in parts:
        for key in out:
            for item in part.get(key, []):
                item_id = item.get("id") or stable_id(key, json.dumps(item, sort_keys=True))
                if item_id in seen[key]:
                    continue
                seen[key].add(item_id)
                out[key].append(item)
    out["summary"] = {key: len(out[key]) for key in ["sources", "entities", "edges", "media"]}
    out["generated_at"] = now_iso()
    return out
