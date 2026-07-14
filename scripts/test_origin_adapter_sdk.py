#!/usr/bin/env python3
"""Synthetic producer conformance for the offline origin adapter SDK."""
from __future__ import annotations
import json, tempfile, sys
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]; sys.path.insert(0,str(ROOT))
from hapa_overwind.card_contract import canonical_global_id, normalize_card  # noqa:E402
from hapa_overwind.card_events import make_card_event  # noqa:E402
from hapa_overwind.origin_sdk import OriginAdapterError, OriginCardAdapter  # noqa:E402

STAMP="2026-07-11T00:00:00Z"

def envelope(origin,local,title,revision):
    return normalize_card(origin_node=origin,origin_local_id=local,authoritative={"id":local,"title":title},
      card_type="sdk_fixture",title=title,summary="",owner="sdk-test",actor="sdk-test",truth_state="origin-acknowledged",
      visibility="fleet",revision=revision,origin_created_at=STAMP,origin_updated_at=STAMP,acknowledged_at=STAMP,
      source_schema="sdk.fixture.v1",source_ref=f"fixture://sdk/{local}")

def event(kind,card_id,origin,seq,expected,previous,payload,causation=None):
    return make_card_event(event_type=kind,card_id=card_id,origin_node=origin,origin_sequence=seq,lamport=seq,
      actor_id="sdk-test",actor_type="system",expected_revision=expected,previous_event_digest=previous,payload=payload,
      occurred_at=STAMP,received_at=STAMP,correlation_id="sdk-conformance",causation_id=causation)

def main():
  with tempfile.TemporaryDirectory() as tmp:
    path=Path(tmp)/"producer.sqlite3"; origin="synthetic-sdk-origin"; card_id=canonical_global_id(origin,"card-1")
    target=canonical_global_id(origin,"target")
    e1=event("card.created",card_id,origin,1,0,None,{"card":envelope(origin,"card-1","SDK Card",1)})
    e2=event("card.revised",card_id,origin,2,1,e1["digests"]["event"],{"card":envelope(origin,"card-1","SDK Card v2",2)},e1["event_id"])
    e3=event("card.comment.appended",card_id,origin,3,2,e2["digests"]["event"],{"comment_id":"c1","body":"hello","reply_to_comment_id":None},e2["event_id"])
    e4=event("card.relationship.appended",card_id,origin,4,3,e3["digests"]["event"],{"relationship_id":"r1","relationship_type":"related_to","operation":"add","source_card_id":card_id,"target_card_id":target},e3["event_id"])
    e5=event("card.tombstoned",card_id,origin,5,4,e4["digests"]["event"],{"reason":"fixture"},e4["event_id"])
    adapter=OriginCardAdapter(path,origin)
    outcomes=[adapter.commit_mutation(e,{"source_revision":e["revision"]["resulting"]}) for e in [e1,e2,e3,e4,e5]]
    duplicate=adapter.commit_mutation(e1,{"source_revision":1})
    before_gap=adapter.db.execute("SELECT count(*) FROM source_cards").fetchone()[0]
    gap=event("card.restored",card_id,origin,7,5,e5["digests"]["event"],{"reason":"gap-test"},e5["event_id"])
    try: adapter.commit_mutation(gap,{"source_revision":6}); gap_rejected=False
    except OriginAdapterError: gap_rejected=True
    atomic_gap=before_gap==adapter.db.execute("SELECT count(*) FROM source_cards").fetchone()[0]
    offline=adapter.upload(lambda events: (_ for _ in ()).throw(ConnectionError("synthetic offline")))
    pending_before=adapter.health(["fixture://offline"]); adapter.close()
    restarted=OriginCardAdapter(path,origin)
    def durable_sender(events):
      return {"results":[{"event_id":e["event_id"],"outcome":"accepted","durable":True,
                          "origin_sequence":e["origin"]["sequence"]} for e in events]}
    uploaded=restarted.upload(durable_sender); final=restarted.health(["fixture://sdk-conformance"])
    repair=OriginCardAdapter(Path(tmp)/"repair.sqlite3",origin)
    repair.record_unpaired_source_mutation(card_id,1,{"unpaired":True}); repair_health=repair.health(); repair.close()
    dead=OriginCardAdapter(Path(tmp)/"dead.sqlite3",origin); dead.commit_mutation(e1,{"source_revision":1})
    dead.upload(lambda events: (_ for _ in ()).throw(ConnectionError("persistent offline")),max_attempts=1)
    dead_letter_state=dead.db.execute("SELECT state FROM card_outbox WHERE event_id=?",(e1["event_id"],)).fetchone()[0]; dead.close()
    report={"ok":True,"events":[e["event_type"] for e in [e1,e2,e3,e4,e5]],
      "all_mutations_committed_pending":all(x["outcome"]=="committed_pending_ack" for x in outcomes),
      "duplicate_outcome":duplicate["outcome"],"offline_preserved_pending":not offline["ok"] and pending_before["pending_count"]==5,
      "restart_recovered_spool":uploaded["acknowledged"]==5,"source_head":final["source_head"],
      "acknowledged_head":final["acknowledged_head"],"pending_ranges":final["pending_ranges"],
      "failures":final["failures"],"missing_range_rejected":gap_rejected,"atomic_gap_rollback":atomic_gap,
      "explicit_repair_state":repair_health["repair_states"][0]["repair_state"],
      "dead_letter_state":dead_letter_state,
      "capabilities":restarted.capability_manifest(),"evidence_links":final["evidence_links"]}
    restarted.close(); print(json.dumps(report,indent=2)); return 0
if __name__=="__main__": raise SystemExit(main())
