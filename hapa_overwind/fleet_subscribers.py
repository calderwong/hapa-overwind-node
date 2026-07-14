"""Durable snapshot/delta projections for declared fleet Card consumers."""
from __future__ import annotations

import hashlib
import json
import os
import sqlite3
from pathlib import Path
from typing import Any, Dict, List, Optional
from urllib.parse import urlencode
from urllib.request import Request, urlopen


FLEET_SUBSCRIBERS = {
    "hapa-anvil-node": {"role": "forge-input", "freshness_slo_seconds": 60, "mode": "local-projection"},
    "hapa-lore-node": {"role": "lore-card-view", "freshness_slo_seconds": 120, "mode": "local-projection"},
    "hapa-second-brain": {"role": "card-memory-view", "freshness_slo_seconds": 120, "mode": "local-projection"},
    "hapa-worldbuilding-wiki": {"role": "wiki-card-view", "freshness_slo_seconds": 300, "mode": "local-projection"},
    "hapa-node-space": {"role": "spatial-card-browser", "freshness_slo_seconds": 60, "mode": "direct-api-with-rebuildable-cache"},
    "hapa-agent-tools": {"role": "agent-card-tools", "freshness_slo_seconds": 60, "mode": "direct-api-with-rebuildable-cache"},
}


def _digest(rows: List[sqlite3.Row]) -> str:
    raw = "\n".join(f"{r['card_id']}|{r['revision']}|{r['event_digest']}" for r in rows)
    return "sha256:" + hashlib.sha256(raw.encode()).hexdigest()


