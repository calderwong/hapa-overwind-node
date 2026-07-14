#!/usr/bin/env python3
from __future__ import annotations

import hashlib
import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path


HOME = Path.home()
AVATAR_BUILDER = Path("/Users/calderwong/Desktop/hapa-avatar-builder")
DEV_PROTO_DB = HOME / "Library/Application Support/hapa-ag/persistence.db"
WIKI_CARDS = Path("/Users/calderwong/Desktop/Hapa_Worldbuilding_Wiki/Cards/Hapa Dev Proto Cards/Cards")
CATALOG_ROOT = Path("/Users/calderwong/Desktop/hapa-catalog-node")
CATALOG_DB = HOME / "Library/Application Support/HapaCatalog/data/hapa-catalog.db"
SECOND_BRAIN_DB = Path(
    "/Users/calderwong/Documents/Codex/2026-05-25/can-you-grab-my-1-amazon/"
    "hapa_second_brain/hapa_second_brain.db"
)
ANVIL_DB = Path("/Users/calderwong/Desktop/hapa-anvil-node/data/hapa_anvil_node.sqlite3")
LORE_ROOT = Path("/Users/calderwong/Desktop/hapa-lore-node/data/lore")
LANCE_DATASETS = Path("/Users/calderwong/Desktop/hapa-lance-node/data/datasets")
OVERWIND_PROJECTION = HOME / ".hapa-overwind/projection.json"


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def canonical_digest(value) -> str:
    encoded = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def tree_digest(root: Path, pattern: str = "*") -> dict:
    files = sorted(path for path in root.rglob(pattern) if path.is_file())
    manifest = []
    for path in files:
        manifest.append({
            "path": path.relative_to(root).as_posix(),
            "bytes": path.stat().st_size,
            "sha256": sha256_file(path),
        })
    return {
        "file_count": len(files),
        "bytes": sum(item["bytes"] for item in manifest),
        "sha256": canonical_digest(manifest),
    }


def connect_readonly(path: Path) -> sqlite3.Connection:
    connection = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    connection.row_factory = sqlite3.Row
    return connection


def query_digest(connection: sqlite3.Connection, query: str) -> dict:
    rows = [dict(row) for row in connection.execute(query)]
    return {"count": len(rows), "sha256": canonical_digest(rows)}


def population(
    *,
    population_id: str,
    node: str,
    role: str,
    source_owner: str,
    store: str,
    count: int | None,
    digest: str | None,
    schema_versions: list[str],
    identity_fields: list[str],
    writers: list[str],
    readers: list[str],
    history_model: str,
    mutation_behavior: str,
    overwind_path: str,
    subscriber_status: str,
    risks: list[str],
    adapter_task: str,
    details: dict | None = None,
) -> dict:
    return {
        "population_id": population_id,
        "node": node,
        "role": role,
        "source_owner": source_owner,
        "store": store,
        "record_count": count,
        "stable_digest_sha256": digest,
        "schema_versions": schema_versions,
        "identity_fields": identity_fields,
        "writers": writers,
        "readers": readers,
        "history_model": history_model,
        "mutation_behavior": mutation_behavior,
        "current_overwind_path": overwind_path,
        "subscriber_status": subscriber_status,
        "risks": risks,
        "adapter_task": adapter_task,
        "details": details or {},
    }


