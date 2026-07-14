#!/usr/bin/env python3
"""Fail when released Universal Hapa Card Plane documentation drifts across Hapa surfaces."""

from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path


HOME = Path.home()
DESKTOP = HOME / "Desktop"
SECOND_BRAIN = Path("/Users/calderwong/Documents/Codex/2026-05-25/can-you-grab-my-1-amazon/hapa_second_brain")

CHECKS = {
    DESKTOP / "hapa/README.md": ["Universal Hapa Card Plane", ".hapaCatalog", "Overwind", "8788"],
    DESKTOP / "hapa/AGENTS.md": ["Universal Hapa Card Plane", "native authoring", "subscriber history/lineage"],
    DESKTOP / "hapa/docs/UNIVERSAL_HAPA_CARD_PLANE.md": [".hapaCatalog", "Postgres", "Redis", "Elasticsearch", "local-stale", "8788"],
    DESKTOP / "hapa/docs/HAPA_CATALOG.md": [".hapaCatalog", "acknowledged Hapa Card subscriber truth", "Redis/Postgres", "Elasticsearch"],
    DESKTOP / "hapa/docs/HAPA_PROTOCOL_STANDARDS.md": ["Universal Card Plane", "immutable, monotonic outbox", "Overwind Postgres"],
    DESKTOP / "hapa/docs/NODE_DEVELOPMENT_LIFECYCLE.md": ["Universal Card Plane", "Overwind acknowledges", "local-stale"],
    DESKTOP / "hapa/docs/OPERATING_MODEL.md": ["released Universal Card Plane", "Overwind Postgres", "Elasticsearch"],
    DESKTOP / "hapa/docs/WIKI_EXPANSION_MAP.md": ["Universal Hapa Card Plane", "hapa-catalog-node", "hapa-overwind-node"],
    DESKTOP / "Hapa_Worldbuilding_Wiki/Operations/Universal Hapa Card Plane.md": [".hapaCatalog", "subscriber source of truth", "append-only", "local-stale"],
    DESKTOP / "Hapa_Worldbuilding_Wiki/Operations/Hapa Protocol Standards.md": ["Universal Card Plane Standard", "Overwind Postgres", "Elasticsearch"],
    DESKTOP / "Hapa_Worldbuilding_Wiki/Nodes/Existing/hapa-overwind-node.md": ["v1 and its four promises were released", "Postgres", "Redis", "Elasticsearch"],
    DESKTOP / "Hapa_Worldbuilding_Wiki/Nodes/Existing/hapa-catalog-node.md": ["commerce and governance Card origin and subscriber", "2,021", "8770", "8788"],
    SECOND_BRAIN / "wiki_articles/universal-hapa-card-plane.md": [".hapaCatalog", "append-only", "Redis", "Elasticsearch"],
    SECOND_BRAIN / "wiki_articles/hapa-catalog-agent-native-retail-operations.md": ["Overwind Card authority", "origin and subscriber", "local-stale"],
    DESKTOP / "hapa-dev-proto/docs/DEV_PROTO_OVERWIND_SUBSCRIBER_CUTOVER.md": ["hapa-dev-proto-atlas", "local-stale", "Elasticsearch", "Postgres"],
    DESKTOP / "hapa-dev-proto/README.md": ["Universal Hapa Card Plane v1 is released", "Overwind", "local-stale"],
    DESKTOP / "hapa-avatar-builder/docs/OVERWIND_CARD_SUBSCRIBER.md": ["hapa-avatar-builder", "local-stale", "Redis/Postgres"],
    DESKTOP / "hapa-avatar-builder/README.md": ["Universal Hapa Card Plane v1 is released", "durable Overwind outbox"],
    DESKTOP / "hapa-catalog-node/docs/OVERWIND_CARD_SUBSCRIBER.md": ["hapa-catalog-node", "local-stale", "Redis/Postgres", "Elasticsearch"],
    DESKTOP / "hapa-catalog-node/README.md": ["Universal Hapa Card Plane v1 is released", "2,021-product", "Overwind"],
    DESKTOP / "hapa-lance-node/docs/OVERWIND_CARD_PLANE.md": ["hapa-lance-node", "rebuildable", "subscriber truth"],
    DESKTOP / "hapa-lance-node/README.md": ["Universal Hapa Card Plane v1 is released", "rebuildable vector/columnar subscriber"],
    DESKTOP / "hapa-anvil-node/docs/OVERWIND_CARD_PLANE.md": ["Anvil owns", "Postgres", "local-stale"],
    DESKTOP / "hapa-anvil-node/README.md": ["Universal Hapa Card Plane v1 is released", "authoring custody"],
    DESKTOP / "hapa-lore-node/docs/OVERWIND_CARD_PLANE.md": ["Lore owns", "Postgres", "local-stale"],
    DESKTOP / "hapa-lore-node/README.md": ["Universal Hapa Card Plane v1 is released", "Bardic Record authoring custody"],
    DESKTOP / "hapa-agent-registry-node/README.md": ["Universal Hapa Card Plane v1 is released", "not Card history"],
    SECOND_BRAIN / "README.md": ["Universal Hapa Card Plane v1 is released", "127.0.0.1:8767", "127.0.0.1:8788"],
    SECOND_BRAIN / "docs/API.md": ["Universal Hapa Card Plane v1", "127.0.0.1:8767", "Overwind"],
    SECOND_BRAIN / "docs/CLI.md": ["Universal Hapa Card Plane v1", "--port 8767", "Overwind"],
    DESKTOP / ".Overwatch/nodes/MAC_HAPA_CATALOG_NODE.md": ["Universal Hapa Card Plane v1", "8770", "8788"],
    DESKTOP / ".Overwatch/nodes/MAC_HAPA_OVERWIND_NODE.md": ["Released", "Postgres", "Redis", "Elasticsearch"],
    DESKTOP / "hapa-overwind-node/docs/UNIVERSAL_HAPA_CARD_PLANE_V1_RELEASE.md": ["Released", "Four-promise", "Postgres", "Redis", "Elasticsearch"],
    DESKTOP / "hapa-overwind-node/docs/ECOSYSTEM_DOCUMENTATION_RELEASE_PARITY.md": ["Documentation release parity", "Historical exclusions", "8767", "8788"],
    DESKTOP / "hapa-white-paper-node-fleet-overview.md": ["released Universal Hapa Card Plane v1", ".hapaCatalog", "Postgres", "Redis", "Elasticsearch"],
    DESKTOP / "hapa_documentation_distribution/hapa_documentation_reader.html": ["Released Universal Hapa Card Plane v1", "Postgres", "Redis", "Elasticsearch"],
    DESKTOP / "Hapa_Worldbuilding_Wiki/Operations/Flow Explainers/Universal Hapa Card Plane Replication.md": [".hapaCatalog", "Origin outbox", "Redis/Elasticsearch/Lance"],
    DESKTOP / "hapa/site/generated/protocol-flows/universal-hapa-card-plane-replication.json": [".hapaCatalog", "Overwind Postgres", "local-stale"],
}

