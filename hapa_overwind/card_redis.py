"""Rebuildable Redis hot plane for committed Universal Hapa Card events."""

from __future__ import annotations

import json
import subprocess
from typing import Any, Dict, Mapping, Optional

from .card_contract import canonical_json
from .card_ledger import CardLedgerError, psql


REDIS_CLI = "/opt/homebrew/bin/redis-cli"
DEFAULT_PREFIX = "hapa:cards:v1"
DEFAULT_HEAD_TTL_SECONDS = 604800
DEFAULT_STREAM_MAXLEN = 100000
DEFAULT_KEY_BUDGET = 1000000


def _redis(*parts: str, json_output: bool = False) -> str:
    command = [REDIS_CLI]
    if json_output:
        command.append("--json")
    command.extend(parts)
    proc = subprocess.run(command, text=True, capture_output=True, check=False)
    if proc.returncode != 0:
        raise RuntimeError(proc.stderr.strip() or f"Redis command failed: {parts[0]}")
    return proc.stdout.strip()


def apply_card_hot_event(item: Mapping[str, Any]) -> Dict[str, Any]:
    """Apply one committed outbox event without allowing an older event to regress a head."""
    event = item["event"]
    config = item.get("subscriber_config") or {}
    prefix = str(config.get("key_prefix") or DEFAULT_PREFIX)
    ttl = int(config.get("head_ttl_seconds") or DEFAULT_HEAD_TTL_SECONDS)
    maxlen = int(config.get("stream_maxlen") or DEFAULT_STREAM_MAXLEN)
    event_id = str(item["event_id"])
    card_id = str(item["card_id"])
    position = int(item["ledger_position"])
    tombstoned = item["event_type"] == "card.tombstoned"
    packet = {
        "schema": "hapa.card.redis-hot-head.v1",
        "card_id": card_id,
        "event_id": event_id,
        "committed_ledger_position": position,
        "revision": int(event["revision"]["resulting"]),
        "event_digest": event["digests"]["event"],
        "event_type": item["event_type"],
        "origin_node": event["origin"]["node"],
        "updated_at": event["received_at"],
        "tombstoned": tombstoned,
    }
    raw = canonical_json(packet)
    script = """
    local current = tonumber(redis.call('GET', KEYS[3]) or '-1')
    local incoming = tonumber(ARGV[3])
    if redis.call('EXISTS', KEYS[1]) == 1 then return 0 end
    redis.call('SET', KEYS[1], ARGV[1], 'EX', ARGV[4])
    if current > incoming then return -1 end
    local caches = redis.call('SMEMBERS', KEYS[8])
    for _, cache_key in ipairs(caches) do redis.call('DEL', cache_key) end
    redis.call('DEL', KEYS[8])
    redis.call('SET', KEYS[2], ARGV[2], 'EX', ARGV[4])
    redis.call('SET', KEYS[3], ARGV[3], 'EX', ARGV[4])
    redis.call('ZADD', KEYS[5], ARGV[3], ARGV[1])
    redis.call('ZADD', KEYS[6], ARGV[5], ARGV[1])
    if ARGV[6] == '1' then
      redis.call('SREM', KEYS[4], ARGV[1]); redis.call('SADD', KEYS[7], ARGV[1])
    else
      redis.call('SADD', KEYS[4], ARGV[1]); redis.call('SREM', KEYS[7], ARGV[1])
    end
    redis.call('XADD', KEYS[9], 'MAXLEN', '~', ARGV[7], '*',
      'event_id', ARGV[8], 'card_id', ARGV[1], 'ledger_position', ARGV[3], 'payload', ARGV[2])
    return 1
    """
    keys = [
        f"{prefix}:effect:{event_id}", f"{prefix}:head:{card_id}", f"{prefix}:version:{card_id}",
        f"{prefix}:cards:active", f"{prefix}:index:ledger", f"{prefix}:index:revision",
        f"{prefix}:cards:tombstoned", f"{prefix}:invalidate:{card_id}", f"{prefix}:stream",
    ]
    result = int(_redis("EVAL", script, str(len(keys)), *keys, card_id, raw, str(position), str(ttl),
                        str(packet["revision"]), "1" if tombstoned else "0", str(maxlen), event_id))
    return {"ok": True, "result": result, "applied_to_head": result == 1, "packet": packet,
            "effect_ref": f"redis:{prefix}:head:{card_id}"}