def main() -> int:
    avatar_store_path = AVATAR_BUILDER / "data/avatar-store.json"
    item_store_path = AVATAR_BUILDER / "data/item-manager-store.json"
    shell_path = AVATAR_BUILDER / "data/overwind/avatar-builder-shell-bootstrap.json"
    avatar_store = json.loads(avatar_store_path.read_text(encoding="utf-8"))
    item_store = json.loads(item_store_path.read_text(encoding="utf-8"))
    shell = json.loads(shell_path.read_text(encoding="utf-8"))

    dev_connection = connect_readonly(DEV_PROTO_DB)
    dev_rows = [dict(row) for row in dev_connection.execute(
        """
        SELECT id, core_name, parent_id, name, media_local_path, thumbnail,
               created_at, updated_at, lore, content_text, metadata_json,
               media_kind, hellweek_run_id, is_deleted
        FROM cards
        WHERE hellweek_run_id IS NOT NULL
           OR (parent_id IS NOT NULL AND parent_id != '')
        ORDER BY id, parent_id, core_name
        """
    )]
    dev_connection.close()
    live_dev_rows = [row for row in dev_rows if not int(row.get("is_deleted") or 0)]
    dev_parent_rows = [
        row for row in live_dev_rows
        if not (row.get("parent_id") and row["parent_id"] not in {"0", "1"})
    ]
    dev_child_rows = [row for row in live_dev_rows if row not in dev_parent_rows]

    wiki_manifest = tree_digest(WIKI_CARDS, "*.md")

    generated_products_path = CATALOG_ROOT / "data/generated/hapa-card-catalog/products.json"
    generated_products = json.loads(generated_products_path.read_text(encoding="utf-8"))
    generated_product_rows = generated_products.get("products", [])

    catalog_connection = connect_readonly(CATALOG_DB)
    catalog_products = query_digest(
        catalog_connection,
        """
        SELECT id, name, brand, category, lifecycle, taxonomy, provenance,
               created_at, updated_at
        FROM products ORDER BY id
        """,
    )
    catalog_cards = query_digest(
        catalog_connection,
        """
        SELECT id, card_kind, name, owner_identity_id, organization_id,
               source_node, card_ref, skills, context, tags, status,
               created_at, updated_at
        FROM hapa_cards ORDER BY id
        """,
    )
    catalog_source_snapshots = catalog_connection.execute(
        "SELECT COUNT(*) FROM card_source_snapshots"
    ).fetchone()[0]
    catalog_audit_events = catalog_connection.execute("SELECT COUNT(*) FROM audit_events").fetchone()[0]
    catalog_connection.close()

    second_brain_connection = connect_readonly(SECOND_BRAIN_DB)
    second_brain_turn_cards = query_digest(
        second_brain_connection,
        "SELECT * FROM hapa_turn_cards ORDER BY card_id",
    )
    second_brain_wisdom_cards = query_digest(
        second_brain_connection,
        "SELECT * FROM turn_wisdom_cards ORDER BY wisdom_card_id",
    )
    second_brain_connection.close()

    anvil_connection = connect_readonly(ANVIL_DB)
    anvil_cards = query_digest(anvil_connection, "SELECT * FROM cards ORDER BY id")
    anvil_standards = anvil_connection.execute("SELECT COUNT(*) FROM standards").fetchone()[0]
    anvil_connection.close()

    lore_manifest = tree_digest(LORE_ROOT, "*.md")
    lance_datasets = sorted(path.name for path in LANCE_DATASETS.glob("*.lance") if path.is_dir())

    projection = json.loads(OVERWIND_PROJECTION.read_text(encoding="utf-8"))
    projection_counts = {
        "sources": len(projection.get("sources", [])),
        "entities": len(projection.get("entities", [])),
        "edges": len(projection.get("edges", [])),
        "media": len(projection.get("media", [])),
        "outbox": len(projection.get("outbox", [])),
    }

    populations = [
        population(
            population_id="avatar-builder-canonical-avatar-cards",
            node="hapa-avatar-builder",
            role="origin_author",
            source_owner="hapa-avatar-builder",
            store=str(avatar_store_path),
            count=len(avatar_store.get("avatars", [])),
            digest=sha256_file(avatar_store_path),
            schema_versions=sorted({str(card.get("schemaVersion") or "unknown") for card in avatar_store.get("avatars", [])}),
            identity_fields=["id"],
            writers=["hapa-avatar-builder"],
            readers=["hapa-avatar-builder", ".hapaCatalog", "Overwind avatar projection"],
            history_model="mutable JSON snapshot with external backup/run receipts",
            mutation_behavior="whole-store rewrite",
            overwind_path="Avatar/scene adapter into dev JSON projection; not canonical Card ingress",
            subscriber_status="local readers; no acknowledged Card delta feed",
            risks=["whole-store rewrite", "no universal event sequence", "population conflated by legacy shell"],
            adapter_task="ow-card-011-avatar-builder-producer-history",
        ),
        population(
            population_id="dev-proto-hell-week-card-projection",
            node="hapa-dev-proto",
            role="origin_author_and_local_projection",
            source_owner="hapa-dev-proto",
            store=str(DEV_PROTO_DB),
            count=len(dev_parent_rows),
            digest=canonical_digest(dev_parent_rows),
            schema_versions=["heterogeneous card-index / SQLite card projection"],
            identity_fields=["id", "core_name", "hellweek_run_id"],
            writers=["hapa-dev-proto Hypercore/card-library and projection pipeline"],
            readers=["hapa-dev-proto", "Atlas", "hapa-avatar-builder Hell Week facade"],
            history_model="Hypercore append log plus mutable SQLite projection",
            mutation_behavior="append at source; projection upsert/delete semantics vary",
            overwind_path="health/status probe only; search remains local SQLite fallback",
            subscriber_status="explicit local read adapter; no automatic fleet fan-out",
            risks=["live/rebuild overlay divergence", "heterogeneous IDs", "partial lineage envelope"],
            adapter_task="ow-card-008-dev-proto-atlas-producer",
            details={
                "selected_rows": len(dev_rows),
                "live_rows": len(live_dev_rows),
                "parent_cards": len(dev_parent_rows),
                "child_rows": len(dev_child_rows),
                "tombstones": len(dev_rows) - len(live_dev_rows),
            },
        ),
        population(
            population_id="wiki-dev-proto-card-catalog",
            node="Hapa_Worldbuilding_Wiki",
            role="human_readable_card_archive",
            source_owner="Hapa Worldbuilding Wiki / Hapa Dev Proto export",
            store=str(WIKI_CARDS),
            count=wiki_manifest["file_count"],
            digest=wiki_manifest["sha256"],
            schema_versions=["Markdown Card frontmatter and body"],
            identity_fields=["card_id in Markdown"],
            writers=["Hapa Dev Proto/wiki export and human editors"],
            readers=[".hapaCatalog", "Wiki", "agents"],
            history_model="filesystem history and source control where available",
            mutation_behavior="file create/edit/delete",
            overwind_path="no general canonical Card adapter",
            subscriber_status="direct filesystem readers",
            risks=["file identity parsing", "delete/tombstone ambiguity", "not automatically reconciled with live Dev Proto"],
            adapter_task="ow-card-014-anvil-lore-second-brain-agent-adapters",
            details=wiki_manifest,
        ),
        population(
            population_id="avatar-builder-item-cards",
            node="hapa-avatar-builder",
            role="origin_author",
            source_owner="hapa-avatar-builder",
            store=str(item_store_path),
            count=len(item_store.get("cards", [])),
            # auditRuns and other operational metadata change during normal sync;
            # the population digest must describe the Cards, not the container file.
            digest=canonical_digest(item_store.get("cards", [])),
            schema_versions=sorted({str(card.get("schemaVersion") or "unknown") for card in item_store.get("cards", [])}),
            identity_fields=["id"],
            writers=["hapa-avatar-builder item/lore workflows"],
            readers=["hapa-avatar-builder", "local Overwind shell bootstrap"],
            history_model="mutable JSON snapshot plus auditRuns/backups",
            mutation_behavior="whole-store rewrite; at least one legacy history truncation path",
            overwind_path="embedded local bootstrap only",
            subscriber_status="no durable acknowledgement or cursor",
            risks=["history truncation", "large snapshot", "no event id/origin sequence"],
            adapter_task="ow-card-011-avatar-builder-producer-history",
            details={"digest_scope": "cards[] canonical JSON; excludes mutable audit metadata"},
        ),
        population(
            population_id="hapacatalog-generated-commerce-products",
            node=".hapaCatalog",
            role="derived_commerce_projection",
            source_owner=".hapaCatalog projection from Wiki + Avatar Builder",
            store=str(generated_products_path),
            count=len(generated_product_rows),
            digest=sha256_file(generated_products_path),
            schema_versions=[str(generated_products.get("schema_version") or "unknown")],
            identity_fields=["source-family-qualified product id"],
            writers=[".hapaCatalog deterministic generator"],
            readers=[".hapaCatalog import/storefront"],
            history_model="versioned generated artifact, then mutable DB import",
            mutation_behavior="deterministic snapshot replacement",
            overwind_path="isolated pilot only; normal path records export receipts",
            subscriber_status="not an Overwind subscriber",
            risks=["export mistaken for replication", "destructive import", "no product revision/tombstone stream"],
            adapter_task="ow-card-013-hapacatalog-append-only-adapter",
        ),
        population(
            population_id="hapacatalog-live-products",
            node=".hapaCatalog",
            role="local_commerce_store",
            source_owner=".hapaCatalog",
            store=str(CATALOG_DB),
            count=catalog_products["count"],
            digest=catalog_products["sha256"],
            schema_versions=["hapa-catalog-node/0.1.0 products"],
            identity_fields=["products.id"],
            writers=[".hapaCatalog import and product APIs"],
            readers=[".hapaCatalog API, desktop, storefront"],
            history_model="mutable product rows plus partial audit/source snapshot tables",
            mutation_behavior="upsert and snapshot rebuild",
            overwind_path="none in normal read/write path",
            subscriber_status="not an Overwind subscriber",
            risks=["live count differs from generated source snapshot", "in-place updates", "source snapshots not immutable"],
            adapter_task="ow-card-029-hapacatalog-subscriber-cutover",
            details={
                "generated_product_count": len(generated_product_rows),
                "live_minus_generated": catalog_products["count"] - len(generated_product_rows),
                "source_snapshots": catalog_source_snapshots,
                "audit_events": catalog_audit_events,
            },
        ),
        population(
            population_id="hapacatalog-governance-cards",
            node=".hapaCatalog",
            role="local_governance_card_store",
            source_owner=".hapaCatalog",
            store=f"{CATALOG_DB}#hapa_cards",
            count=catalog_cards["count"],
            digest=catalog_cards["sha256"],
            schema_versions=["hapa_cards table"],
            identity_fields=["hapa_cards.id"],
            writers=[".hapaCatalog governance APIs/seed"],
            readers=[".hapaCatalog management constellation"],
            history_model="current rows plus audit convention",
            mutation_behavior="in-place upsert",
            overwind_path="none",
            subscriber_status="not replicated",
            risks=["no revision", "no parent/comment event model", "no database immutability"],
            adapter_task="ow-card-013-hapacatalog-append-only-adapter",
        ),
        population(
            population_id="second-brain-turn-cards",
            node="hapa-second-brain",
            role="origin_author_private_memory",
            source_owner="Hapa Second Brain",
            store=f"{SECOND_BRAIN_DB}#hapa_turn_cards",
            count=second_brain_turn_cards["count"],
            digest=second_brain_turn_cards["sha256"],
            schema_versions=["Second Brain hapa_turn_cards"],
            identity_fields=["card_id", "turn_id"],
            writers=["Second Brain mining/enrichment"],
            readers=["Second Brain", "Overwind typed mirror/search"],
            history_model="private source rows with typed Overwind mirror",
            mutation_behavior="source-specific; Overwind mirror updates/deletes rows",
            overwind_path="typed Postgres/Elasticsearch/Redis mirror",
            subscriber_status="specialized mirror, not universal Card contract",
            risks=["mirror row replacement", "privacy boundary", "not general Card API"],
            adapter_task="ow-card-014-anvil-lore-second-brain-agent-adapters",
        ),
        population(
            population_id="second-brain-wisdom-cards",
            node="hapa-second-brain",
            role="origin_author_private_memory",
            source_owner="Hapa Second Brain",
            store=f"{SECOND_BRAIN_DB}#turn_wisdom_cards",
            count=second_brain_wisdom_cards["count"],
            digest=second_brain_wisdom_cards["sha256"],
            schema_versions=["Second Brain turn_wisdom_cards"],
            identity_fields=["wisdom_card_id"],
            writers=["Second Brain synthesis"],
            readers=["Second Brain", "Overwind typed mirror/search"],
            history_model="private source rows with typed Overwind mirror",
            mutation_behavior="source-specific; Overwind mirror updates/deletes rows",
            overwind_path="typed Postgres/Elasticsearch/Redis mirror",
            subscriber_status="specialized mirror, not universal Card contract",
            risks=["mirror drift", "privacy boundary", "no fleet acknowledgement"],
            adapter_task="ow-card-014-anvil-lore-second-brain-agent-adapters",
        ),
        population(
            population_id="hapa-anvil-cards",
            node="hapa-anvil-node",
            role="card_quality_forge",
            source_owner="hapa-anvil-node",
            store=f"{ANVIL_DB}#cards",
            count=anvil_cards["count"],
            digest=anvil_cards["sha256"],
            schema_versions=["Anvil cards table"],
            identity_fields=["id/cardId/card_id normalized by node"],
            writers=["Anvil card and forge APIs"],
            readers=["Anvil operators and agents"],
            history_model="mutable SQLite cards plus forge/evaluation artifacts",
            mutation_behavior="POST/PUT/DELETE Card APIs",
            overwind_path="none",
            subscriber_status="not replicated",
            risks=["destructive DELETE", "no universal event envelope", "artifact provenance separate from Card history"],
            adapter_task="ow-card-014-anvil-lore-second-brain-agent-adapters",
            details={"standards": anvil_standards},
        ),
        population(
            population_id="hapa-lore-markdown-records",
            node="hapa-lore-node",
            role="lore_and_canon_source",
            source_owner="hapa-lore-node",
            store=str(LORE_ROOT),
            count=lore_manifest["file_count"],
            digest=lore_manifest["sha256"],
            schema_versions=["Markdown + YAML frontmatter"],
            identity_fields=["frontmatter id / file path"],
            writers=["Lore Node and human editors"],
            readers=["Lore Node SQLite/FTS", "agents", "Wiki workflows"],
            history_model="human-readable Markdown archive plus rebuildable SQLite",
            mutation_behavior="file create/edit; not all lore is a Hapa Card",
            overwind_path="no canonical Card adapter",
            subscriber_status="not registered as a Card subscriber",
            risks=["Card-vs-lore type ambiguity", "tombstone semantics", "no fleet cursor"],
            adapter_task="ow-card-014-anvil-lore-second-brain-agent-adapters",
            details=lore_manifest,
        ),
        population(
            population_id="hapa-lance-card-datasets",
            node="hapa-lance-node",
            role="vector_and_columnar_projection",
            source_owner="origin-dependent; Lance is projection only",
            store=str(LANCE_DATASETS),
            count=len(lance_datasets),
            digest=canonical_digest(lance_datasets),
            schema_versions=["schema-free Lance datasets"],
            identity_fields=["dataset-specific"],
            writers=["Lance CLI/API ingest"],
            readers=["Lance API/CLI and retrieval clients"],
            history_model="Lance dataset versions; no universal Card event stream",
            mutation_behavior="create/overwrite/append/delete dataset",
            overwind_path="none",
            subscriber_status="not an Overwind subscriber",
            risks=["schema drift", "destructive overwrite/delete", "no Card cursor or lineage bridge"],
            adapter_task="ow-card-010-lance-card-plane-adapter",
            details={"dataset_names": lance_datasets},
        ),
    ]

    result = {
        "schema_version": "hapa.overwind.card-fleet-census.v1",
        "observed_at": datetime.now(timezone.utc).isoformat(),
        "truth_status": "verified_local_observation",
        "record_owner": "hapa-overwind-node",
        "subscriber_truth_contract": "docs/UNIVERSAL_HAPA_CARD_SUBSCRIBER_TRUTH_ADR.md",
        "summary": {
            "population_count": len(populations),
            "known_record_count": sum(item["record_count"] or 0 for item in populations),
            "populations_without_normal_overwind_replication": sum(
                1 for item in populations
                if item["current_overwind_path"] in {"none", "none in normal read/write path"}
                or "not canonical" in item["current_overwind_path"]
                or "only" in item["current_overwind_path"]
            ),
            "overwind_projection": {
                **projection_counts,
                "updated_at": projection.get("updated_at"),
                "file_sha256": sha256_file(OVERWIND_PROJECTION),
            },
            "overwind_postgres_observed": {
                "generic_sources": 0,
                "generic_entities": 0,
                "generic_entity_versions": 0,
                "generic_edges": 0,
                "generic_media_assets": 0,
                "generic_outbox": 0,
                "second_brain_turn_cards": second_brain_turn_cards["count"],
                "second_brain_wisdom_cards": second_brain_wisdom_cards["count"],
                "observation_command": "psql count query recorded by board execution 2026-07-10",
            },
            "population_equations": {
                "avatar_shell_legacy": {
                    "canonical_avatar_cards": len(avatar_store.get("avatars", [])),
                    "retired_dev_proto_hell_week_cards": len(dev_parent_rows),
                    "historical_merged_count": len(avatar_store.get("avatars", [])) + len(dev_parent_rows),
                    "expected_current_shell": len(avatar_store.get("avatars", [])),
                    "legacy_shell_count": int((shell.get("counts") or {}).get("avatars") or 0),
                    "matches": (
                        len(avatar_store.get("avatars", []))
                        == int((shell.get("counts") or {}).get("avatars") or 0)
                    ),
                },
                "catalog_generated": {
                    "wiki_dev_proto_cards": wiki_manifest["file_count"],
                    "avatar_cards": len(avatar_store.get("avatars", [])),
                    "expected_products": wiki_manifest["file_count"] + len(avatar_store.get("avatars", [])),
                    "generated_products": len(generated_product_rows),
                    "matches": (
                        wiki_manifest["file_count"] + len(avatar_store.get("avatars", []))
                        == len(generated_product_rows)
                    ),
                },
            },
        },
        "populations": populations,
        "adapter_coverage": {
            "implemented_specialized": [
                "avatar dashboard/assets into dev projection",
                "avatar builder avatar/scene assets into dev projection",
                "Second Brain turn/wisdom typed mirror",
            ],
            "missing_universal_card_plane": [
                "hapa-dev-proto/Atlas",
                "hapa-avatar-builder item and canonical Card events",
                ".hapaCatalog commerce/governance Card events",
                "hapa-lance-node",
                "hapa-anvil-node",
                "hapa-lore-node/Wiki",
                "general agent-originated Cards",
            ],
        },
    }
    print(json.dumps(result, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
