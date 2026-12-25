"""Rebuildable private search/hot projections of acknowledged ledger records.

One bounded psql child or socket request at a time; fixed loopback destinations.
No raw-source reads, shell, background children, or automatic retries.
"""
import argparse
import fcntl
import hashlib
import json
import os
import re
import socket
import time
from urllib.request import Request,build_opener,ProxyHandler,HTTPRedirectHandler
from urllib.error import HTTPError
from .turn_ledger_bridge import execute,sql_literal,canonical
from . import settings

INDEX='hapa_turn_ledger_v1'
SCHEMA='hapa.turn-ledger.projection.v1'


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs):raise ValueError('projection_redirect_rejected')


def http(method,path,value=None,ndjson=False):
    body=value.encode() if ndjson else canonical(value).encode() if value is not None else None
    req=Request('http://127.0.0.1:9200'+path,data=body,method=method,headers={'Content-Type':'application/x-ndjson' if ndjson else 'application/json'})
    with build_opener(ProxyHandler({}),NoRedirect()).open(req,timeout=10) as response:
        raw=response.read(10_000_001)
    if len(raw)>10_000_000:raise ValueError('projection_response_too_large')
    return json.loads(raw)


def ensure_index():
    try:
        mapping=http('GET','/'+INDEX+'/_mapping')
        if mapping.get(INDEX,{}).get('mappings',{}).get('_meta',{}).get('schema')!=SCHEMA:raise ValueError('projection_index_contract_conflict')
    except HTTPError as exc:
        if exc.code!=404:raise
        http('PUT','/'+INDEX,{'mappings':{'_meta':{'schema':SCHEMA},'dynamic':'strict','properties':{
            'reference':{'type':'keyword'},'kind':{'type':'keyword'},'name':{'type':'text'},'summary':{'type':'text'},
            'receipt_id':{'type':'keyword'},'record_sha256':{'type':'keyword'},'record':{'type':'object','enabled':False}}}})


def command(parts):
    parts=[str(x).encode() for x in parts]
    return ('*'+str(len(parts))+'\r\n').encode()+b''.join(('$'+str(len(p))+'\r\n').encode()+p+b'\r\n' for p in parts)


def response(stream,depth=0):
    if depth>2:raise ValueError('invalid_redis_response')
    line=stream.readline(1024)
    if not line.endswith(b'\r\n'):raise ValueError('invalid_redis_response')
    prefix=line[:1];value=line[1:-2]
    if prefix==b'+':return value.decode()
    if prefix==b'-':raise ValueError('redis_projection_rejected')
    if prefix==b'$':
        size=int(value)
        if size==-1:return None
        if not 0<=size<=2_000_000:raise ValueError('invalid_redis_size')
        data=stream.read(size+2)
        if len(data)!=size+2 or data[-2:]!=b'\r\n':raise ValueError('incomplete_redis_response')
        return data[:-2].decode()
    if prefix==b'*':
        count=int(value)
        if not 0<=count<=100:raise ValueError('invalid_redis_count')
        return [response(stream,depth+1) for _ in range(count)]
    raise ValueError('invalid_redis_response')


def documents(rows):
    return [{'reference':r['reference'],'kind':r['record']['kind'],'name':r['record']['name'],'summary':r['record']['summary'],
             'record':r['record'],'receipt_id':r['receipt_id'],'record_sha256':hashlib.sha256(canonical(r['record']).encode()).hexdigest()} for r in rows]


def key(ref):return hashlib.sha256(ref.encode()).hexdigest()


def project_batch(docs):
    if not 1<=len(docs)<=100:raise ValueError('invalid_projection_batch')
    ids=[key(d['reference']) for d in docs]
    found=http('POST','/'+INDEX+'/_mget',{'ids':ids})
    observed=[x.get('_source') if x.get('found') else None for x in found.get('docs',[])]
    if observed!=docs:
        lines=[]
        for identity,doc in zip(ids,docs):lines.extend([canonical({'index':{'_index':INDEX,'_id':identity}}),canonical(doc)])
        bulk=http('POST','/_bulk','\n'.join(lines)+'\n',True)
        if bulk.get('errors') or len(bulk.get('items',[]))!=len(docs):
            codes=sorted({item.get('index',{}).get('error',{}).get('type','unknown') for item in bulk.get('items',[]) if item.get('index',{}).get('error')})
            raise ValueError('elasticsearch_projection_rejected:'+','.join(codes or ['incomplete']))
        found=http('POST','/'+INDEX+'/_mget',{'ids':ids})
    if [x.get('_source') if x.get('found') else None for x in found.get('docs',[])]!=docs:raise ValueError('elasticsearch_readback_mismatch')
    keys=['overwind:turn-ledger:'+i for i in ids];values=[canonical(d) for d in docs]
    with socket.create_connection(('127.0.0.1',6379),timeout=10) as sock:
        with sock.makefile('rb') as stream:
            # Immutable reference keys; one-day hot lifetime, explicitly refreshable.
            sock.sendall(b''.join(command(['SETEX',k,'86400',v]) for k,v in zip(keys,values)))
            if any(response(stream)!='OK' for _ in docs):raise ValueError('redis_set_incomplete')
            sock.sendall(command(['MGET',*keys]))
            if response(stream)!=values:raise ValueError('redis_readback_mismatch')
    return {'elasticsearch_verified':len(docs),'redis_verified':len(docs)}