ACTIVE_STALE_PHRASES = {
    DESKTOP / "hapa/docs/ECOSYSTEM_ARCHITECTURE.md": ["universal immutable Card ledger is not yet complete", "optional catalog, forecast, lineage"],
    DESKTOP / "hapa/docs/NODE_MAP.md": ["MVP scaffold / native runtime installed"],
    DESKTOP / "hapa-dev-proto/docs/CARD_LIBRARY_SEARCH_FACADE.md": ["Future cards will route search/facets", "searchBackend=sqlite is expected today"],
    DESKTOP / "hapa-overwind-node/docs/HAPA_SURFACE_PARITY.md": ["universal immutable Card ledger is not yet complete"],
}

PORTS = {
    "hapa-catalog-node": 8770,
    "hapa-overwind-node": 8788,
    "hapa-second-brain": 8767,
}

ACTIVE_ROOTS = [
    DESKTOP / "hapa",
    DESKTOP / "Hapa_Worldbuilding_Wiki",
    DESKTOP / ".Overwatch",
    SECOND_BRAIN,
    DESKTOP / "hapa-overwind-node",
    DESKTOP / "hapa-dev-proto",
    DESKTOP / "hapa-avatar-builder",
    DESKTOP / "hapa-catalog-node",
    DESKTOP / "hapa-lance-node",
    DESKTOP / "hapa-anvil-node",
    DESKTOP / "hapa-lore-node",
    DESKTOP / "hapa-agent-registry-node",
]
EXCLUDED_DIRS = {"node_modules", ".git", "outputs", "dist", "build", "graphify-out", "cache"}
HISTORICAL_FILES = {
    DESKTOP / "hapa-overwind-node/docs/UNIVERSAL_HAPA_CARD_SUBSCRIBER_TRUTH_ADR.md",
    DESKTOP / "Hapa_Worldbuilding_Wiki/Nodes/Proposed/hapa-overwind-node.md",
}
GENERATED_HISTORICAL_REF_FILES = {
    DESKTOP / "Hapa_Worldbuilding_Wiki/Raw/app-index/hapa-wiki-viewer-index.json",
}
STALE_PHRASES = [
    "pending_release_gate",
    "implemented-release-gated",
    "release claim gated",
    "universal immutable card ledger is not yet complete",
    "mvp scaffold / native runtime installed",
    "overwind remains optional",
    "overwind as optional",
    "future cards will route search",
    "future overwind search route",
    "proposed local data orchestration",
    "remains proposed until",
]


