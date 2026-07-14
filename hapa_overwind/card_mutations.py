"""Ledger-only convenience APIs for Card create/revise/tombstone/restore."""
from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from typing import Any, Dict, Iterable, Mapping, Optional

from .card_contract import canonical_json, validate_card_envelope
from .card_events import make_card_event
from .card_ingress import classify_ledger_error
from .card_ledger import CardLedgerError, psql


class CardMutationError(RuntimeError):
    def __init__(self, code: str, message: str, status: int, detail: Optional[Mapping[str, Any]] = None):
        super().__init__(message); self.code=code; self.status=status; self.detail=dict(detail or {})


def _lit(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def _request_digest(operation: str, card_id: str, body: Mapping[str, Any]) -> str:
    raw=canonical_json({'operation':operation,'card_id':card_id,'request':dict(body)})
    return 'sha256:'+hashlib.sha256(raw.encode()).hexdigest()


def _idempotent(origin: str, key: str, digest: str, database: Optional[str]) -> Optional[Dict[str, Any]]:
    proc=psql(f"SELECT jsonb_build_object('request_digest',request_digest,'response',response)::text FROM hapa_card_mutation_idempotency WHERE origin_node={_lit(origin)} AND idempotency_key={_lit(key)};",database=database)
    if proc.returncode: raise CardMutationError('ledger_error',proc.stderr.strip(),500)
    raw=next((x.strip() for x in proc.stdout.splitlines() if x.strip()),'')
    if not raw:return None
    found=json.loads(raw)
    if found['request_digest']!=digest:raise CardMutationError('idempotency_conflict','idempotency key was already used with different content',409)
    return {**found['response'],'outcome':'idempotent_duplicate','durable':True,'authoritative_backend':'postgres','http_status':200}


def _head(card_id: str, database: Optional[str]) -> Optional[Dict[str, Any]]:
    proc=psql(f"SELECT jsonb_build_object('revision',revision,'event_id',head_event_id,'event_digest',head_event_digest,'lamport',lamport,'state',state)::text FROM hapa_card_heads WHERE card_id={_lit(card_id)};",database=database)
    if proc.returncode:raise CardMutationError('ledger_error',proc.stderr.strip(),500)
    raw=next((x.strip() for x in proc.stdout.splitlines() if x.strip()),'')
    return json.loads(raw) if raw else None


def _comment_state(card_id: str, comment_id: str, database: Optional[str]) -> Optional[Dict[str, Any]]:
    proc=psql(f"SELECT jsonb_build_object('created_event_id',c.event_id,'latest_content_event_id',coalesce((SELECT e.event_id FROM hapa_card_comment_events e WHERE e.card_id=c.card_id AND e.comment_id=c.comment_id AND e.event_type IN ('card.comment.appended','card.comment.superseded') ORDER BY e.card_revision DESC LIMIT 1),c.event_id))::text FROM hapa_card_comments c WHERE c.card_id={_lit(card_id)} AND c.comment_id={_lit(comment_id)};",database=database)
    if proc.returncode:raise CardMutationError('ledger_error',proc.stderr.strip(),500)
    raw=next((x.strip() for x in proc.stdout.splitlines() if x.strip()),'')
    return json.loads(raw) if raw else None


def mutate_card(operation: str, body: Mapping[str, Any], *, card_id: str='', authenticated_origins: Iterable[str], database: Optional[str]=None) -> Dict[str, Any]:
    if operation not in {'create','revise','tombstone','restore','comment_append','comment_edit','comment_moderate','comment_react','relationship'}:raise CardMutationError('unsupported_operation',operation,400)
    origin=str(body.get('origin_node') or '')
    if not origin or origin not in {str(x) for x in authenticated_origins}:raise CardMutationError('origin_identity_mismatch','authenticated origin does not match request origin',403)
    key=str(body.get('idempotency_key') or '')
    if not key:raise CardMutationError('idempotency_key_required','idempotency_key is required',422)
    sequence=body.get('origin_sequence'); expected=body.get('expected_revision')
    if not isinstance(sequence,int) or sequence<1:raise CardMutationError('invalid_origin_sequence','origin_sequence must be a positive integer',422)
    if not isinstance(expected,int) or expected<0:raise CardMutationError('invalid_expected_revision','expected_revision must be a non-negative integer',422)
    actor=body.get('actor') or {}
    if not isinstance(actor,Mapping) or not actor.get('id') or actor.get('type') not in {'human','agent','service','system'}:raise CardMutationError('invalid_actor','actor.id and a supported actor.type are required',422)
    card=body.get('card')
    if operation in {'create','revise'}:
        if not isinstance(card,Mapping):raise CardMutationError('card_required','card envelope is required',422)
        try:validate_card_envelope(card)
        except Exception as exc:raise CardMutationError('invalid_card',str(exc),422) from exc
        request_card_id=str(card['card_id'])
        if card_id and request_card_id!=card_id:raise CardMutationError('card_id_mismatch','path and envelope Card IDs differ',409)
        card_id=request_card_id
    if not card_id:raise CardMutationError('card_id_required','Card ID is required',422)
    digest=_request_digest(operation,card_id,body)
    if replay:=_idempotent(origin,key,digest,database):return replay
    head=_head(card_id,database)
    if operation=='create':
        if expected!=0:raise CardMutationError('revision_conflict','create must expect revision zero',409)
        if head:raise CardMutationError('revision_conflict','Card already exists',409,{'head_revision':head['revision']})
        event_type='card.created'; payload={'card':dict(card)}; previous=None; causation=None; minimum_lamport=1
    else:
        if not head:raise CardMutationError('card_not_found','Card stream does not exist',404)
        if expected!=head['revision']:raise CardMutationError('revision_conflict','stale expected revision',409,{'expected_revision':expected,'head_revision':head['revision']})
        if operation=='restore' and head['state']!='tombstoned':raise CardMutationError('invalid_state','only tombstoned Cards can be restored',409,{'state':head['state']})
        event_type={'revise':'card.revised','tombstone':'card.tombstoned','restore':'card.restored','comment_append':'card.comment.appended','comment_edit':'card.comment.superseded','comment_moderate':'card.comment.moderated','comment_react':'card.comment.reaction.appended','relationship':'card.relationship.appended'}[operation]
        if operation=='revise':payload={'card':dict(card)}
        elif operation in {'tombstone','restore'}:
            payload={'reason':str(body.get('reason') or '')}
            if not payload['reason']:raise CardMutationError('reason_required','reason is required',422)
        elif operation=='comment_append':payload={'comment_id':str(body.get('comment_id') or ''),'body':str(body.get('body') or ''),'reply_to_comment_id':body.get('reply_to_comment_id')}
        elif operation=='comment_edit':payload={'comment_id':str(body.get('comment_id') or ''),'body':str(body.get('body') or ''),'supersedes_event_id':str(body.get('supersedes_event_id') or '')}
        elif operation=='comment_moderate':payload={'comment_id':str(body.get('comment_id') or ''),'action':str(body.get('action') or ''),'reason':str(body.get('reason') or '')}
        elif operation=='comment_react':payload={'comment_id':str(body.get('comment_id') or ''),'reaction':str(body.get('reaction') or ''),'operation':str(body.get('reaction_operation') or body.get('operation') or '')}
        else:payload={'relationship_id':str(body.get('relationship_id') or ''),'relationship_type':str(body.get('relationship_type') or ''),'operation':str(body.get('relationship_operation') or body.get('operation') or ''),'source_card_id':card_id,'target_card_id':str(body.get('target_card_id') or '')}
        if operation.startswith('comment_'):
            comment_id=payload.get('comment_id') or ''
            existing=_comment_state(card_id,comment_id,database) if comment_id else None
            if operation=='comment_append':
                if existing:raise CardMutationError('comment_id_conflict','comment_id already exists on this Card',409)
                reply=payload.get('reply_to_comment_id')
                if reply and not _comment_state(card_id,str(reply),database):raise CardMutationError('reply_target_not_found','reply target does not exist on this Card',409)
            elif not existing:raise CardMutationError('comment_not_found','comment does not exist on this Card',404)
            elif operation=='comment_edit' and payload.get('supersedes_event_id')!=existing['latest_content_event_id']:
                raise CardMutationError('comment_supersession_conflict','edit must supersede the latest comment content event',409,{'latest_content_event_id':existing['latest_content_event_id']})
        previous=head['event_digest']; causation=str(body.get('causation_id') or head['event_id']); minimum_lamport=int(head['lamport'])+1
    lamport=max(int(body.get('lamport') or sequence),minimum_lamport)
    now=datetime.now(timezone.utc).isoformat().replace('+00:00','Z'); occurred=str(body.get('occurred_at') or now)
    event=make_card_event(event_type=event_type,card_id=card_id,origin_node=origin,origin_sequence=sequence,lamport=lamport,actor_id=str(actor['id']),actor_type=str(actor['type']),expected_revision=expected,previous_event_digest=previous,payload=payload,occurred_at=occurred,received_at=now,correlation_id=str(body.get('correlation_id') or key),causation_id=causation,visibility=str(body.get('visibility') or (card.get('visibility') if isinstance(card,Mapping) else 'fleet') or 'fleet'))
    raw=json.dumps(event,ensure_ascii=False,sort_keys=True,separators=(',',':'))
    proc=psql(f"SELECT hapa_append_card_mutation({_lit(origin)},{_lit(key)},{_lit(digest)},{_lit(raw)}::jsonb)::text;",database=database)
    if proc.returncode:
        code,status=classify_ledger_error(proc.stderr)
        if 'idempotency key content conflict' in proc.stderr.lower():code,status='idempotency_conflict',409
        raise CardMutationError(code,proc.stderr.strip(),status)
    response=json.loads(next(x.strip() for x in proc.stdout.splitlines() if x.strip()))
    return {**response,'durable':True,'authoritative_backend':'postgres','http_status':200 if response.get('outcome')=='idempotent_duplicate' else 201}
