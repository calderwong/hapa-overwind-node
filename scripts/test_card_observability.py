#!/usr/bin/env python3
from __future__ import annotations
import json,os,subprocess,sys
from datetime import datetime,timezone
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from hapa_overwind import settings  # noqa:E402
from hapa_overwind.card_contract import normalize_card  # noqa:E402
from hapa_overwind.card_events import make_card_event  # noqa:E402
from hapa_overwind.card_ingress import append_ingress_event  # noqa:E402
from hapa_overwind.card_ledger import apply_card_ledger_schema,psql  # noqa:E402
from hapa_overwind.card_observability import CARD_LATENCY,status  # noqa:E402
from hapa_overwind.card_subscriptions import register_subscriber  # noqa:E402
PG=settings.POSTGRES_PSQL.parent
def dbcmd(n,d):return subprocess.run([str(PG/n),'-h',settings.POSTGRES_HOST,d],text=True,capture_output=True,check=False)
def main():
 db=f'hapa_overwind_observability_test_{os.getpid()}';assert dbcmd('createdb',db).returncode==0
 try:
  apply_card_ledger_schema(database=db);at=datetime.now(timezone.utc).isoformat();card=normalize_card(origin_node='slo-origin',origin_local_id='card-1',authoritative={'fixture':True},card_type='fixture',title='SLO fixture',summary='',owner='slo-origin',actor='slo-agent',truth_state='origin-acknowledged',visibility='fleet',revision=1,origin_created_at=at,origin_updated_at=at,acknowledged_at=at,source_schema='fixture.v1',source_ref='fixture://slo')
  event=make_card_event(event_type='card.created',card_id=card['card_id'],origin_node='slo-origin',origin_sequence=1,lamport=1,actor_id='slo-agent',actor_type='agent',expected_revision=0,previous_event_digest=None,payload={'card':card},occurred_at=at,received_at=at,correlation_id='slo-fixture')
  assert append_ingress_event(event,authenticated_origins=['slo-origin'],database=db)['ok']
  register_subscriber('stalled-fixture',max_batch=100,backpressure_threshold=10,config={'freshness_slo_seconds':1},database=db)
  psql("UPDATE hapa_card_outbox SET status='delivered',delivered_at=now();UPDATE hapa_card_outbox_deliveries SET status='delivered',delivered_at=now();INSERT INTO hapa_card_subscriber_checkpoints(subscriber_id,stream_name,last_ledger_position,last_event_id,state) SELECT subscriber_id,'hapa-card-events',1,'"+event['event_id']+"','{}'::jsonb FROM hapa_card_subscribers ON CONFLICT(subscriber_id,stream_name) DO UPDATE SET last_ledger_position=1,last_event_id=excluded.last_event_id;INSERT INTO hapa_card_dead_letters(subscriber_id,event_id,reason_code,attempts,payload) VALUES('card-feed','"+event['event_id']+"','injected_failure',3,'{}');",database=db)
  for operation,backend,values in [('read','redis',[2,3,4]),('search','elasticsearch',[10,20,30]),('append','postgres',[12,18,24]),('comment','postgres',[8,11,15]),('lineage','postgres',[5,7,9])]:
   for value in values:CARD_LATENCY.observe(operation,backend,value,200)
  injected=status(database=db,overrides={'redis':{'available':True,'watermark':0,'head_count':1,'stale_key_count':1},'elasticsearch':{'available':True,'watermark':0,'document_count':1,'stale_document_count':1}})
  gates={x['gate'] for x in injected['failing_gates']};latency={x['operation']:x for x in injected['api_latency']}
  psql("INSERT INTO hapa_card_subscriber_checkpoints(subscriber_id,stream_name,last_ledger_position,last_event_id,state) VALUES('stalled-fixture','hapa-card-events',1,'"+event['event_id']+"','{}') ON CONFLICT(subscriber_id,stream_name) DO UPDATE SET last_ledger_position=1,last_event_id=excluded.last_event_id;UPDATE hapa_card_dead_letters SET resolved_at=now();",database=db)
  healed=status(database=db,overrides={'redis':{'available':True,'watermark':1,'head_count':1,'stale_key_count':0},'elasticsearch':{'available':True,'watermark':1,'document_count':1,'stale_document_count':0}})
  checks={'stalled_consumer_detected':'subscriber_lag' in gates,'stale_elasticsearch_detected':'elasticsearch_drift' in gates,'stale_redis_detected':'redis_drift' in gates,'dead_letter_detected':'dead_letters' in gates,'actionable_repairs':all(x.get('repair') for x in injected['failing_gates']),'latency_operations':set(latency)=={'read','search','append','comment','lineage'},'latency_percentiles':all(all(k in x for k in ('p50_ms','p95_ms','p99_ms','error_rate','backend')) for x in latency.values()),'privacy_safe':injected['privacy'].startswith('aggregate-only'),'heals_cleanly':healed['ok'] and not healed['failing_gates']}
  report={'ok':all(checks.values()),'schema':'hapa.card.observability-injected-failure-test.v1','checks':checks,'injected_gates':injected['failing_gates'],'latency':injected['api_latency'],'healed':{'ok':healed['ok'],'failing_gates':healed['failing_gates']},'database_disposition':'dropped_after_test'}
  print(json.dumps(report,indent=2));return 0 if report['ok'] else 1
 finally:dbcmd('dropdb',db)
if __name__=='__main__':raise SystemExit(main())
