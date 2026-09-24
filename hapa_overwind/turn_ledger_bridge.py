"""Operator-local, bounded ledger-origin ingress. No Card impersonation or raw import.

Postgres owns acknowledgments. This CLI does not claim Redis/ES publication.
One psql child per operation, stdin payload, 30-second deadline, no shell/retry.
"""
import argparse
import hashlib
import json
import os
import re
import subprocess
from pathlib import Path
from . import settings

SCHEMA='hapa.turn-ledger.batch.v1'
ORIGIN='hapa-turns-ledger'
REF=re.compile(r'HTLS1/semantic:[0-9a-f]{32}/(?:CH|TP|BD|LB)[0-9]{7}')


def canonical(value):
    return json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(',',':'))


def validate(packet):
    if not isinstance(packet,dict) or set(packet)!={'schema','origin','sequence','records'} or packet['schema']!=SCHEMA or packet['origin']!=ORIGIN:
        raise ValueError('invalid_ledger_batch')
    if type(packet['sequence']) is not int or not 1<=packet['sequence']<2**53:raise ValueError('invalid_sequence')
    records=packet['records']
    if not isinstance(records,list) or not 1<=len(records)<=100:raise ValueError('invalid_batch_size')
    refs=set()
    for record in records:
        if not isinstance(record,dict) or set(record)!={'reference','kind','name','summary','members','evidence_results','attribution'}:raise ValueError('invalid_record_fields')
        ref=record['reference']
        if not isinstance(ref,str) or not REF.fullmatch(ref) or ref in refs:raise ValueError('invalid_record_reference')
        refs.add(ref)
        code={'chapters':'CH','topics':'TP','bodies':'BD','libraries':'LB'}.get(record['kind'])
        if not code or ref.rsplit('/',1)[-1][:2]!=code:raise ValueError('invalid_record_kind')
        for field,limit in [('name',160),('summary',4000)]:
            if not isinstance(record[field],str) or not record[field].strip() or len(record[field])>limit:raise ValueError('invalid_record_text')
        for field in ('members','evidence_results'):
            values=record[field]
            if not isinstance(values,list) or len(values)>100000 or any(not isinstance(x,str) or not 1<=len(x)<=250 for x in values) or len(set(values))!=len(values):raise ValueError('invalid_record_refs')
        for member in record['members']:
            if not REF.fullmatch(member) and not re.fullmatch(r'HTLN1/reading:[0-9a-f]{32}/[TE][0-9]{7}',member):raise ValueError('invalid_member_reference')
        a=record['attribution']
        if not isinstance(a,dict) or set(a)!={'actor_ref','agent_ref','model_ref','harness_ref','avatar_ref','reading_edition','review_state'} or a['review_state']!='unreviewed_proposal':raise ValueError('invalid_record_attribution')
        for key,value in a.items():
            if key=='avatar_ref' and value is None:continue
            if not isinstance(value,str) or not 1<=len(value)<=300:raise ValueError('invalid_record_attribution')
        if not re.fullmatch(r'reading:[0-9a-f]{32}',a['reading_edition']):raise ValueError('invalid_reading_edition')
    raw=canonical(packet)
    if len(raw.encode())>2_000_000:raise ValueError('batch_too_large')
    return raw,hashlib.sha256(raw.encode()).hexdigest()


def sql_literal(value):
    return "'"+value.replace("'","''")+"'"


def execute(sql):
    if settings.POSTGRES_HOST not in ('127.0.0.1','localhost','::1'):raise ValueError('postgres_must_be_loopback')
    proc=subprocess.run([str(settings.POSTGRES_PSQL),'-X','-h',settings.POSTGRES_HOST,'-d',settings.POSTGRES_DB,
        '-v','ON_ERROR_STOP=1','-q','-A','-t','-f','-'],input=sql,text=True,capture_output=True,timeout=30,check=False)
    if proc.returncode:raise RuntimeError('ledger_owner_transaction_failed')
    lines=[line for line in proc.stdout.splitlines() if line.startswith('{')]
    if len(lines)!=1:raise RuntimeError('missing_owner_receipt')
    return json.loads(lines[0])


