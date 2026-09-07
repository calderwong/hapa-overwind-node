#!/usr/bin/env python3
"""amp-105: preload attach-packs for all projection avatars/scenes into Redis."""
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from hapa_overwind.storage import attach_pack  # noqa: E402

refs = json.loads(Path("/tmp/amp105_refs.json").read_text())
results = {"avatars": 0, "scenes": 0, "failed": []}
t0 = time.time()
for kind in ("avatars", "scenes"):
    et = "avatar" if kind == "avatars" else "scene"
    for ref in refs[kind]:
        try:
            r = attach_pack(et, ref, preload=True)
            if r.get("ok"):
                results[kind] += 1
            else:
                results["failed"].append(f"{et}:{ref}")
        except Exception as exc:  # noqa: BLE001
            results["failed"].append(f"{et}:{ref}: {str(exc)[:80]}")
results["seconds"] = round(time.time() - t0, 1)
Path("/tmp/amp105_preload.json").write_text(json.dumps(results, indent=1))
print(json.dumps(results)[:300])