def cache_card_query(prefix: str, query_digest: str, value: Mapping[str, Any], card_ids: list[str], *, ttl_seconds: int = 60) -> str:
    key = f"{prefix}:query:{query_digest}"
    _redis("SET", key, canonical_json(value), "EX", str(ttl_seconds))
    for card_id in card_ids:
        registry = f"{prefix}:invalidate:{card_id}"
        _redis("SADD", registry, key)
        _redis("EXPIRE", registry, str(ttl_seconds))
    return key


def ensure_card_stream_group(prefix: str, group: str, *, start_id: str = "0") -> None:
    proc = subprocess.run([REDIS_CLI, "XGROUP", "CREATE", f"{prefix}:stream", group, start_id, "MKSTREAM"],
                          text=True, capture_output=True, check=False)
    if proc.returncode != 0 and "BUSYGROUP" not in proc.stderr:
        raise RuntimeError(proc.stderr.strip())


def read_card_stream(prefix: str, group: str, consumer: str, *, count: int = 100) -> Any:
    raw = _redis("XREADGROUP", "GROUP", group, consumer, "COUNT", str(count), "STREAMS", f"{prefix}:stream", ">", json_output=True)
    return json.loads(raw) if raw else []


def ack_card_stream(prefix: str, group: str, stream_id: str) -> int:
    return int(_redis("XACK", f"{prefix}:stream", group, stream_id))


def reclaim_card_stream(prefix: str, group: str, consumer: str, *, min_idle_ms: int = 0, start_id: str = "0-0") -> Any:
    raw = _redis("XAUTOCLAIM", f"{prefix}:stream", group, consumer, str(min_idle_ms), start_id, "COUNT", "100", json_output=True)
    return json.loads(raw) if raw else []


def replay_card_hot_plane(prefix: str, *, database: Optional[str] = None, reset: bool = True) -> Dict[str, Any]:
    """Rebuild Redis only from committed Postgres outbox rows."""
    if reset:
        keys = _redis("--scan", "--pattern", f"{prefix}:*").splitlines()
        if keys:
            _redis("UNLINK", *keys)
    proc = psql("SELECT coalesce(jsonb_agg(jsonb_build_object('subscriber_id','redis-replay','subscriber_kind','redis','subscriber_config',jsonb_build_object('key_prefix',"
                + "'" + prefix.replace("'", "''") + "'" + "),'event_id',event_id,'outbox_id',outbox_id,'ledger_position',ledger_position,'card_id',card_id,'event_type',event_type,'event',payload) ORDER BY ledger_position),'[]'::jsonb)::text FROM hapa_card_outbox;",
                database=database)
    if proc.returncode != 0:
        raise CardLedgerError(proc.stderr.strip())
    raw = next((line.strip() for line in proc.stdout.splitlines() if line.strip()), "[]")
    items = json.loads(raw)
    if reset and items:
        def resp(*parts: Any) -> bytes:
            values = [str(part).encode("utf-8") for part in parts]
            return b"*" + str(len(values)).encode() + b"\r\n" + b"".join(b"$" + str(len(value)).encode() + b"\r\n" + value + b"\r\n" for value in values)
        commands = bytearray()
        for item in items:
            event=item["event"];config=item.get("subscriber_config") or {};ttl=int(config.get("head_ttl_seconds") or DEFAULT_HEAD_TTL_SECONDS);maxlen=int(config.get("stream_maxlen") or DEFAULT_STREAM_MAXLEN);card_id=str(item["card_id"]);event_id=str(item["event_id"]);position=int(item["ledger_position"]);tombstoned=item["event_type"]=="card.tombstoned"
            packet={"schema":"hapa.card.redis-hot-head.v1","card_id":card_id,"event_id":event_id,"committed_ledger_position":position,"revision":int(event["revision"]["resulting"]),"event_digest":event["digests"]["event"],"event_type":item["event_type"],"origin_node":event["origin"]["node"],"updated_at":event["received_at"],"tombstoned":tombstoned};raw=canonical_json(packet)
            commands+=resp("SET",f"{prefix}:effect:{event_id}",card_id,"EX",ttl);commands+=resp("SET",f"{prefix}:head:{card_id}",raw,"EX",ttl);commands+=resp("SET",f"{prefix}:version:{card_id}",position,"EX",ttl);commands+=resp("ZADD",f"{prefix}:index:ledger",position,card_id);commands+=resp("ZADD",f"{prefix}:index:revision",packet["revision"],card_id)
            if tombstoned:commands+=resp("SREM",f"{prefix}:cards:active",card_id)+resp("SADD",f"{prefix}:cards:tombstoned",card_id)
            else:commands+=resp("SADD",f"{prefix}:cards:active",card_id)+resp("SREM",f"{prefix}:cards:tombstoned",card_id)
            commands+=resp("XADD",f"{prefix}:stream","MAXLEN","~",maxlen,"*","event_id",event_id,"card_id",card_id,"ledger_position",position,"payload",raw)
        proc=subprocess.run([REDIS_CLI,"--pipe"],input=bytes(commands),capture_output=True,check=False)
        if proc.returncode or b"errors: 0" not in proc.stdout:raise RuntimeError((proc.stderr or proc.stdout).decode(errors="replace"))
        return {"ok":True,"source":"committed_postgres_outbox","events_replayed":len(items),"head_updates":len({x['card_id'] for x in items}),"bulk_pipeline":True}
    applied = 0
    for item in items:applied += int(apply_card_hot_event(item)["applied_to_head"])
    return {"ok": True, "source": "committed_postgres_outbox", "events_replayed": len(items), "head_updates": applied,"bulk_pipeline":False}


