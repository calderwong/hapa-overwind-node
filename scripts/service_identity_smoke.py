#!/usr/bin/env python3
from __future__ import annotations

import json
import statistics
import time
from pathlib import Path
from urllib.request import Request, urlopen


BASE_URL = "http://127.0.0.1:8788"
TOKEN_FILE = Path.home() / ".hapa-overwind/.node_token"


def fetch(path: str, token: str = "") -> tuple[dict, float]:
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    request = Request(f"{BASE_URL}{path}", headers=headers)
    started = time.perf_counter()
    with urlopen(request, timeout=5) as response:
        payload = json.loads(response.read().decode("utf-8"))
    return payload, (time.perf_counter() - started) * 1000


def percentile(values: list[float], percentile_value: float) -> float:
    ordered = sorted(values)
    index = min(len(ordered) - 1, max(0, round((len(ordered) - 1) * percentile_value)))
    return ordered[index]


def main() -> int:
    token = TOKEN_FILE.read_text(encoding="utf-8").strip()
    health_samples = []
    health = None
    for _ in range(25):
        health, elapsed = fetch("/health")
        health_samples.append(elapsed)
    ready, ready_ms = fetch("/ready")
    capabilities, capabilities_ms = fetch("/capabilities", token)
    report = {
        "ok": bool(
            health
            and health.get("ok")
            and health.get("node") == "hapa-overwind-node"
            and health.get("service") == "overwind"
            and health.get("auth_configured") is True
            and ready.get("ok")
            and capabilities.get("node") == "hapa-overwind-node"
            and capabilities.get("service") == "overwind"
            and percentile(health_samples, 0.95) < 100
        ),
        "service": health,
        "health_latency_ms": {
            "samples": len(health_samples),
            "min": round(min(health_samples), 3),
            "median": round(statistics.median(health_samples), 3),
            "p95": round(percentile(health_samples, 0.95), 3),
            "max": round(max(health_samples), 3),
            "slo_ms": 100,
        },
        "readiness": ready,
        "readiness_request_ms": round(ready_ms, 3),
        "capabilities_contract": capabilities.get("contract"),
        "capabilities_request_ms": round(capabilities_ms, 3),
    }
    print(json.dumps(report, indent=2))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
