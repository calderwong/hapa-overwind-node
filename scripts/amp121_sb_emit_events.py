#!/usr/bin/env python3
"""amp-121: SB outbound event emission into the Overwind Card plane.

Emits SB's calder_twin_memory_events (the durable agent-memory outbox that
amp-110 mirrors into Postgres) as hapa.card.event.v1 packets into Overwind's
Card ledger, under origin node 'hapa-second-brain'. This is the outbound
event edge: every twin memory event becomes a queryable, subscribable Card.

Protocol facts (learned from the live ledger):
- origin.sequence is a per-origin global sequence owned by the wisdom-card
  publisher (max 7428). amp-121 continues it from max+1.
- card.created requires expected_revision=0, no causation, no previous digest.
- card.revised requires expected_revision>0, causation_id, previous digest.
- Cursor = highest amp121 origin_sequence accepted (authoritative, crash-safe).

Usage:
  python3 amp121_sb_emit_events.py [--limit N] [--dry-run]
"""
import argparse
import json
import sqlite3
import subprocess
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, '/Users/calderwong/Desktop/hapa-overwind-node')
from hapa_overwind import settings  # noqa: E402
from hapa_overwind.card_events import make_card_event  # noqa: E402
from hapa_overwind.card_contract import canonical_global_id  # noqa: E402

SB_DB = settings.DEFAULT_SECOND_BRAIN_DB
OVERWIND = 'http://127.0.0.1:8788'
ORIGIN_NODE = 'hapa-second-brain'
STATE_FILE = Path.home() / '.hapa-overwind' / 'amp121_cursor.txt'
TWIN_PREFIX = 'hapa-card:v1:aGFwYS1zZWNvbmQtYnJhaW4:dHdpbi1tZW1vcnk6'


def psql(sql):
    proc = subprocess.run(
        [str(settings.POSTGRES_PSQL), '-h', settings.POSTGRES_HOST, '-d', settings.POSTGRES_DB,
         '-t', '-A', '-F', '|', '-c', sql],
        text=True, capture_output=True, check=False,
    )
    if proc.returncode != 0:
        raise RuntimeError(proc.stderr[:300])
    return proc.stdout


def ledger_cursor():
    """Highest SB outbox rowid already emitted into the Card ledger.

    Keyed by payload.card.body.source_rowid (the SB rowid stamped into every
    amp121 card), so the cursor is crash-safe and namespace-correct even when
    the ledger's global origin_sequence continues past amp121's own batches.
    """
    try:
        out = psql(
            "select coalesce(max((payload->'card'->'body'->>'source_rowid')::bigint),0) "
            "from hapa_card_events where origin_node='hapa-second-brain' "
            "and card_id like '" + TWIN_PREFIX + "%'")
        if out.strip().isdigit():
            return int(out.strip())
    except Exception:  # noqa: BLE001
        pass
    try:
        return int(STATE_FILE.read_text().strip())
    except (FileNotFoundError, ValueError):
        return 0


def origin_head():
    """Global head of the SB origin sequence (owned by wisdom-card publisher)."""
    try:
        out = psql(
            "select coalesce(max(origin_sequence),0) from hapa_card_events "
            "where origin_node='hapa-second-brain'")
        if out.strip().isdigit():
            return int(out.strip())
    except Exception:  # noqa: BLE001
        pass
    return 0


def load_card_state():
    """card_id -> {revision, event_id, event_digest} for existing twin-memory cards."""
    state = {}
    try:
        out = psql(
            "select card_id, resulting_revision, event_id, event_digest from hapa_card_events "
            "where origin_node='hapa-second-brain' and card_id like '" + TWIN_PREFIX + "%' "
            "order by resulting_revision asc")
        for line in out.splitlines():
            parts = line.split('|')
            if len(parts) == 4:
                state[parts[0]] = {'revision': int(parts[1]), 'event_id': parts[2], 'event_digest': parts[3]}
    except Exception:  # noqa: BLE001
        pass
    return state


