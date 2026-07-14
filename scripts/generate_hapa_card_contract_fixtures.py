#!/usr/bin/env python3
"""Generate deterministic synthetic fixtures for the universal Card contract."""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from hapa_overwind.card_contract import AliasRegistry, normalize_card  # noqa: E402


STAMP = "2026-07-11T00:00:00Z"
SOURCES = [
    ("hapa-lance-node", "lance", "lance.card.v1", {"id": "card-001", "kind": "dataset", "front": "Vector retrieval"}),
    ("hapa-dev-proto", "dev-proto", "hapa.dev-proto.card-index.v1", {"cardId": "card-001", "phase": "forge", "status": "candidate"}),
    ("hapa-dev-proto-atlas", "atlas", "hapa.atlas.card.v1", {"card_id": "card-001", "atlasPath": ["systems", "memory"]}),
    ("hapa-avatar-builder", "avatar-builder", "hapa.avatar.item-card.v2", {"id": "card-001", "slot": "identity", "avatarId": "avatar-synthetic"}),
    ("hapa-catalog-node", "hapacatalog", "hapacatalog.product-card.v1", {"sku": "card-001", "cardRef": "catalog:synthetic", "status": "draft"}),
    ("hapa-anvil-node", "anvil", "hapa.anvil.card.v1", {"id": "card-001", "forgeState": "unrated", "criteria": []}),
    ("hapa-second-brain", "second-brain", "hapa.turn-card.v1", {"card_id": "card-001", "turn_id": "turn-synthetic", "card_type": "lesson"}),
    ("hapa-worldbuilding-wiki", "wiki", "hapa.wiki.card-frontmatter.v1", {"card_id": "card-001", "article": "Synthetic Card", "tags": ["fixture"]}),
]


def main() -> int:
    examples = ROOT / "schema" / "examples"
    examples.mkdir(parents=True, exist_ok=True)
    registry = AliasRegistry()
    records = []
    for origin_node, slug, source_schema, authoritative in SOURCES:
        envelope = normalize_card(
            origin_node=origin_node,
            origin_local_id="card-001",
            authoritative=authoritative,
            card_type=f"{slug}_card",
            title=f"Synthetic {slug} Card",
            summary="Cross-node contract fixture with no private source data.",
            owner="fixture-owner",
            actor="fixture-generator",
            truth_state="origin-acknowledged",
            visibility="fleet",
            revision=1,
            event_id=f"evt-{slug}-001",
            origin_created_at=STAMP,
            origin_updated_at=STAMP,
            acknowledged_at=STAMP,
            source_schema=source_schema,
            source_ref=f"fixture://{slug}/card-001",
            aliases=[f"legacy:{slug}:card-001"],
            projections={"search": {"title_sort": f"synthetic {slug} card"}},
            derived={"fixture": True, "origin_family": slug},
        )
        registry.register(envelope)
        path = examples / f"hapa-card-envelope-{slug}.json"
        path.write_text(json.dumps(envelope, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        records.append({
            "card_id": envelope["card_id"],
            "origin_node": origin_node,
            "origin_local_id": "card-001",
            "aliases": envelope["identity"]["aliases"],
            "fixture": str(path.relative_to(ROOT)),
        })

    payload = {
        "schema": "hapa.card.alias-registry.v1",
        "description": "Synthetic contract registry. Durable aliases are persisted by the Card ledger task.",
        "records": records,
        "aliases": registry.as_dict(),
    }
    (ROOT / "config" / "hapa-card-alias-registry.json").write_text(
        json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    print(json.dumps({"ok": True, "fixtures": len(records), "aliases": len(payload["aliases"])}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
