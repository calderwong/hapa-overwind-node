#!/usr/bin/env python3
from __future__ import annotations
import argparse, json, sys
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]; sys.path.insert(0,str(ROOT))
from hapa_overwind import settings
from hapa_overwind.fleet_origins import reconcile_all, upload_all

def main() -> int:
    parser=argparse.ArgumentParser()
    parser.add_argument('--root',type=Path)
    parser.add_argument('--upload',action='store_true')
    parser.add_argument('--url',default='http://127.0.0.1:8788')
    parser.add_argument('--token',default=settings.TOKEN)
    parser.add_argument('--batch-size',type=int,default=50)
    args=parser.parse_args()
    reconcile=reconcile_all(args.root)
    upload=None
    if args.upload:
        if not args.token: raise SystemExit('Overwind token is required')
        upload=upload_all(args.url,args.token,args.root,args.batch_size)
    report={'ok':reconcile['ok'] and (upload is None or upload['ok']),'reconcile':reconcile,'upload':upload}
    print(json.dumps(report,indent=2)); return 0 if report['ok'] else 1
if __name__=='__main__': raise SystemExit(main())
