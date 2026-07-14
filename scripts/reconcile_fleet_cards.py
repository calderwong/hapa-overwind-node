#!/usr/bin/env python3
import json,sys
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]; sys.path.insert(0,str(ROOT))
from hapa_overwind.fleet_reconcile import reconcile_serving
result=reconcile_serving(); print(json.dumps(result,indent=2)); raise SystemExit(0 if result['ok'] else 1)
