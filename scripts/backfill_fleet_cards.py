#!/usr/bin/env python3
from __future__ import annotations
import argparse,json,sys
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]; sys.path.insert(0,str(ROOT))
from hapa_overwind import settings
from hapa_overwind.fleet_backfill import reconcile_backfill,upload_backfill
def main():
 p=argparse.ArgumentParser(); p.add_argument('--root',type=Path); p.add_argument('--upload',action='store_true'); p.add_argument('--url',default='http://127.0.0.1:8788'); p.add_argument('--token',default=settings.TOKEN); p.add_argument('--batch-size',type=int,default=100); a=p.parse_args()
 backfill=reconcile_backfill(a.root); upload=upload_backfill(a.url,a.token,a.root,a.batch_size) if a.upload else None
 report={'ok':backfill['ok'] and (upload is None or upload['ok']),'backfill':backfill,'upload':upload}; print(json.dumps(report,indent=2)); return 0 if report['ok'] else 1
if __name__=='__main__': raise SystemExit(main())
