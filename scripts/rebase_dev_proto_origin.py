#!/usr/bin/env python3
from __future__ import annotations
import argparse,json,sys
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from hapa_overwind import settings  # noqa:E402
from hapa_overwind.fleet_backfill import load_dev_proto_cards,rebase_origin_adapter_from_ledger  # noqa:E402
from hapa_overwind.fleet_origins import reconcile_origin  # noqa:E402
def main():
 p=argparse.ArgumentParser();p.add_argument('--execute',action='store_true');p.add_argument('--path',default=str(settings.DATA_DIR/'backfill-origins'/'hapa-dev-proto.sqlite3'));args=p.parse_args();path=Path(args.path);desired=load_dev_proto_cards()
 if not args.execute:
  print(json.dumps({'ok':True,'dry_run':True,'origin_node':'hapa-dev-proto','desired_source_cards':len(desired),'path':str(path)},indent=2));return 0
 rebase=rebase_origin_adapter_from_ledger('hapa-dev-proto',path);reconcile=reconcile_origin('hapa-dev-proto',desired,path);report={'ok':rebase['ok'] and reconcile['ok'],'dry_run':False,'rebase':rebase,'reconcile':reconcile};print(json.dumps(report,indent=2));return 0 if report['ok'] else 1
if __name__=='__main__':raise SystemExit(main())