def ingest(packet,apply=False):
    raw,sha=validate(packet)
    if not apply:return {'ok':True,'mode':'dry_run','origin':ORIGIN,'sequence':packet['sequence'],'sha256':sha,'records':len(packet['records']),'durable':False}
    schema=(Path(__file__).resolve().parents[1]/'schema'/'turn_ledger.sql').read_text()
    return execute("BEGIN; SET LOCAL statement_timeout='10s'; SET LOCAL lock_timeout='5s';\n"+schema+
        '\nSELECT hapa_append_turn_ledger_batch('+sql_literal(raw)+'::jsonb,'+sql_literal(sha)+')::text; COMMIT;')


def search(query='',limit=20):
    if not isinstance(query,str) or len(query)>1000 or not 1<=limit<=100:raise ValueError('invalid_search')
    return execute("SET statement_timeout='10s'; SELECT jsonb_build_object('ok',true,'backend','postgres','items',COALESCE(jsonb_agg(r),'[]'::jsonb))::text FROM (SELECT reference,record,receipt_id FROM hapa_turn_ledger_records WHERE "+
        ("to_tsvector('simple',(record->>'name')||' '||(record->>'summary')) @@ plainto_tsquery('simple',"+sql_literal(query)+')' if query.strip() else 'true')+
        ' ORDER BY reference LIMIT '+str(limit)+') r;')


def verify(packet):
    _,sha=validate(packet)
    replay=ingest(packet,apply=True)
    refs=','.join(sql_literal(r['reference']) for r in packet['records'])
    stored=execute("SET statement_timeout='10s'; SELECT jsonb_build_object('items',COALESCE(jsonb_agg(record ORDER BY reference),'[]'::jsonb))::text FROM hapa_turn_ledger_records WHERE reference IN ("+refs+');')
    exact=sorted(stored['items'],key=lambda r:r['reference'])==sorted(packet['records'],key=lambda r:r['reference'])
    if not exact or replay['outcome']!='idempotent_duplicate' or replay['sha256']!=sha:raise RuntimeError('owner_replay_or_readback_failed')
    return {'ok':True,'exact_records':len(stored['items']),'duplicate_replay':True,'receipt_id':replay['receipt_id'],'sha256':sha,'backend':'postgres'}


def main():
    parser=argparse.ArgumentParser(description=__doc__);sub=parser.add_subparsers(dest='command',required=True)
    put=sub.add_parser('ingest');put.add_argument('--input',type=Path,required=True);put.add_argument('--apply',action='store_true');put.add_argument('--receipt-output',type=Path)
    get=sub.add_parser('search');get.add_argument('query',nargs='?',default='');get.add_argument('--limit',type=int,default=20)
    check=sub.add_parser('verify');check.add_argument('--input',type=Path,required=True)
    args=parser.parse_args()
    try:
        if args.command in ('ingest','verify'):
            if args.input.is_symlink() or args.input.stat().st_mode&0o077 or args.input.stat().st_size>2_000_000:raise ValueError('private_bounded_input_required')
            packet=json.loads(args.input.read_text())
            result=verify(packet) if args.command=='verify' else ingest(packet,apply=args.apply)
            if args.command=='ingest' and args.receipt_output:
                if not args.apply:raise ValueError('receipt_requires_apply')
                if args.receipt_output.exists():
                    if args.receipt_output.is_symlink() or args.receipt_output.stat().st_mode&0o077:raise ValueError('private_receipt_required')
                    old=json.loads(args.receipt_output.read_text())
                    if old.get('receipt_id')!=result['receipt_id'] or old.get('sha256')!=result['sha256']:raise ValueError('receipt_file_conflict')
                else:
                    with os.fdopen(os.open(args.receipt_output,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600),'w') as f:
                        f.write(canonical(result));f.flush();os.fsync(f.fileno())
        else:result=search(args.query,args.limit)
        print(canonical(result))
    except (ValueError,RuntimeError,OSError,subprocess.TimeoutExpired) as exc:
        print(canonical({'ok':False,'error':str(exc) if isinstance(exc,(ValueError,RuntimeError)) else type(exc).__name__,'durable':False}));raise SystemExit(1)


if __name__=='__main__':main()
