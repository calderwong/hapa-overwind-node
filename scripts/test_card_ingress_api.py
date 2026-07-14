#!/usr/bin/env python3
"""Exercise Card ingress over real HTTP + CLI with disposable Postgres."""

from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from hapa_overwind import settings  # noqa: E402
from hapa_overwind.card_contract import canonical_global_id, normalize_card  # noqa: E402
from hapa_overwind.card_events import make_card_event  # noqa: E402
from hapa_overwind.card_ledger import apply_card_ledger_schema, psql  # noqa: E402


PG_BIN = settings.POSTGRES_PSQL.parent
STAMP = "2026-07-11T00:00:00Z"
TOKEN = "card-ingress-test-token"


def database_command(name: str, database: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run([str(PG_BIN / name), "-h", settings.POSTGRES_HOST, database], text=True, capture_output=True, check=False)


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def http_json(port: int, path: str, *, body=None, token=True, origins=None):
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {TOKEN}"
    if origins:
        headers["X-Hapa-Origin-Node"] = ",".join(origins)
    data = json.dumps(body).encode("utf-8") if body is not None else None
    request = Request(f"http://127.0.0.1:{port}{path}", data=data, headers=headers, method="POST" if body is not None else "GET")
    try:
        with urlopen(request, timeout=10) as response:
            return response.status, json.loads(response.read().decode("utf-8"))
    except HTTPError as exc:
        return exc.code, json.loads(exc.read().decode("utf-8"))


def envelope(origin: str, local_id: str, title: str):
    return normalize_card(
        origin_node=origin, origin_local_id=local_id, authoritative={"id": local_id, "title": title},
        card_type="api_fixture", title=title, summary="", owner="api-test", actor="api-test",
        truth_state="origin-acknowledged", visibility="fleet", revision=1,
        origin_created_at=STAMP, origin_updated_at=STAMP, acknowledged_at=STAMP,
        source_schema="api.fixture.v1", source_ref=f"fixture://{origin}/{local_id}",
    )


def event(event_type, card_id, origin, sequence, revision, previous, payload, causation=None):
    return make_card_event(
        event_type=event_type, card_id=card_id, origin_node=origin, origin_sequence=sequence,
        lamport=sequence, actor_id="api-test", actor_type="system", expected_revision=revision,
        previous_event_digest=previous, payload=payload, occurred_at=STAMP, received_at=STAMP,
        correlation_id=f"corr:{origin}:{card_id}", causation_id=causation,
    )


def scalar(sql: str, database: str) -> str:
    proc = psql(sql, database=database)
    if proc.returncode != 0:
        raise AssertionError(proc.stderr)
    return next((line.strip() for line in proc.stdout.splitlines() if line.strip()), "")


def main() -> int:
    database = f"hapa_overwind_ingress_test_{os.getpid()}"
    createdb = database_command("createdb", database)
    if createdb.returncode != 0:
        raise AssertionError(createdb.stderr)
    server = None
    try:
        apply_card_ledger_schema(database=database)
        port = free_port()
        env = dict(os.environ)
        env.update({
            "HAPA_OVERWIND_POSTGRES_DB": database,
            "HAPA_OVERWIND_TOKEN": TOKEN,
            "HAPA_OVERWIND_HOST": "127.0.0.1",
            "HAPA_OVERWIND_PORT": str(port),
        })
        server = subprocess.Popen(
            [sys.executable, "-m", "hapa_overwind", "serve", "--host", "127.0.0.1", "--port", str(port)],
            cwd=ROOT, env=env, text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        )
        for _ in range(50):
            try:
                with urlopen(f"http://127.0.0.1:{port}/health", timeout=1) as response:
                    if response.status == 200:
                        break
            except (URLError, OSError):
                time.sleep(0.1)
        else:
            raise AssertionError("temporary ingress server did not become healthy")

        origin = "api-origin-a"
        card_id = canonical_global_id(origin, "card-001")
        created = event("card.created", card_id, origin, 1, 0, None, {"card": envelope(origin, "card-001", "API Card")})
        unauthorized_status, _ = http_json(port, "/v1/cards/events", body={"event": created}, token=False, origins=[origin])
        if unauthorized_status != 401:
            raise AssertionError("Card ingress accepted a request without bearer auth")
        status, ack = http_json(port, "/v1/cards/events", body={"event": created}, origins=[origin])
        required_ack = {"event_id", "revision", "origin_ack", "overwind_watermark", "receipt_id", "event_digest"}
        if status != 201 or not ack.get("ok") or not required_ack.issubset(ack):
            raise AssertionError(f"durable create acknowledgement invalid: {status} {ack}")
        duplicate_status, duplicate = http_json(port, "/v1/cards/events", body={"event": created}, origins=[origin])
        if duplicate_status != 200 or duplicate.get("outcome") != "idempotent_duplicate":
            raise AssertionError("duplicate HTTP retry was not idempotent")

        revised = event("card.revised", card_id, origin, 2, 1, created["digests"]["event"], {"card": envelope(origin, "card-001", "API Card v2")}, created["event_id"])
        comment = event("card.comment.appended", card_id, origin, 3, 2, revised["digests"]["event"], {"comment_id": "api-comment-001", "body": "Batch comment", "reply_to_comment_id": None}, revised["event_id"])
        batch_status, batch = http_json(port, "/v1/cards/events/batch", body={"events": [comment, revised]}, origins=[origin])
        if batch_status != 200 or not batch.get("ok") or batch.get("accepted_count") != 2 or any(result.get("outcome") != "accepted" for result in batch["results"]):
            raise AssertionError(f"reordered batch did not converge: {batch_status} {batch}")

        gap = event("card.revised", card_id, origin, 5, 3, comment["digests"]["event"], {"card": envelope(origin, "card-001", "Gap")}, comment["event_id"])
        gap_status, gap_result = http_json(port, "/v1/cards/events", body={"event": gap}, origins=[origin])
        if gap_status != 409 or gap_result.get("outcome") != "origin_sequence_gap":
            raise AssertionError("missing origin range did not return explicit gap response")

        poison_origin = "api-poison-origin"
        poison_id = canonical_global_id(poison_origin, "poison")
        poison = event("card.created", poison_id, poison_origin, 1, 0, None, {"card": envelope(poison_origin, "poison", "Poison")})
        poison["payload"]["card"]["title"] = "tampered without digest update"
        valid_origin = "api-valid-origin"
        valid_id = canonical_global_id(valid_origin, "valid")
        valid = event("card.created", valid_id, valid_origin, 1, 0, None, {"card": envelope(valid_origin, "valid", "Independent valid")})
        partial_status, partial = http_json(port, "/v1/cards/events/batch", body={"events": [poison, valid]}, origins=[poison_origin, valid_origin])
        outcomes = {result.get("event_id"): result.get("outcome") for result in partial.get("results", [])}
        if partial_status != 207 or partial.get("failed_count") != 1 or outcomes.get(valid["event_id"]) != "accepted" or outcomes.get(poison["event_id"]) != "invalid_event":
            raise AssertionError(f"poison event blocked independent stream: {partial_status} {partial}")

        mismatch_origin = "api-mismatch-origin"
        mismatch_id = canonical_global_id(mismatch_origin, "mismatch")
        mismatch = event("card.created", mismatch_id, mismatch_origin, 1, 0, None, {"card": envelope(mismatch_origin, "mismatch", "Mismatch")})
        mismatch_status, mismatch_result = http_json(port, "/v1/cards/events", body={"event": mismatch}, origins=[valid_origin])
        if mismatch_status != 403 or mismatch_result.get("outcome") != "origin_identity_mismatch":
            raise AssertionError("origin identity mismatch was not rejected")

        cli_origin = "api-cli-origin"
        cli_id = canonical_global_id(cli_origin, "cli")
        cli_event = event("card.created", cli_id, cli_origin, 1, 0, None, {"card": envelope(cli_origin, "cli", "CLI Card")})
        with tempfile.TemporaryDirectory() as temp_dir:
            input_path = Path(temp_dir) / "event.json"
            input_path.write_text(json.dumps({"event": cli_event}), encoding="utf-8")
            cli = subprocess.run(
                [sys.executable, "-m", "hapa_overwind", "card-append-event", "--input", str(input_path), "--origin", cli_origin],
                cwd=ROOT, env=env, text=True, capture_output=True, check=False,
            )
        if cli.returncode != 0 or json.loads(cli.stdout).get("outcome") != "accepted":
            raise AssertionError(f"CLI ingress parity failed: {cli.stdout} {cli.stderr}")

        counts = {
            "events": int(scalar("SELECT count(*) FROM hapa_card_events;", database)),
            "receipts": int(scalar("SELECT count(*) FROM hapa_card_receipts;", database)),
            "outbox": int(scalar("SELECT count(*) FROM hapa_card_outbox;", database)),
            "conflicts": int(scalar("SELECT count(*) FROM hapa_card_conflicts;", database)),
            "valid_independent_events": int(scalar(f"SELECT count(*) FROM hapa_card_events WHERE card_id='{valid_id}';", database)),
        }
        if counts != {"events": 5, "receipts": 5, "outbox": 5, "conflicts": 3, "valid_independent_events": 1}:
            raise AssertionError(f"unexpected durable ingress counts: {counts}")
        report = {
            "ok": True,
            "database": database,
            "database_disposition": "dropped_after_test",
            "http_unauthorized_status": unauthorized_status,
            "single_append_status": status,
            "duplicate_status": duplicate_status,
            "duplicate_outcome": duplicate["outcome"],
            "reordered_batch_status": batch_status,
            "reordered_batch_accepted": batch["accepted_count"],
            "gap_status": gap_status,
            "gap_outcome": gap_result["outcome"],
            "partial_batch_status": partial_status,
            "poison_outcome": outcomes[poison["event_id"]],
            "independent_outcome": outcomes[valid["event_id"]],
            "origin_mismatch_status": mismatch_status,
            "origin_mismatch_outcome": mismatch_result["outcome"],
            "cli_parity": True,
            "durable_counts": counts,
            "ack_fields": sorted(required_ack),
        }
        print(json.dumps(report, indent=2))
        return 0
    finally:
        if server is not None:
            server.terminate()
            try:
                server.wait(timeout=5)
            except subprocess.TimeoutExpired:
                server.kill()
        database_command("dropdb", database)


if __name__ == "__main__":
    raise SystemExit(main())