def main() -> int:
    failures: list[str] = []
    checked: list[str] = []
    for path, required in CHECKS.items():
        checked.append(str(path))
        if not path.exists():
            failures.append(f"missing: {path}")
            continue
        text = path.read_text(errors="replace")
        for phrase in required:
            if phrase.lower() not in text.lower():
                failures.append(f"{path}: missing phrase {phrase!r}")

    for path, forbidden in ACTIVE_STALE_PHRASES.items():
        text = path.read_text(errors="replace")
        for phrase in forbidden:
            if phrase.lower() in text.lower():
                failures.append(f"{path}: stale active claim {phrase!r}")

    missing_roots = [root for root in ACTIVE_ROOTS if not root.exists()]
    failures.extend(f"missing active documentation root: {root}" for root in missing_roots)
    roots = [str(root) for root in ACTIVE_ROOTS if root.exists()]
    glob_args = ["-g", "*.md", "-g", "*.html", "-g", "*.json"]
    for name in sorted(EXCLUDED_DIRS):
        glob_args.extend(["-g", f"!**/{name}/**"])

    stale_pattern = "|".join(re.escape(phrase) for phrase in STALE_PHRASES)
    stale_scan = subprocess.run(
        ["rg", "-l", "-i", *glob_args, stale_pattern, *roots],
        text=True,
        capture_output=True,
        check=False,
    )
    if stale_scan.returncode not in {0, 1}:
        failures.append(f"ecosystem stale scan failed: {stale_scan.stderr.strip()}")
    for raw_path in stale_scan.stdout.splitlines():
        path = Path(raw_path)
        if path in HISTORICAL_FILES:
            continue
        content = path.read_text(errors="replace").lower()
        for phrase in STALE_PHRASES:
            if phrase in content:
                failures.append(f"{path}: stale active ecosystem claim {phrase!r}")

    proposed_scan = subprocess.run(
        ["rg", "-l", *glob_args, "Nodes/Proposed/hapa-overwind-node", *roots],
        text=True,
        capture_output=True,
        check=False,
    )
    if proposed_scan.returncode not in {0, 1}:
        failures.append(f"proposed Overwind link scan failed: {proposed_scan.stderr.strip()}")
    allowed_proposed_refs = GENERATED_HISTORICAL_REF_FILES | HISTORICAL_FILES | {
        DESKTOP / "hapa-overwind-node/docs/ECOSYSTEM_DOCUMENTATION_RELEASE_PARITY.md"
    }
    for raw_path in proposed_scan.stdout.splitlines():
        path = Path(raw_path)
        if path not in allowed_proposed_refs:
            failures.append(f"{path}: active link still targets proposed Overwind page")

    registry = json.loads((HOME / ".hapa_node_registry.json").read_text())
    nodes = registry["nodes"]
    catalog = nodes.get("hapa-catalog-node", {})
    overwind = nodes.get("hapa-overwind-node", {})
    if catalog.get("default_port") != 8770:
        failures.append("registry: .hapaCatalog port must be 8770")
    if catalog.get("card_plane", {}).get("subscriber_truth") != "hapa-overwind-node/Postgres":
        failures.append("registry: .hapaCatalog subscriber truth is missing")
    if overwind.get("default_port") != 8788:
        failures.append("registry: Overwind port must be 8788")
    if overwind.get("subscriber_truth_contract") != "hapa.overwind.card-subscriber-truth.v1":
        failures.append("registry: Overwind subscriber contract is missing")
    second_brain = nodes.get("hapa-second-brain", {})
    if second_brain.get("default_port") != 8767:
        failures.append("registry: Second Brain port must be 8767")
    if second_brain.get("card_plane", {}).get("subscriber_truth") != "hapa-overwind-node/Postgres":
        failures.append("registry: Second Brain subscriber truth is missing")

    for manifest in [
        DESKTOP / "hapa/hapa-node.json",
        DESKTOP / "hapa-overwind-node/hapa-node.json",
        DESKTOP / "hapa-catalog-node/hapa-node.json",
        DESKTOP / "hapa-dev-proto/hapa-node.json",
        DESKTOP / "hapa-avatar-builder/hapa-node.json",
        DESKTOP / "hapa-lance-node/hapa-node.json",
        DESKTOP / "hapa-anvil-node/hapa-node.json",
        DESKTOP / "hapa-lore-node/hapa-node.json",
        SECOND_BRAIN / "hapa-node.json",
        DESKTOP / "hapa/site/generated/protocol-flows/universal-hapa-card-plane-replication.json",
        DESKTOP / "hapa/site/generated/protocol-flows/hapa-protocol-standards-consolidation.json",
    ]:
        try:
            json.loads(manifest.read_text())
        except Exception as exc:
            failures.append(f"invalid manifest {manifest}: {exc}")

    result = {
        "ok": not failures,
        "schema": "hapa.card-docs-registry-parity.v2",
        "checked_files": len(checked),
        "catalog_port": catalog.get("default_port"),
        "overwind_port": overwind.get("default_port"),
        "second_brain_port": second_brain.get("default_port"),
        "failures": failures,
    }
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