def redis_card_plane_status(prefix: str, *, database: Optional[str] = None, key_budget: int = DEFAULT_KEY_BUDGET) -> Dict[str, Any]:
    keys = [key for key in _redis("--scan", "--pattern", f"{prefix}:*").splitlines() if key]
    info = _redis("INFO", "memory")
    fields = {}
    for line in info.splitlines():
        if ":" in line and not line.startswith("#"):
            key, value = line.strip().split(":", 1)
            fields[key] = value
    policy_raw = _redis("CONFIG", "GET", "maxmemory-policy").splitlines()
    policy = policy_raw[-1] if policy_raw else "unknown"
    proc = psql("""
      SELECT coalesce(jsonb_object_agg(card_id, jsonb_build_object(
        'ledger_position', ledger_position, 'event_digest', payload->'digests'->>'event')),'{}'::jsonb)::text
      FROM (SELECT DISTINCT ON (card_id) card_id, ledger_position, payload
            FROM hapa_card_outbox ORDER BY card_id, ledger_position DESC) latest;
    """, database=database)
    expected = {}
    if proc.returncode == 0:
        raw = next((line.strip() for line in proc.stdout.splitlines() if line.strip()), "{}")
        expected = json.loads(raw)
    actual = {}
    head_keys = [key for key in keys if f"{prefix}:head:" in key]
    for start in range(0, len(head_keys), 500):
        batch = head_keys[start:start + 500]
        values = json.loads(_redis("MGET", *batch, json_output=True)) if batch else []
        for raw in values:
            if raw:
                packet = json.loads(raw)
                actual[packet["card_id"]] = packet
    missing = sorted(set(expected) - set(actual))
    orphaned = sorted(set(actual) - set(expected))
    stale = sorted(card_id for card_id in set(expected) & set(actual)
                   if int(actual[card_id]["committed_ledger_position"]) < int(expected[card_id]["ledger_position"]))
    ahead = sorted(card_id for card_id in set(expected) & set(actual)
                   if int(actual[card_id]["committed_ledger_position"]) > int(expected[card_id]["ledger_position"]))
    return {
        "ok": len(keys) <= key_budget and not ahead,
        "prefix": prefix,
        "key_count": len(keys),
        "key_budget": key_budget,
        "budget_exceeded": len(keys) > key_budget,
        "used_memory": int(fields.get("used_memory", "0")),
        "maxmemory": int(fields.get("maxmemory", "0")),
        "maxmemory_policy": policy,
        "durability": "rebuildable_from_postgres_outbox",
        "expected_heads": len(expected),
        "actual_heads": len(actual),
        "missing_heads": missing,
        "stale_heads": stale,
        "ahead_heads": ahead,
        "orphaned_heads": orphaned,
        "stale_key_count": len(stale) + len(orphaned),
    }
