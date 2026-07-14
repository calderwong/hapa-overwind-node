"""SQLite-backed offline origin outbox and Overwind Card adapter SDK."""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, Mapping, Optional
from urllib.request import Request, urlopen

from .card_contract import canonical_json
from .card_events import validate_card_event


def _now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


class OriginAdapterError(RuntimeError):
    pass


class OriginCardAdapter:
    def __init__(self, path: str | Path, origin_node: str):
        self.path = Path(path)
        self.origin_node = origin_node
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(self.path)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("PRAGMA foreign_keys=ON")
        self.db.executescript("""
        CREATE TABLE IF NOT EXISTS source_cards(
          card_id TEXT PRIMARY KEY, revision INTEGER NOT NULL, source_payload TEXT NOT NULL,
          last_event_id TEXT, updated_at TEXT NOT NULL, repair_state TEXT
        );
        CREATE TABLE IF NOT EXISTS card_outbox(
          event_id TEXT PRIMARY KEY, origin_sequence INTEGER NOT NULL UNIQUE, card_id TEXT NOT NULL,
          event_type TEXT NOT NULL, event_digest TEXT NOT NULL, event_json TEXT NOT NULL,
          state TEXT NOT NULL DEFAULT 'pending', attempts INTEGER NOT NULL DEFAULT 0,
          last_error TEXT, created_at TEXT NOT NULL, acknowledged_at TEXT, receipt_json TEXT
        );
        CREATE TABLE IF NOT EXISTS adapter_failures(
          failure_id INTEGER PRIMARY KEY AUTOINCREMENT, event_id TEXT, reason TEXT NOT NULL, recorded_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS adapter_state(key TEXT PRIMARY KEY, value TEXT NOT NULL);
        """)
        self.db.commit()

    def close(self) -> None:
        self.db.close()

    def capability_manifest(self) -> Dict[str, Any]:
        return {"schema":"hapa.card.origin-adapter-capabilities.v1", "origin_node":self.origin_node,
                "events":["card.created","card.revised","card.comment.appended","card.relationship.appended","card.tombstoned","card.restored"],
                "offline_spool":True,"batch_upload":True,"durable_ack_required":True,"checkpoint":"origin_sequence"}

    def commit_mutation(self, event: Mapping[str, Any], source_payload: Mapping[str, Any]) -> Dict[str, Any]:
        validate_card_event(event)
        if event["origin"]["node"] != self.origin_node:
            raise OriginAdapterError("origin identity mismatch")
        raw_event = canonical_json(event)
        raw_source = canonical_json(source_payload)
        sequence = int(event["origin"]["sequence"])
        existing = self.db.execute("SELECT event_digest,event_json FROM card_outbox WHERE event_id=?", (event["event_id"],)).fetchone()
        if existing:
            if existing["event_digest"] != event["digests"]["event"] or existing["event_json"] != raw_event:
                raise OriginAdapterError("idempotency collision")
            return {"ok":True,"outcome":"idempotent_duplicate","event_id":event["event_id"]}
        head = self.db.execute("SELECT coalesce(max(origin_sequence),0) n FROM card_outbox").fetchone()["n"]
        if sequence != head + 1:
            with self.db:
                self.db.execute("INSERT INTO adapter_failures(event_id,reason,recorded_at) VALUES(?,?,?)",
                                (event["event_id"], f"missing_origin_sequence:expected={head+1}:received={sequence}", _now()))
            raise OriginAdapterError(f"missing origin sequence: expected {head+1}, received {sequence}")
        with self.db:
            self.db.execute("""INSERT INTO card_outbox(event_id,origin_sequence,card_id,event_type,event_digest,event_json,created_at)
                              VALUES(?,?,?,?,?,?,?)""", (event["event_id"],sequence,event["card_id"],event["event_type"],
                              event["digests"]["event"],raw_event,_now()))
            self.db.execute("""INSERT INTO source_cards(card_id,revision,source_payload,last_event_id,updated_at,repair_state)
                              VALUES(?,?,?,?,?,NULL) ON CONFLICT(card_id) DO UPDATE SET revision=excluded.revision,
                              source_payload=excluded.source_payload,last_event_id=excluded.last_event_id,updated_at=excluded.updated_at,repair_state=NULL""",
                            (event["card_id"],event["revision"]["resulting"],raw_source,event["event_id"],_now()))
        return {"ok":True,"outcome":"committed_pending_ack","event_id":event["event_id"],"origin_sequence":sequence}

    def record_unpaired_source_mutation(self, card_id: str, revision: int, source_payload: Mapping[str, Any]) -> None:
        with self.db:
            self.db.execute("""INSERT INTO source_cards(card_id,revision,source_payload,updated_at,repair_state)
              VALUES(?,?,?,?,?) ON CONFLICT(card_id) DO UPDATE SET revision=excluded.revision,source_payload=excluded.source_payload,
              updated_at=excluded.updated_at,repair_state=excluded.repair_state""",
              (card_id,revision,canonical_json(source_payload),_now(),"source_mutation_without_outbox_event"))

    def pending(self, limit: int = 100) -> list[Dict[str, Any]]:
        rows = self.db.execute("SELECT * FROM card_outbox WHERE state='pending' ORDER BY origin_sequence LIMIT ?", (limit,)).fetchall()
        return [dict(row) | {"event":json.loads(row["event_json"])} for row in rows]

    def upload(self, sender: Callable[[list[Dict[str, Any]]], Mapping[str, Any]], *, limit: int = 100, max_attempts: int = 5) -> Dict[str, Any]:
        rows = self.pending(limit)
        if not rows:
            return {"ok":True,"sent":0,"acknowledged":0,"failures":0}
        events = [row["event"] for row in rows]
        try:
            response = sender(events)
        except Exception as exc:
            with self.db:
                for row in rows:
                    self.db.execute("UPDATE card_outbox SET attempts=attempts+1,last_error=?,state=CASE WHEN attempts+1>=? THEN 'dead_letter' ELSE state END WHERE event_id=?", (str(exc),max_attempts,row["event_id"]))
                    self.db.execute("INSERT INTO adapter_failures(event_id,reason,recorded_at) VALUES(?,?,?)", (row["event_id"],str(exc),_now()))
            return {"ok":False,"sent":len(rows),"acknowledged":0,"failures":len(rows),"error":str(exc)}
        results = response.get("results", [])
        by_id = {str(item.get("event_id")):item for item in results}
        acknowledged = 0
        with self.db:
            for row in rows:
                result = by_id.get(row["event_id"], {})
                if result.get("outcome") in {"accepted","idempotent_duplicate"} and result.get("durable") is not False:
                    self.db.execute("UPDATE card_outbox SET state='acknowledged',acknowledged_at=?,receipt_json=?,last_error=NULL WHERE event_id=?",
                                    (_now(),canonical_json(result),row["event_id"])); acknowledged += 1
                else:
                    error = str(result.get("outcome") or "missing_durable_ack")
                    self.db.execute("UPDATE card_outbox SET attempts=attempts+1,last_error=? WHERE event_id=?",(error,row["event_id"]))
                    self.db.execute("INSERT INTO adapter_failures(event_id,reason,recorded_at) VALUES(?,?,?)",(row["event_id"],error,_now()))
        return {"ok":acknowledged==len(rows),"sent":len(rows),"acknowledged":acknowledged,"failures":len(rows)-acknowledged}

    def upload_http(self, base_url: str, token: str, *, limit: int = 100, timeout: int = 15) -> Dict[str, Any]:
        def sender(events):
            req = Request(base_url.rstrip("/")+"/v1/cards/events/batch", data=json.dumps({"events":events}).encode(), method="POST",
                          headers={"Content-Type":"application/json","Authorization":f"Bearer {token}","X-Hapa-Origin-Node":self.origin_node})
            with urlopen(req,timeout=timeout) as response:
                return json.loads(response.read().decode())
        return self.upload(sender,limit=limit)

    def health(self, evidence_links: Optional[Iterable[str]] = None) -> Dict[str, Any]:
        source_head = self.db.execute("SELECT coalesce(max(origin_sequence),0) n FROM card_outbox").fetchone()["n"]
        ack_head = self.db.execute("SELECT coalesce(max(origin_sequence),0) n FROM card_outbox WHERE state='acknowledged'").fetchone()["n"]
        pending = [row[0] for row in self.db.execute("SELECT origin_sequence FROM card_outbox WHERE state='pending' ORDER BY origin_sequence")]
        failures = self.db.execute("SELECT count(*) FROM adapter_failures").fetchone()[0]
        repair = [dict(row) for row in self.db.execute("SELECT card_id,revision,repair_state FROM source_cards WHERE repair_state IS NOT NULL")]
        ranges=[]
        for n in pending:
            if not ranges or n != ranges[-1][-1]+1: ranges.append([n,n])
            else: ranges[-1][-1]=n
        return {"ok":not repair,"schema":"hapa.card.origin-adapter-health.v1","origin_node":self.origin_node,
                "source_head":source_head,"acknowledged_head":ack_head,"pending_ranges":ranges,"pending_count":len(pending),
                "failures":failures,"repair_states":repair,"evidence_links":list(evidence_links or [])}