def save_cursor(v):
    STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
    STATE_FILE.write_text(str(v))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--limit', type=int, default=500)
    ap.add_argument('--dry-run', action='store_true')
    args = ap.parse_args()

    cursor = ledger_cursor()
    con = sqlite3.connect(f'file:{SB_DB}?mode=ro', uri=True)
    con.row_factory = sqlite3.Row
    rows = con.execute(
        "select rowid, * from calder_twin_memory_events where rowid > ? order by rowid limit ?",
        (cursor, args.limit),
    ).fetchall()
    con.close()

    card_state = load_card_state()
    seq_head = max(origin_head(), cursor)

    headers = {
        'Authorization': f'Bearer {settings.TOKEN}',
        'Content-Type': 'application/json',
        'X-Hapa-Origin-Node': ORIGIN_NODE,
    }

    emitted = duplicates = failed = 0
    max_rowid = cursor
    for row in rows:
        seq = row['rowid']
        seq_head += 1
        card_id = canonical_global_id(ORIGIN_NODE, f"twin-memory:{row['event_id']}")
        state = card_state.get(card_id)
        if state is None:
            event_type = 'card.created'
            expected_revision = 0
            previous_digest = None
            causation_id = None
        else:
            event_type = 'card.revised'
            expected_revision = state['revision']
            previous_digest = state['event_digest']
            causation_id = state['event_id']
        packet = make_card_event(
            event_type=event_type,
            card_id=card_id,
            origin_node=ORIGIN_NODE,
            origin_sequence=seq_head,
            lamport=seq_head,
            actor_id=f"agent:{row['agent_id']}",
            actor_type='agent',
            expected_revision=expected_revision,
            previous_event_digest=previous_digest,
            causation_id=causation_id,
            payload={
                'card': {
                    'card_type': 'twin_memory_event',
                    'title': row['title'] or f"Twin memory {row['event_id']}",
                    'owner': f"agent:{row['agent_id']}",
                    'truth_state': row['truth_status'] or 'observed',
                    'body': {
                        'event_id': row['event_id'],
                        'agent_id': row['agent_id'],
                        'event_type': row['event_type'],
                        'memory_type': row['memory_type'] or '',
                        'thread_id': row['thread_id'] or '',
                        'message_id': row['message_id'] or '',
                        'body_md': row['body_md'] or '',
                        'tags_json': row['tags_json'] or '',
                        'source_refs_json': row['source_refs_json'] or '',
                        'confidence': row['confidence'],
                        'privacy': row['privacy'] or 'local-private',
                        'source_rowid': seq,
                        'source_created_at': row['created_at'],
                    },
                },
            },
            occurred_at=row['created_at'],
            received_at=datetime.now(timezone.utc).isoformat(timespec='seconds'),
            correlation_id=f"amp121-{seq}",
            visibility='private' if (row['privacy'] or '') == 'local-private' else 'fleet',
        )
        if args.dry_run:
            print(json.dumps({'dry_run': True, 'seq': seq, 'event_type': event_type, 'card_id': card_id}))
            emitted += 1
            max_rowid = seq
            continue
        req = urllib.request.Request(
            f'{OVERWIND}/v1/cards/events',
            data=json.dumps({'event': packet}).encode('utf-8'),
            headers=headers, method='POST',
        )
        try:
            with urllib.request.urlopen(req, timeout=15) as resp:
                body = json.loads(resp.read())
            outcome = body.get('outcome', '')
            if resp.status in (200, 201):
                if outcome == 'idempotent_duplicate':
                    duplicates += 1
                else:
                    emitted += 1
                    card_state[card_id] = {
                        'revision': packet['revision']['resulting'],
                        'event_id': packet['event_id'],
                        'event_digest': packet['digests']['event'],
                    }
                max_rowid = seq
            else:
                failed += 1
                print(json.dumps({'failed': seq, 'status': resp.status, 'body': str(body)[:200]}), file=sys.stderr)
        except urllib.error.HTTPError as exc:
            detail = exc.read()[:300].decode('utf-8', 'replace') if exc.fp else str(exc)
            if exc.code == 409 and 'idempotent' in detail:
                duplicates += 1
                max_rowid = seq
            else:
                failed += 1
                print(json.dumps({'failed': seq, 'http': exc.code, 'detail': detail}), file=sys.stderr)
        except Exception as exc:  # noqa: BLE001
            failed += 1
            print(json.dumps({'failed': seq, 'error': str(exc)[:200]}), file=sys.stderr)
        time.sleep(0.01)

    if max_rowid > cursor:
        save_cursor(max_rowid)
    print(json.dumps({'ok': failed == 0, 'emitted': emitted, 'duplicates': duplicates,
                      'failed': failed, 'cursor_before': cursor, 'cursor_after': max_rowid,
                      'dry_run': args.dry_run}))
    sys.exit(0 if failed == 0 else 1)


if __name__ == '__main__':
    main()
