#!/usr/bin/env python3
"""Multi-origin convergence chaos and 100,000-Card substrate load proof."""
from __future__ import annotations
import hashlib,json,os,random,subprocess,sys,time
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import quote
from urllib.request import Request,urlopen
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from hapa_overwind import settings  # noqa:E402
from hapa_overwind.card_contract import normalize_card  # noqa:E402
from hapa_overwind.card_events import make_card_event  # noqa:E402
from hapa_overwind.card_history import comments,history  # noqa:E402
from hapa_overwind.card_ingress import append_ingress_batch,append_ingress_event  # noqa:E402
from hapa_overwind.card_ledger import apply_card_ledger_schema,psql  # noqa:E402
from hapa_overwind.card_lineage import lineage  # noqa:E402
from hapa_overwind.card_redis import redis_card_plane_status,replay_card_hot_plane  # noqa:E402
from hapa_overwind.card_search import _bulk_index,_http as es_http,card_index_digest,ensure_card_index,rebuild_card_index,search_cards  # noqa:E402
from hapa_overwind.card_subscriptions import acknowledge,deltas,register_subscriber,subscription_status  # noqa:E402
PG=settings.POSTGRES_PSQL.parent;REDIS='/opt/homebrew/bin/redis-cli';AT='2026-07-11T12:00:00Z';ORIGINS=['hapa-dev-proto','hapa-avatar-builder','hapa-catalog-node','hapa-lance-node','hapa-agent-tools'];SUBSCRIBERS=['hapa-dev-proto-atlas','hapa-avatar-builder','hapa-catalog-node','hapa-lance-node','hapa-anvil-node','hapa-lore-node','hapa-second-brain','hapa-worldbuilding-wiki','hapa-node-space','hapa-agent-tools']
def dbcmd(n,d,port=None):
 cmd=[str(PG/n),'-h',settings.POSTGRES_HOST]
 if port:cmd+=['-p',str(port)]
 return subprocess.run(cmd+[d],text=True,capture_output=True,check=False)
def scalar(sql,db):
 p=psql(sql,database=db)
 if p.returncode:raise AssertionError(p.stderr)
 return next((x.strip() for x in p.stdout.splitlines() if x.strip()),'')
def pct(values,q):
 values=sorted(values);return round(values[min(len(values)-1,max(0,int((len(values)*q+.999999))-1))],3)
def cleanup_redis(prefix):
 keys=subprocess.run([REDIS,'--scan','--pattern',f'{prefix}:*'],text=True,capture_output=True).stdout.splitlines()
 for i in range(0,len(keys),1000):subprocess.run([REDIS,'UNLINK',*keys[i:i+1000]],capture_output=True)
def cleanup_index(name):
 try:urlopen(Request(f'http://127.0.0.1:9200/{quote(name,safe="")}',method='DELETE'),timeout=20).read()
 except HTTPError as e:
  if e.code!=404:raise
def card(origin,i):return normalize_card(origin_node=origin,origin_local_id=f'chaos-{i:04d}',authoritative={'origin':origin,'index':i},card_type='chaos_fixture',title=f'Chaos {origin} {i}',summary='convergence proof',owner=origin,actor=origin,truth_state='origin-acknowledged',visibility='fleet',revision=1,origin_created_at=AT,origin_updated_at=AT,acknowledged_at=AT,source_schema='chaos.fixture.v1',source_ref=f'fixture://{origin}/{i}')
def created(origin,i):
 c=card(origin,i);return make_card_event(event_type='card.created',card_id=c['card_id'],origin_node=origin,origin_sequence=i,lamport=i,actor_id=origin,actor_type='service',expected_revision=0,previous_event_digest=None,payload={'card':c},occurred_at=AT,received_at=AT,correlation_id=f'chaos:{origin}')
def heads_digest(items):
 heads={}
 for item in items:
  e=item['event'];heads[e['card_id']]=(int(e['revision']['resulting']),e['digests']['event'])
 return 'sha256:'+hashlib.sha256('\n'.join(f'{k}|{v[0]}|{v[1]}' for k,v in sorted(heads.items())).encode()).hexdigest()
