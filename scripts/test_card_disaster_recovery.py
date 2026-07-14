#!/usr/bin/env python3
"""Empty-service Card backup/restore/replay disaster-recovery acceptance drill."""
from __future__ import annotations
import hashlib,json,os,stat,subprocess,sys,time
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import quote
from urllib.request import Request,urlopen
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from backup_card_ledger import create_backup,verify  # noqa:E402
from hapa_overwind import settings  # noqa:E402
from hapa_overwind.card_admin import sync_status  # noqa:E402
from hapa_overwind.card_ingress import record_card_conflict  # noqa:E402
from hapa_overwind.card_ledger import psql  # noqa:E402
from hapa_overwind.card_redis import redis_card_plane_status,replay_card_hot_plane  # noqa:E402
from hapa_overwind.card_search import card_index_digest,rebuild_card_index  # noqa:E402
from hapa_overwind.card_subscriptions import acknowledge,deltas,register_subscriber,subscription_status  # noqa:E402
PG=settings.POSTGRES_PSQL.parent;REDIS='/opt/homebrew/bin/redis-cli'
def dbcmd(n,d):return subprocess.run([str(PG/n),'-h',settings.POSTGRES_HOST,d],text=True,capture_output=True,check=False)
def rows(sql,db):
 p=psql(sql,database=db)
 if p.returncode:raise AssertionError(p.stderr)
 return [x.strip() for x in p.stdout.splitlines() if x.strip()]
def digest(lines):return 'sha256:'+hashlib.sha256('\n'.join(lines).encode()).hexdigest()
def heads_digest(db):return digest(sorted(rows("SELECT card_id||'|'||revision||'|'||head_event_digest FROM hapa_card_heads;",db),key=lambda value:value.split('|',1)[0]))
def event_digest(db):return digest(rows('SELECT event_digest FROM hapa_card_events ORDER BY ledger_position;',db))
def subscriber_digest(items):
 heads={}
 for item in items:
  e=item['event'];heads[e['card_id']]=(int(e['revision']['resulting']),e['digests']['event'])
 return digest([f'{k}|{v[0]}|{v[1]}' for k,v in sorted(heads.items())])
def cleanup_redis(prefix):
 keys=subprocess.run([REDIS,'--scan','--pattern',f'{prefix}:*'],text=True,capture_output=True).stdout.splitlines()
 for i in range(0,len(keys),1000):subprocess.run([REDIS,'UNLINK',*keys[i:i+1000]],capture_output=True)
def cleanup_index(index):
 try:urlopen(Request(f'http://127.0.0.1:9200/{quote(index,safe="")}',method='DELETE'),timeout=20).read()
 except HTTPError as e:
  if e.code!=404:raise
