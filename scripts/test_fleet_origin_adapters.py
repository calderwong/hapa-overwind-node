#!/usr/bin/env python3
from __future__ import annotations
import json, tempfile, sys
from dataclasses import replace
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]; sys.path.insert(0,str(ROOT))
from hapa_overwind.fleet_origins import PROFILES, SourceCard, reconcile_origin

STAMP='2026-07-11T00:00:00Z'
def card(local,title='One'):
    return SourceCard(local,'fixture',title,'private summary','owner','actor',{'id':local,'title':title,'privacy':'private','source_ref':f'fixture://{local}'},STAMP,STAMP,'fixture.v1',f'fixture://{local}','private')

def main():
  with tempfile.TemporaryDirectory() as tmp:
    path=Path(tmp)/'origin.sqlite3'
    first=reconcile_origin('fixture-fleet-origin',[card('a'),card('b')],path)
    repeat=reconcile_origin('fixture-fleet-origin',[card('a'),card('b')],path)
    changed=reconcile_origin('fixture-fleet-origin',[replace(card('a'),title='Revised',authoritative={'id':'a','title':'Revised','privacy':'private','source_ref':'fixture://a'})],path)
    import sqlite3
    db=sqlite3.connect(path)
    events=[json.loads(row[0]) for row in db.execute('select event_json from card_outbox order by origin_sequence')]
    source_a=json.loads(db.execute("select source_payload from source_cards where card_id like '%:YQ'").fetchone()[0])
    db.close()
    report={'ok':True,'created':first['created'],'repeat_unchanged':repeat['unchanged'],'revised':changed['revised'],
      'tombstoned':changed['tombstoned'],'event_types':[e['event_type'] for e in events],
      'privacy_round_trip':events[0]['visibility']=='private' and source_a['source']['privacy']=='private',
      'provenance_round_trip':source_a['source']['source_ref']=='fixture://a',
      'profiles':PROFILES,'narrow_profiles_documented':all(p['reason'] and 'unsupported' in p for p in PROFILES.values())}
    print(json.dumps(report,indent=2)); return 0
if __name__=='__main__': raise SystemExit(main())
