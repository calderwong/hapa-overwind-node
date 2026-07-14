"""Collision-aware genesis backfill and fleet reconciliation inputs."""
from __future__ import annotations
import json, os, shutil, sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict

from . import settings
from .fleet_origins import SourceCard, _timestamp, reconcile_origin
from .origin_sdk import OriginCardAdapter
from .card_contract import content_digest
from .card_ledger import CardLedgerError, psql

CATALOG_ROOT=Path(os.environ.get('HAPA_CARD_CATALOG_GENERATED','/Users/calderwong/Desktop/hapa-catalog-node/data/generated/hapa-card-catalog'))
AVATAR_STORE=Path(os.environ.get('HAPA_AVATAR_STORE','/Users/calderwong/Desktop/hapa-avatar-builder/data/avatar-store.json'))
ITEM_STORE=Path(os.environ.get('HAPA_ITEM_CARD_STORE','/Users/calderwong/Desktop/hapa-avatar-builder/data/item-manager-store.json'))

def _load(path:Path)->Any:
    return json.loads(path.read_text(encoding='utf-8'))

def _compact(value:Any)->Any:
    """Keep native structure while replacing transport-hostile inline blobs with owned digests."""
    if isinstance(value,str) and len(value.encode('utf-8'))>4096:
      return {'source_owned_inline_blob':True,'bytes':len(value.encode('utf-8')),'digest':content_digest({'value':value})}
    if isinstance(value,(list,dict)):
      encoded=json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(',',':')).encode('utf-8')
      if len(encoded)>65536:
        return {'source_owned_nested_payload':True,'kind':type(value).__name__,'count':len(value),'bytes':len(encoded),
          'digest':content_digest(value),'keys':sorted(value) if isinstance(value,dict) else None}
    if isinstance(value,list): return [_compact(item) for item in value]
    if isinstance(value,dict): return {key:_compact(item) for key,item in value.items()}
    return value

def _portable_authoritative(row:Dict[str,Any])->Dict[str,Any]:
    return {'source_record_digest':content_digest(row),'source_record':{key:_compact(value) for key,value in row.items()}}

def load_dev_proto_cards()->list[SourceCard]:
    rows=_load(CATALOG_ROOT/'products.json')['products']; result=[]
    for row in rows:
        product=row['product']
        if product.get('source_family')!='hapa_dev_proto': continue
        local=str(product['source_card_id'])
        result.append(SourceCard(local,str(product.get('product_class') or 'dev_proto_card'),str(product.get('name') or local),
          str(product.get('description') or ''),'hapa-dev-proto','hapa-dev-proto',row,
          _timestamp(product.get('created_at') or row.get('provenance',{}).get('source_created_at')),
          _timestamp(product.get('updated_at') or row.get('provenance',{}).get('source_updated_at')),
          str(row.get('schema_version') or 'hapa.card-catalog-product.v1'),
          f"wiki-card://hapa-dev-proto/{local}",'node'))
    return result

def load_avatar_builder_cards()->list[SourceCard]:
    result=[]
    store=_load(AVATAR_STORE)
    for row in store.get('avatars',[]):
        local=str(row.get('id') or row.get('avatarId') or '')
        if not local: continue
        result.append(SourceCard(f'avatar/{local}',str(row.get('schemaVersion') or 'avatar_card'),str(row.get('primaryName') or row.get('name') or local),
          str(row.get('summary') or row.get('description') or ''),'hapa-avatar-builder',str(row.get('updatedBy') or 'hapa-avatar-builder'),_portable_authoritative(row),
          _timestamp(row.get('createdAt')), _timestamp(row.get('updatedAt') or store.get('updatedAt')),
          str(row.get('schemaVersion') or 'hapa.avatar-card.v1'),f'avatar-builder://avatars/{local}','node'))
    items=_load(ITEM_STORE)
    for row in items.get('cards',[]):
        local=str(row.get('id') or row.get('cardId') or '')
        if not local: continue
        creator=row.get('creatorProfile') if isinstance(row.get('creatorProfile'),dict) else {}
        result.append(SourceCard(f'item/{local}',str(row.get('cardType') or row.get('kind') or 'item_card'),str(row.get('title') or row.get('name') or local),
          str(row.get('summary') or row.get('description') or ''),str(creator.get('name') or 'hapa-avatar-builder'),
          str(creator.get('name') or 'hapa-avatar-builder'),_portable_authoritative(row),_timestamp(items.get('createdAt')),_timestamp(items.get('updatedAt')),
          str(row.get('schemaVersion') or 'hapa.item-card.v1'),f'avatar-builder://item-cards/{local}','node'))
    return result