def main():
 pid=os.getpid();replacement=f'hapa_overwind_dr_restore_{pid}';prefix=f'hapa:card:dr:{pid}';index=f'hapa_cards_test_dr_{pid}';alias=f'hapa_cards_dr_alias_{pid}';backup=create_backup();manifest=Path(backup['manifest_path']);verified=verify(manifest);assert verified['ok'];directory=manifest.parent;assert dbcmd('createdb',replacement).returncode==0;started=time.perf_counter()
 try:
  for archive in ['postgres-schema.dump','card-data.dump']:
   extra=['--disable-triggers'] if archive=='card-data.dump' else []
   p=subprocess.run([str(PG/'pg_restore'),'-h',settings.POSTGRES_HOST,'-p',str(settings.POSTGRES_PORT),'-U',settings.POSTGRES_USER,'-d',replacement,*extra,str(directory/archive)],text=True,capture_output=True)
   if p.returncode:raise AssertionError(f'{archive}: {p.stderr}')
  restored_counts={'events':int(rows('select count(*) from hapa_card_events;',replacement)[-1]),'aliases':int(rows('select count(*) from hapa_card_aliases;',replacement)[-1]),'receipts':int(rows('select count(*) from hapa_card_receipts;',replacement)[-1]),'producer_checkpoints':int(rows('select count(*) from hapa_card_producer_watermarks;',replacement)[-1]),'subscriber_checkpoints':int(rows('select count(*) from hapa_card_subscriber_checkpoints;',replacement)[-1])};pre_head=heads_digest(replacement);pre_event=event_digest(replacement)
  rebuilt=json.loads(rows('SELECT hapa_rebuild_card_projections()::text;',replacement)[-1]);post_head=heads_digest(replacement);post_event=event_digest(replacement)
  es=rebuild_card_index(database=replacement,alias=alias,index=index);es_rows=card_index_digest(alias);es_digest=digest([f"{x['card_id']}|{x['revision']}|{x['event_digest']}" for x in es_rows['rows']])
  replay=replay_card_hot_plane(prefix,database=replacement,reset=True);redis=redis_card_plane_status(prefix,database=replacement)
  sid='dr-zero-state';register_subscriber(sid,500,5000,{'freshness_slo_seconds':60},database=replacement);items=[];after=0
  while True:
   page=deltas(sid,after,500,database=replacement);items+=page['items']
   if page['items']:after=page['next_cursor']
   if not page['has_more']:break
  acknowledge(sid,after,items[-1]['event_id'],database=replacement);sub=subscription_status(sid,database=replacement);sub_digest=subscriber_digest(items)
  conflict_id=record_card_conflict({'event_id':'dr-gap-fixture','card_id':items[0]['card_id'],'origin':{'node':'dr-gap-origin','sequence':3}},reason_code='origin_sequence_gap',diagnostics={'error':'origin sequence gap or reorder: expected 1, received 3'},database=replacement);degraded=sync_status(database=replacement);rto=time.perf_counter()-started
  checks={'backup_checksums':verified['ok'],'private_permissions':stat.S_IMODE(directory.stat().st_mode)==0o700 and all(stat.S_IMODE((directory/x).stat().st_mode)==0o600 for x in ['manifest.json','postgres-schema.dump','card-data.dump']),'immutable_event_digest':pre_event==post_event==backup['ledger']['event_digest'],'postgres_projection_rebuild':pre_head==post_head==backup['ledger']['head_digest'] and rebuilt['events_replayed']==backup['ledger']['event_count'],'required_state_restored':restored_counts['events']==backup['tables']['hapa_card_events'] and restored_counts['aliases']==backup['tables']['hapa_card_aliases'] and restored_counts['receipts']==backup['tables']['hapa_card_receipts'] and restored_counts['producer_checkpoints']==backup['tables']['hapa_card_producer_watermarks'] and restored_counts['subscriber_checkpoints']==backup['tables']['hapa_card_subscriber_checkpoints'],'elasticsearch_empty_rebuild':es_rows['count']==backup['ledger']['event_count'] and es_digest==backup['ledger']['head_digest'],'redis_empty_replay':replay['events_replayed']==backup['ledger']['event_count'] and redis['expected_heads']==redis['actual_heads']==backup['ledger']['event_count'] and redis['stale_key_count']==0 and not redis['ahead_heads'],'zero_state_subscriber':len(items)==backup['ledger']['event_count'] and sub['lag']==0 and sub_digest==backup['ledger']['head_digest'],'gap_quarantine_surfaced':bool(conflict_id and not degraded['ok'] and degraded['missing_ranges'] and degraded['conflicts']),'rpo_met':backup['rpo']['event_loss']==0 and backup['rpo']['target_max_seconds']<=900,'rto_met':rto<1800}
  report={'ok':all(checks.values()),'schema':'hapa.card.disaster-recovery-drill.v1','checks':checks,'backup':{'backup_id':backup['backup_id'],'manifest_path':str(manifest),'head':backup['ledger']['head'],'event_count':backup['ledger']['event_count'],'event_digest':backup['ledger']['event_digest'],'head_digest':backup['ledger']['head_digest'],'bytes':sum(x['bytes'] for x in backup['files'].values()),'rpo_event_loss':0,'rpo_target_seconds':900},'restore':{'replacement_database':replacement,'table_counts':restored_counts,'events_replayed':rebuilt['events_replayed'],'postgres_head_digest':post_head,'elasticsearch_documents':es_rows['count'],'elasticsearch_head_digest':es_digest,'redis_heads':redis['actual_heads'],'redis_stale_keys':redis['stale_key_count'],'subscriber_events':len(items),'subscriber_digest':sub_digest,'subscriber_lag':sub['lag'],'rto_seconds':round(rto,3),'rto_target_seconds':1800},'degraded_detection':{'conflict_id':conflict_id,'missing_ranges':degraded['missing_ranges'],'quarantined_conflicts':len(degraded['conflicts'])},'truth_authority':'restored Postgres ledger/outbox; Redis, Elasticsearch, and subscriber are rebuilt empty projections','replacement_services_disposition':'deleted after proof','backup_disposition':'retained under private backup root'}
  print(json.dumps(report,indent=2));return 0 if report['ok'] else 1
 finally:
  cleanup_redis(prefix);cleanup_index(index);dbcmd('dropdb',replacement)
if __name__=='__main__':raise SystemExit(main())