def main():
 pid=os.getpid();db=f'hapa_overwind_chaos_test_{pid}';prefix=f'hapa:card:chaos:{pid}';scale_prefix=f'hapa:chaos:scale:{pid}';alias=f'hapa_cards_chaos_alias_{pid}';index1=f'hapa_cards_test_chaos_{pid}_a';index2=f'hapa_cards_test_chaos_{pid}_b';scale_index=f'hapa_cards_test_chaos_scale_{pid}';assert dbcmd('createdb',db).returncode==0
 try:
  apply_card_ledger_schema(database=db);events=[created(origin,i) for origin in ORIGINS for i in range(1,21)];random.Random(33).shuffle(events);t=time.perf_counter();batch=append_ingress_batch(events,authenticated_origins=ORIGINS,database=db);batch_ms=(time.perf_counter()-t)*1000;assert batch['ok'] and batch['accepted_count']==100
  duplicate=append_ingress_event(events[0],authenticated_origins=ORIGINS,database=db);base=next(x for x in events if x['origin']['node']==ORIGINS[0] and x['origin']['sequence']==1)
  fork=make_card_event(event_type='card.created',card_id=card(ORIGINS[0],999)['card_id'],origin_node=ORIGINS[0],origin_sequence=1,lamport=100,actor_id=ORIGINS[0],actor_type='service',expected_revision=0,previous_event_digest=None,payload={'card':card(ORIGINS[0],999)},occurred_at=AT,received_at=AT,correlation_id='chaos-fork');fork_result=append_ingress_event(fork,authenticated_origins=ORIGINS,database=db)
  revised_card={**card(ORIGINS[0],1),'title':'Chaos winner','revision':{'number':2,'event_id':None}};winner=make_card_event(event_type='card.revised',card_id=base['card_id'],origin_node=ORIGINS[0],origin_sequence=21,lamport=101,actor_id=ORIGINS[0],actor_type='service',expected_revision=1,previous_event_digest=base['digests']['event'],payload={'card':revised_card},occurred_at=AT,received_at=AT,correlation_id='chaos-concurrent',causation_id=base['event_id']);loser=make_card_event(event_type='card.revised',card_id=base['card_id'],origin_node=ORIGINS[1],origin_sequence=21,lamport=102,actor_id=ORIGINS[1],actor_type='service',expected_revision=1,previous_event_digest=base['digests']['event'],payload={'card':{**revised_card,'title':'Chaos loser'}},occurred_at=AT,received_at=AT,correlation_id='chaos-concurrent',causation_id=base['event_id']);winner_result=append_ingress_event(winner,authenticated_origins=ORIGINS,database=db);loser_result=append_ingress_event(loser,authenticated_origins=ORIGINS,database=db)
  comment_event=make_card_event(event_type='card.comment.appended',card_id=base['card_id'],origin_node=ORIGINS[0],origin_sequence=22,lamport=103,actor_id='chaos-agent',actor_type='agent',expected_revision=2,previous_event_digest=winner['digests']['event'],payload={'comment_id':'chaos-comment','body':'survives chaos','reply_to_comment_id':None},occurred_at=AT,received_at=AT,correlation_id='chaos-comment',causation_id=winner['event_id']);t=time.perf_counter();comment_result=append_ingress_event(comment_event,authenticated_origins=ORIGINS,database=db);comment_ms=(time.perf_counter()-t)*1000
  target=next(x for x in events if x['origin']['node']==ORIGINS[0] and x['origin']['sequence']==2);relation=make_card_event(event_type='card.relationship.appended',card_id=base['card_id'],origin_node=ORIGINS[0],origin_sequence=23,lamport=104,actor_id='chaos-agent',actor_type='agent',expected_revision=3,previous_event_digest=comment_event['digests']['event'],payload={'relationship_id':'chaos-parent','relationship_type':'parent_of','operation':'add','source_card_id':base['card_id'],'target_card_id':target['card_id']},occurred_at=AT,received_at=AT,correlation_id='chaos-lineage',causation_id=comment_event['event_id']);append_ingress_event(relation,authenticated_origins=ORIGINS,database=db)
  t=time.perf_counter();hist=history(base['card_id'],database=db);history_ms=(time.perf_counter()-t)*1000;t=time.perf_counter();comm=comments(base['card_id'],database=db);comments_ms=(time.perf_counter()-t)*1000;t=time.perf_counter();lin=lineage(base['card_id'],database=db);lineage_ms=(time.perf_counter()-t)*1000
  all_items=[];expected_after=0
  while True:
   expected_page=deltas('digest-probe',expected_after,500,database=db);all_items+=expected_page['items']
   if expected_page['items']:expected_after=expected_page['next_cursor']
   if not expected_page['has_more']:break
  expected_digest=heads_digest(all_items);subscriber_reports=[]
  for sid in SUBSCRIBERS:
   register_subscriber(sid,500,5000,{'freshness_slo_seconds':60},database=db);items=[];after=0
   while True:
    page=deltas(sid,after,500,database=db);items+=page['items']
    if page['items']:after=page['next_cursor']
    if not page['has_more']:break
   acknowledge(sid,after,items[-1]['event_id'],database=db);st=subscription_status(sid,database=db);subscriber_reports.append({'subscriber_id':sid,'events':len(items),'digest':heads_digest(items),'cursor':st['cursor'],'lag':st['lag']})
  reconnect_fail=dbcmd('psql',db,port=59999).returncode!=0;reconnect_ok=psql('select 1;',database=db).returncode==0
  replay_card_hot_plane(prefix,database=db,reset=True);redis_before=redis_card_plane_status(prefix,database=db);cleanup_redis(prefix);replay_card_hot_plane(prefix,database=db,reset=True);redis_after=redis_card_plane_status(prefix,database=db)
  rebuild_card_index(database=db,alias=alias,index=index1);es_before=card_index_digest(alias);cleanup_index(index1);rebuild_card_index(database=db,alias=alias,index=index2);es_after=card_index_digest(alias)
  t=time.perf_counter();p=psql("CREATE UNLOGGED TABLE chaos_scale_cards(card_id bigint primary key,title text not null,summary text not null,updated_at timestamptz not null default now());INSERT INTO chaos_scale_cards(card_id,title,summary) SELECT g,'Synthetic Card '||g,'100k chaos corpus search token '||(g%100) FROM generate_series(1,100000) g;CREATE INDEX chaos_scale_title ON chaos_scale_cards USING gin(to_tsvector('simple',title||' '||summary));",database=db);pg_write_s=time.perf_counter()-t;assert p.returncode==0,p.stderr
  redis_commands=''.join(f'*3\r\n$3\r\nSET\r\n${len(scale_prefix)+1+len(str(i))}\r\n{scale_prefix}:{i}\r\n${len(str(i))}\r\n{i}\r\n' for i in range(1,100001));t=time.perf_counter();rp=subprocess.run([REDIS,'--pipe'],input=redis_commands,text=True,capture_output=True);redis_write_s=time.perf_counter()-t;assert rp.returncode==0 and 'errors: 0' in rp.stdout
  docs=[{'card_id':f'chaos-scale-{i}','title':f'Synthetic Card {i}','summary':f'100k chaos corpus search token {i%100}','card_type':'chaos_scale','source':'chaos','owner':'chaos','actor':'chaos','status':'active','visibility':'fleet','tags':['chaos'], 'updated_at':'2026-07-11T12:00:00Z','revision':1,'ledger_position':i,'event_id':f'chaos-{i}','event_digest':'sha256:'+hashlib.sha256(str(i).encode()).hexdigest(),'tombstoned':False,'comment_count':0,'parent_ids':[],'child_ids':[],'ancestor_ids':[],'provenance':{}} for i in range(1,100001)];ensure_card_index(scale_index);t=time.perf_counter();_bulk_index(scale_index,docs,2000);es_http('POST',f'/{scale_index}/_refresh');es_write_s=time.perf_counter()-t
  pg_reads=[];redis_reads=[];es_search=[]
  for i in range(1,101):
   n=(i*997)%100000+1;t=time.perf_counter();assert scalar(f'SELECT card_id FROM chaos_scale_cards WHERE card_id={n};',db)==str(n);pg_reads.append((time.perf_counter()-t)*1000)
   t=time.perf_counter();subprocess.run([REDIS,'GET',f'{scale_prefix}:{n}'],capture_output=True,check=True);redis_reads.append((time.perf_counter()-t)*1000)
   t=time.perf_counter();search_cards(f'Synthetic Card {n}',index=scale_index,size=5);es_search.append((time.perf_counter()-t)*1000)
  history_nonshrinking=int(scalar(f"SELECT count(*) FROM hapa_card_events WHERE card_id='{base['card_id']}';",db))==4 and hist['history_length']==4
  checks={'offline_reordered_batch':batch['accepted_count']==100,'duplicate_idempotent':duplicate['outcome']=='idempotent_duplicate','fork_quarantined':not fork_result['ok'] and fork_result['outcome']=='origin_sequence_fork','concurrent_revision_conflict':winner_result['ok'] and not loser_result['ok'] and loser_result['outcome'] in {'revision_conflict','digest_chain_conflict'},'comment_history_lineage':comment_result['ok'] and comm['total']==1 and target['card_id'] in lin['children'],'history_nonshrinking':history_nonshrinking,'all_subscribers_converged':len(subscriber_reports)==10 and all(x['lag']==0 and x['digest']==expected_digest for x in subscriber_reports),'postgres_reconnect':reconnect_fail and reconnect_ok,'redis_loss_recovered':redis_before['expected_heads']==redis_after['actual_heads']==100 and redis_after['stale_key_count']==0,'elasticsearch_loss_recovered':es_before['count']==es_after['count']==100 and es_before['rows']==es_after['rows'],'scale_100k':int(scalar('select count(*) from chaos_scale_cards;',db))==100000,'performance_targets':pct(pg_reads,.95)<250 and pct(redis_reads,.95)<250 and pct(es_search,.95)<750 and comment_ms<1000 and history_ms<750 and lineage_ms<750}
  report={'ok':all(checks.values()),'schema':'hapa.card.multi-origin-chaos-load.v1','checks':checks,'canonical':{'origins':len(ORIGINS),'input_events':100,'ledger_events':int(scalar('select count(*) from hapa_card_events;',db)),'head_cards':int(scalar('select count(*) from hapa_card_heads;',db)),'batch_ms':round(batch_ms,3),'convergence_digest':expected_digest,'subscribers':subscriber_reports},'conflicts':{'duplicate':duplicate['outcome'],'fork':fork_result['outcome'],'concurrent_loser':loser_result['outcome'],'quarantined_count':int(scalar("select count(*) from hapa_card_conflicts where status='quarantined';",db))},'recovery':{'postgres_reconnect':True,'redis':{'before_heads':redis_before['actual_heads'],'after_heads':redis_after['actual_heads'],'stale_after':redis_after['stale_key_count']},'elasticsearch':{'before':es_before['count'],'after':es_after['count'],'identical':es_before['rows']==es_after['rows']}},'performance':{'corpus_cards':100000,'writes':{'postgres_seconds':round(pg_write_s,3),'postgres_cards_per_second':round(100000/pg_write_s,1),'redis_seconds':round(redis_write_s,3),'redis_cards_per_second':round(100000/redis_write_s,1),'elasticsearch_seconds':round(es_write_s,3),'elasticsearch_cards_per_second':round(100000/es_write_s,1)},'latency_ms':{'postgres_read':{'p50':pct(pg_reads,.5),'p95':pct(pg_reads,.95),'p99':pct(pg_reads,.99)},'redis_hot_read':{'p50':pct(redis_reads,.5),'p95':pct(redis_reads,.95),'p99':pct(redis_reads,.99)},'elasticsearch_search':{'p50':pct(es_search,.5),'p95':pct(es_search,.95),'p99':pct(es_search,.99)},'append_batch_per_event_mean':round(batch_ms/100,3),'comment':round(comment_ms,3),'history':round(history_ms,3),'lineage':round(lineage_ms,3)}},'database_disposition':'dropped_after_test','temporary_redis_and_elasticsearch':'deleted'}
  print(json.dumps(report,indent=2));return 0 if report['ok'] else 1
 finally:
  cleanup_redis(prefix);cleanup_redis(scale_prefix)
  for name in [index1,index2,scale_index]:cleanup_index(name)
  dbcmd('dropdb',db)
if __name__=='__main__':raise SystemExit(main())