def reconcile_backfill(root:Path|None=None)->Dict[str,Any]:
    output=root or settings.DATA_DIR/'backfill-origins'; output.mkdir(parents=True,exist_ok=True)
    dev=load_dev_proto_cards(); avatar=load_avatar_builder_cards()
    runs=[reconcile_origin('hapa-dev-proto',dev,output/'hapa-dev-proto.sqlite3'),
          reconcile_origin('hapa-avatar-builder',avatar,output/'hapa-avatar-builder-v3.sqlite3')]
    populations={
      'dev_proto_wiki_catalog':{'observed':1947,'active_source':len(dev),'result':'backfilled','origin':'hapa-dev-proto'},
      'dev_proto_hell_week_stale_projection':{'observed':1909,'active_source':0,'result':'retired_rebuildable_projection','duplicate_backfill':False,'reason':'stale Avatar shell projection; source Cards are covered by the 1,947 Dev Proto origin records'},
      'avatar_builder_canonical_avatars':{'observed':74,'active_source':sum(c.local_id.startswith('avatar/') for c in avatar),'result':'backfilled','origin':'hapa-avatar-builder'},
      'avatar_builder_item_cards':{'observed':1438,'active_source':sum(c.local_id.startswith('item/') for c in avatar),'result':'backfilled','origin':'hapa-avatar-builder'},
    }
    return {'ok':all(r['ok'] for r in runs) and populations['avatar_builder_canonical_avatars']['active_source']==74 and populations['avatar_builder_item_cards']['active_source']==1438 and len(dev)==1947,
      'schema':'hapa.card.fleet-backfill.v1','root':str(output),'runs':runs,'populations':populations}

def rebase_origin_adapter_from_ledger(origin_node:str,path:Path)->Dict[str,Any]:
    """Recreate an origin spool from acknowledged immutable ledger history.

    This is used when a disposable/backfill spool was regenerated after its
    events had already been acknowledged. The prior DB is retained as a backup;
    ledger events remain untouched and future reconciliation appends after the
    authoritative producer watermark.
    """
    literal="'"+origin_node.replace("'","''")+"'"
    events_proc=psql(f"SELECT event_json::text FROM hapa_card_events WHERE origin_node={literal} ORDER BY origin_sequence;")
    heads_proc=psql(f"SELECT jsonb_build_object('card_id',card_id,'revision',revision,'last_event_id',head_event_id,'state',state,'card',card_json)::text FROM hapa_card_heads WHERE origin_node={literal} ORDER BY card_id;")
    if events_proc.returncode or heads_proc.returncode:raise CardLedgerError(events_proc.stderr or heads_proc.stderr)
    events=[json.loads(line) for line in events_proc.stdout.splitlines() if line.strip()]
    heads=[json.loads(line) for line in heads_proc.stdout.splitlines() if line.strip()]
    stamp=datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ');backup=None
    if path.exists():
      backup=path.with_name(f'{path.name}.pre-ledger-rebase-{stamp}.bak');shutil.copy2(path,backup)
    temp=path.with_name(f'.{path.name}.ledger-rebase-{os.getpid()}.tmp')
    for candidate in (temp,Path(str(temp)+'-wal'),Path(str(temp)+'-shm')):
      try:candidate.unlink()
      except FileNotFoundError:pass
    adapter=OriginCardAdapter(temp,origin_node)
    try:
      with adapter.db:
        for event in events:
          adapter.db.execute("INSERT INTO card_outbox(event_id,origin_sequence,card_id,event_type,event_digest,event_json,state,created_at,acknowledged_at,receipt_json) VALUES(?,?,?,?,?,?,'acknowledged',?,?,?)",
            (event['event_id'],event['origin']['sequence'],event['card_id'],event['event_type'],event['digests']['event'],json.dumps(event,sort_keys=True,separators=(',',':')),event['received_at'],event['received_at'],json.dumps({'outcome':'accepted','durable':True,'rebased_from_ledger':True})))
        by_event={event['event_id']:event for event in events}
        for head in heads:
          event=by_event[head['last_event_id']];authoritative=head['card'].get('content',{}).get('authoritative',{})
          source={'present':head['state']!='tombstoned','source_digest':content_digest(authoritative),'source':authoritative}
          adapter.db.execute("INSERT INTO source_cards(card_id,revision,source_payload,last_event_id,updated_at,repair_state) VALUES(?,?,?,?,?,NULL)",
            (head['card_id'],head['revision'],json.dumps(source,sort_keys=True,separators=(',',':')),head['last_event_id'],event['received_at']))
    finally:adapter.close()
    for suffix in ('-wal','-shm'):
      try:Path(str(path)+suffix).unlink()
      except FileNotFoundError:pass
    os.replace(temp,path)
    return {'ok':True,'origin_node':origin_node,'events':len(events),'heads':len(heads),'producer_sequence':max((e['origin']['sequence'] for e in events),default=0),'path':str(path),'backup':str(backup) if backup else None}

def upload_backfill(base_url:str,token:str,root:Path|None=None,batch_size:int=100)->Dict[str,Any]:
    output=root or settings.DATA_DIR/'backfill-origins'; reports=[]
    for origin,filename in (('hapa-dev-proto','hapa-dev-proto.sqlite3'),('hapa-avatar-builder','hapa-avatar-builder-v3.sqlite3')):
      adapter=OriginCardAdapter(output/filename,origin); batches=ack=0
      try:
        while adapter.health()['pending_count']:
          result=adapter.upload_http(base_url,token,limit=batch_size,timeout=120); batches+=1; ack+=result['acknowledged']
          if not result['ok']: break
        health=adapter.health(); reports.append({'origin_node':origin,'ok':health['pending_count']==0,'batches':batches,'acknowledged':ack,'health':health})
      finally: adapter.close()
    return {'ok':all(r['ok'] for r in reports),'reports':reports}
