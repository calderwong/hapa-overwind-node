#!/usr/bin/env python3
import json
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from hapa_overwind.fleet_subscribers import rebuild_fleet

if __name__ == "__main__":
    report = rebuild_fleet()
    print(json.dumps(report, indent=2))
    raise SystemExit(0 if report["ok"] else 1)
