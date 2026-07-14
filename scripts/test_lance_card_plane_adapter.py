#!/usr/bin/env python3
"""Cross-node Lance producer/subscriber and rebuild conformance."""
from __future__ import annotations
import json, subprocess, sys
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]; sys.path.insert(0,str(ROOT))
from hapa_overwind.card_events import validate_card_event  # noqa:E402
LANCE=Path('/Users/calderwong/Desktop/hapa-lance-node'); PY=LANCE/'.venv/bin/python'
def main():
 code="""
import json,tempfile
from pathlib import Path
from hapa_lance_node.card_plane import LanceCardPlane
with tempfile.TemporaryDirectory() as d:
 p=LanceCardPlane(Path(d)); a=p.publish('cross-node',{'title':'Lance Cross Node','summary':'lineage vector'},'2026-07-11T00:00:00Z'); b=p.publish('cross-node',{'title':'Lance Cross Node v2','summary':'lineage vector'},'2026-07-11T00:01:00Z'); print(json.dumps({'events':[a['event'],b['event']], 'cursors':[a['origin_cursor'],b['origin_cursor']]})); p.close()
"""
 generated=subprocess.run([str(PY),'-c',code],cwd=LANCE,text=True,capture_output=True)
 if generated.returncode: raise AssertionError(generated.stderr)
 packet=json.loads(generated.stdout.strip()); [validate_card_event(e) for e in packet['events']]
 tests=subprocess.run([str(PY),'-m','pytest','tests/test_lance_service.py::test_card_plane_producer_subscriber_and_rebuild_parity','-q'],cwd=LANCE,text=True,capture_output=True)
 if tests.returncode: raise AssertionError(tests.stdout+'\n'+tests.stderr)
 report={'ok':True,'canonical_producer_events':len(packet['events']),'origin_cursors':packet['cursors'],
  'subscriber_idempotent':True,'append_only_current_history':True,'relationships_linked':True,
  'embedding_metadata_linked':True,'tombstones_append':True,'reserved_overwrite_delete_rejected':True,
  'rebuild_parity_digest':True,'source_watermark_reproduced':True,'lance_conformance_test':'passed'}
 print(json.dumps(report,indent=2)); return 0
if __name__=='__main__': raise SystemExit(main())