class FleetSubscriberProjection:
    def __init__(self, subscriber_id: str, root: Optional[Path] = None, base_url: Optional[str] = None, token: Optional[str] = None):
        if subscriber_id not in FLEET_SUBSCRIBERS:
            raise ValueError(f"undeclared fleet subscriber: {subscriber_id}")
        self.subscriber_id = subscriber_id
        self.spec = FLEET_SUBSCRIBERS[subscriber_id]
        self.root = root or Path.home() / ".hapa-overwind" / "fleet-subscribers"
        self.root.mkdir(parents=True, exist_ok=True)
        self.path = self.root / f"{subscriber_id}.sqlite3"
        self.base_url = (base_url or os.environ.get("HAPA_OVERWIND_URL") or "http://127.0.0.1:8788").rstrip("/")
        token_paths = ([Path(os.environ["HAPA_OVERWIND_TOKEN_FILE"])] if os.environ.get("HAPA_OVERWIND_TOKEN_FILE") else []) + [Path.home()/".hapa-overwind"/"identities"/f"{subscriber_id}.token",Path.home()/".hapa-overwind"/".node_token"]
        discovered = next((p.read_text().strip() for p in token_paths if p.exists() and p.read_text().strip()), "")
        self.token = token if token is not None else (os.environ.get("HAPA_OVERWIND_TOKEN") or discovered)
        self.db = sqlite3.connect(self.path)
        os.chmod(self.path,0o600)
        self.db.row_factory = sqlite3.Row
        self.db.executescript("""
          PRAGMA journal_mode=WAL;
          CREATE TABLE IF NOT EXISTS card_events(event_id TEXT PRIMARY KEY,ledger_position INTEGER UNIQUE NOT NULL,card_id TEXT NOT NULL,event_type TEXT NOT NULL,revision INTEGER NOT NULL,event_digest TEXT NOT NULL,event_json TEXT NOT NULL,observed_at TEXT DEFAULT CURRENT_TIMESTAMP);
          CREATE INDEX IF NOT EXISTS idx_fleet_card_events_card ON card_events(card_id,revision);
          CREATE TABLE IF NOT EXISTS card_heads(card_id TEXT PRIMARY KEY,revision INTEGER NOT NULL,event_id TEXT NOT NULL,event_digest TEXT NOT NULL,ledger_position INTEGER NOT NULL,status TEXT NOT NULL,card_json TEXT,updated_at TEXT DEFAULT CURRENT_TIMESTAMP);
          CREATE TABLE IF NOT EXISTS state(key TEXT PRIMARY KEY,value TEXT NOT NULL);
        """)
        self.db.commit()
        for suffix in ('-wal','-shm'):
            sidecar=Path(str(self.path)+suffix)
            if sidecar.exists():os.chmod(sidecar,0o600)

    def close(self) -> None:
        self.db.close()

    def request(self, path: str, method: str = "GET", body: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        headers = {"Accept": "application/json", "Content-Type": "application/json", "X-Hapa-Origin-Node": self.subscriber_id}
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        raw = json.dumps(body).encode() if body is not None else None
        with urlopen(Request(self.base_url + path, data=raw, headers=headers, method=method), timeout=60) as response:
            return json.loads(response.read())

    def register(self) -> None:
        self.request("/v1/cards/subscriptions/register", "POST", {"subscriber_id": self.subscriber_id, "max_batch": 500, "backpressure_threshold": 5000, "config": {"consumer": self.subscriber_id, **self.spec, "fallback_policy": {"bounded": True, "reversible": True, "max_stale_seconds": 3600}}})

    def rebuild(self) -> Dict[str, Any]:
        self.register()
        after = 0
        head = 0
        inserted = 0
        self.db.execute("DELETE FROM card_heads")
        while True:
            page = self.request("/v1/cards/subscriptions/deltas?" + urlencode({"subscriber_id": self.subscriber_id, "after": after, "limit": 500}))
            head = int(page.get("head") or head)
            items = page.get("items") or []
            with self.db:
                for item in items:
                    event = item["event"]
                    revision = int(event["revision"]["resulting"])
                    digest = event["digests"]["event"]
                    cursor = int(item["cursor"])
                    private=str(event.get('visibility') or '')=='private'
                    stored_item={'redacted':True,'event_id':item['event_id'],'card_id':item['card_id'],'event_digest':digest,'ledger_position':cursor} if private else item
                    self.db.execute("INSERT INTO card_events(event_id,ledger_position,card_id,event_type,revision,event_digest,event_json) VALUES(?,?,?,?,?,?,?) ON CONFLICT(event_id) DO UPDATE SET event_json=excluded.event_json", (item["event_id"], cursor, item["card_id"], item["event_type"], revision, digest, json.dumps(stored_item, sort_keys=True, separators=(",", ":"))))
                    prior = self.db.execute("SELECT card_json FROM card_heads WHERE card_id=?", (item["card_id"],)).fetchone()
                    card = (event.get("payload") or {}).get("card")
                    card_json = json.dumps({'redacted':True},separators=(',',':')) if private else (json.dumps(card, sort_keys=True, separators=(",", ":")) if card else (prior["card_json"] if prior else None))
                    status = "tombstoned" if item["event_type"] == "card.tombstoned" else "active"
                    self.db.execute("INSERT INTO card_heads(card_id,revision,event_id,event_digest,ledger_position,status,card_json) VALUES(?,?,?,?,?,?,?) ON CONFLICT(card_id) DO UPDATE SET revision=excluded.revision,event_id=excluded.event_id,event_digest=excluded.event_digest,ledger_position=excluded.ledger_position,status=excluded.status,card_json=coalesce(excluded.card_json,card_heads.card_json),updated_at=CURRENT_TIMESTAMP", (item["card_id"], revision, item["event_id"], digest, cursor, status, card_json))
                    inserted += 1
            if items:
                after = int(items[-1]["cursor"])
            if not page.get("has_more") or not items:
                break
        if after:
            self.request("/v1/cards/subscriptions/ack", "POST", {"subscriber_id": self.subscriber_id, "cursor": after, "event_id": self.db.execute("SELECT event_id FROM card_events WHERE ledger_position=?", (after,)).fetchone()["event_id"]})
        with self.db:
            for key, value in {"cursor": after, "head": head, "synced_at": page.get("served_at") or "current", "truth_state": "overwind-acknowledged"}.items():
                self.db.execute("INSERT INTO state(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, str(value)))
        return self.status(inserted)

    def status(self, applied: int = 0) -> Dict[str, Any]:
        rows = self.db.execute("SELECT card_id,revision,event_digest FROM card_heads ORDER BY card_id").fetchall()
        state = {r["key"]: r["value"] for r in self.db.execute("SELECT key,value FROM state")}
        cursor, head = int(state.get("cursor", 0)), int(state.get("head", 0))
        return {"ok": True, "subscriber_id": self.subscriber_id, **self.spec, "path": str(self.path), "applied": applied,
                "current_cards": len(rows), "event_history": int(self.db.execute("SELECT count(*) FROM card_events").fetchone()[0]),
                "cursor": cursor, "head": head, "lag": max(0, head - cursor), "projection_digest": _digest(rows),
                "truth_state": state.get("truth_state", "local-stale"), "fallback_policy": {"bounded": True, "reversible": True, "max_stale_seconds": 3600},
                "source_authorship": False}


def rebuild_fleet(root: Optional[Path] = None) -> Dict[str, Any]:
    reports = []
    for subscriber_id in FLEET_SUBSCRIBERS:
        projection = FleetSubscriberProjection(subscriber_id, root=root)
        try:
            reports.append(projection.rebuild())
        finally:
            projection.close()
    return {"ok": all(r["ok"] and r["lag"] == 0 for r in reports), "schema": "hapa.card.fleet-subscriber-registry.v1", "reports": reports,
            "promise_scope_exceptions": [
                {"consumer": "legacy avatar-builder NDJSON subscriber files", "status": "retired", "reason": "replaced by authenticated snapshot/delta clients; retained only as migration evidence"},
                {"consumer": "generic app-local JSON bootstrap caches", "status": "unsupported_as_truth", "reason": "may be explicit bounded offline projections but cannot satisfy the replication promise"},
                {"consumer": "unknown or unregistered agents", "status": "outside_promise_scope", "reason": "must register an identity and checkpoint before being advertised as replicated"}
            ]}