def event(edition,cursor,kind,count=0):
    return execute("SET statement_timeout='10s'; INSERT INTO hapa_turn_ledger_projection_events(edition,cursor,kind,record_count) VALUES("+
        ','.join([sql_literal(edition),sql_literal(cursor),sql_literal(kind),str(count)])+
        ") RETURNING jsonb_build_object('ok',true,'event_id',id)::text;")


def _project(edition,*,max_seconds=180,apply=False,rebuild=False):
    if not re.fullmatch(r'semantic:[0-9a-f]{32}',edition) or not 1<=max_seconds<=900:raise ValueError('invalid_projection_scope')
    prefix='HTLS1/'+edition+'/'
    report={'ok':True,'edition':edition,'mode':'dry_run','verified_records_this_run':0,'redis_ttl_seconds':86400}
    if not apply:return report
    execute("""SET statement_timeout='10s'; CREATE TABLE IF NOT EXISTS hapa_turn_ledger_projection_events(
      id BIGSERIAL PRIMARY KEY, edition TEXT NOT NULL, cursor TEXT NOT NULL, kind TEXT NOT NULL,
      record_count INTEGER NOT NULL, recorded_at TIMESTAMPTZ NOT NULL DEFAULT now());
      DO $$ BEGIN IF NOT EXISTS(SELECT 1 FROM pg_trigger WHERE tgname='hapa_turn_ledger_projection_immutable') THEN
        CREATE TRIGGER hapa_turn_ledger_projection_immutable BEFORE UPDATE OR DELETE ON hapa_turn_ledger_projection_events FOR EACH ROW EXECUTE FUNCTION hapa_turn_ledger_immutable();
      END IF; END $$; SELECT jsonb_build_object('ok',true)::text;""")
    checkpoint=execute("SELECT jsonb_build_object('cursor',COALESCE((SELECT cursor FROM hapa_turn_ledger_projection_events WHERE edition="+sql_literal(edition)+" AND kind='batch_verified' ORDER BY id DESC LIMIT 1),''))::text;")
    cursor='' if rebuild else checkpoint['cursor'];deadline=time.monotonic()+max_seconds
    ensure_index();event(edition,cursor,'started')
    try:
        while time.monotonic()<deadline:
            rows=execute("SET statement_timeout='10s'; SELECT jsonb_build_object('items',COALESCE(jsonb_agg(r ORDER BY reference),'[]'::jsonb))::text FROM (SELECT reference,record,receipt_id FROM hapa_turn_ledger_records WHERE reference LIKE "+sql_literal(prefix+'%')+' AND reference>'+sql_literal(cursor)+' ORDER BY reference LIMIT 100) r;')['items']
            if not rows:
                http('POST','/'+INDEX+'/_refresh');event(edition,cursor,'completed')
                return {**report,'mode':'checkpoint_complete','last_reference':cursor,'scope':'verified projection checkpoints; prior batches may be from an earlier run; caches expire or can be evicted; use --rebuild to refresh all'}
            project_batch(documents(rows));cursor=rows[-1]['reference'];event(edition,cursor,'batch_verified',len(rows))
            report['verified_records_this_run']+=len(rows)
        event(edition,cursor,'budget_yield');return {**report,'mode':'budget_yield','last_reference':cursor}
    except Exception:
        event(edition,cursor,'failed');raise


def project(edition,*,max_seconds=180,apply=False,rebuild=False):
    if not apply:return _project(edition,max_seconds=max_seconds,apply=False,rebuild=rebuild)
    settings.DATA_DIR.mkdir(mode=0o700,parents=True,exist_ok=True)
    lock=os.open(settings.DATA_DIR/'turn-ledger-projection.lock',os.O_RDWR|os.O_CREAT|os.O_NOFOLLOW,0o600)
    try:
        try:fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError:raise ValueError('projection_already_running')
        return _project(edition,max_seconds=max_seconds,apply=True,rebuild=rebuild)
    finally:os.close(lock)


def hot(reference):
    with socket.create_connection(('127.0.0.1',6379),timeout=10) as sock:
        with sock.makefile('rb') as stream:
            sock.sendall(command(['GET','overwind:turn-ledger:'+key(reference)]));value=response(stream)
    return {'ok':True,'cache':'hit' if value else 'miss','authoritative_backend':'postgres','item':json.loads(value) if value else None}


def search(query,limit=20):
    if not isinstance(query,str) or len(query)>1000 or not 1<=limit<=100:raise ValueError('invalid_search')
    result=http('POST','/'+INDEX+'/_search',{'size':limit,'query':{'multi_match':{'query':query,'fields':['name^2','summary']}}})
    return {'ok':True,'backend':'elasticsearch','authoritative_backend':'postgres','items':[h['_source'] for h in result['hits']['hits']]}


def main():
    p=argparse.ArgumentParser(description=__doc__);s=p.add_subparsers(dest='command',required=True)
    run=s.add_parser('project');run.add_argument('--edition',required=True);run.add_argument('--max-seconds',type=int,default=180);run.add_argument('--apply',action='store_true');run.add_argument('--rebuild',action='store_true')
    get=s.add_parser('hot');get.add_argument('reference')
    find=s.add_parser('search');find.add_argument('query');find.add_argument('--limit',type=int,default=20)
    a=p.parse_args()
    if a.command=='project':result=project(a.edition,max_seconds=a.max_seconds,apply=a.apply,rebuild=a.rebuild)
    elif a.command=='hot':result=hot(a.reference)
    else:result=search(a.query,a.limit)
    print(canonical(result))


if __name__=='__main__':main()
