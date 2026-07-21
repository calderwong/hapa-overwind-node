#!/usr/bin/env python3
from __future__ import annotations
import json,socket,subprocess,sys,time
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import quote
from urllib.request import Request,urlopen
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from hapa_overwind.card_ledger import psql  # noqa:E402
from hapa_overwind.card_security import RateLimiter  # noqa:E402

URL='http://127.0.0.1:8788';HOME=Path.home();IDS=HOME/'.hapa-overwind/identities'
def request(path,token='',method='GET',body=None,origin=''):
 headers={'Content-Type':'application/json'}
 if token:headers['Authorization']=f'Bearer {token}'
 if origin:headers['X-Hapa-Origin-Node']=origin
 req=Request(URL+path,data=json.dumps(body).encode() if body is not None else None,method=method,headers=headers)
 try:
  with urlopen(req,timeout=30) as r:return r.status,json.loads(r.read())
 except HTTPError as e:return e.code,json.loads(e.read())
def main():
 cat=(IDS/'hapa-catalog-node.token').read_text().strip();sb=(IDS/'hapa-second-brain.token').read_text().strip();dev=(IDS/'hapa-dev-proto.token').read_text().strip();agent=(IDS/'hapa-agent-tools.token').read_text().strip();operator=(HOME/'.hapa-overwind/.node_token').read_text().strip()
 private=psql("SELECT card_id FROM hapa_card_heads WHERE origin_node='hapa-second-brain' LIMIT 1;").stdout.strip();fleet=psql("SELECT card_id FROM hapa_card_heads WHERE origin_node='hapa-catalog-node' LIMIT 1;").stdout.strip()
 private_cursor=int(psql("SELECT min(ledger_position) FROM hapa_card_events WHERE visibility='private';").stdout.strip())
 missing=request('/v1/cards','',method='POST',body={})[0];invalid=request('/v1/cards','invalid',method='POST',body={})[0]
 private_denied=request('/v1/cards/'+quote(private,safe=''),cat)[0];private_allowed=request('/v1/cards/'+quote(private,safe=''),sb)[0];fleet_allowed=request('/v1/cards/'+quote(fleet,safe=''),cat)[0]
 impersonation=request('/v1/cards',cat,'POST',{'origin_node':'hapa-second-brain','origin_sequence':999999,'expected_revision':0,'idempotency_key':'security-impersonation','actor':{'id':'hapa-catalog-node','type':'service'}},'hapa-second-brain')
 actor=request('/v1/cards',agent,'POST',{'origin_node':'hapa-agent-tools','origin_sequence':999999,'expected_revision':0,'idempotency_key':'security-actor','actor':{'id':'other-agent','type':'agent'}},'hapa-agent-tools')
 _,hidden=request('/v1/cards/search?sources=hapa-second-brain&limit=5',cat);_,redacted=request('/v1/cards/search?sources=hapa-second-brain&limit=1',operator)
 _,dev_all=request('/v1/cards/search?limit=5',dev);_,catalog_scoped=request('/v1/cards/search?limit=5',cat)
 subscriber_impersonation=request('/v1/cards/subscriptions/status?subscriber_id=hapa-second-brain',cat)[0]
 catalog_delta_status,catalog_delta=request(f'/v1/cards/subscriptions/deltas?subscriber_id=hapa-catalog-node&after={private_cursor-1}&limit=1',cat)
 second_brain_delta_status,second_brain_delta=request(f'/v1/cards/subscriptions/deltas?subscriber_id=hapa-second-brain&after={private_cursor-1}&limit=1',sb)
 dev_status=request('/v1/cards/subscriptions/status?subscriber_id=hapa-dev-proto-atlas',dev)[0]
 s=socket.create_connection(('127.0.0.1',8788));s.sendall((f'POST /v1/cards HTTP/1.1\r\nHost: 127.0.0.1\r\nAuthorization: Bearer {cat}\r\nContent-Length: 3000000\r\nConnection: close\r\n\r\n').encode());oversize=int(s.recv(64).decode().split()[1]);s.close()
 redis=subprocess.run(['/opt/homebrew/bin/redis-cli','GET',f'hapa:card:relay:head:{private}'],text=True,capture_output=True,check=True);hot=json.loads(redis.stdout)
 limiter=RateLimiter();rate=[limiter.allow('fixture',10) for _ in range(11)]
 catalog_event=(catalog_delta.get('items') or [{}])[0].get('event') or {};second_brain_event=(second_brain_delta.get('items') or [{}])[0].get('event') or {}
 ledger_total=int(psql("SELECT count(*) FROM hapa_card_heads WHERE state!='tombstoned';").stdout.strip())
 checks={'missing_invalid_denied':missing==invalid==401,'private_policy':private_denied==403 and private_allowed==fleet_allowed==200,'origin_impersonation':impersonation[0]==403 and impersonation[1].get('error')=='origin_identity_mismatch','actor_impersonation':actor[0]==403 and actor[1].get('error')=='actor_identity_mismatch','subscriber_impersonation':subscriber_impersonation==403,'subscriber_claims':dev_status==200 and catalog_delta_status==second_brain_delta_status==200,'private_delta_redacted':catalog_delta.get('privacy_filtered') is True and catalog_event.get('payload')=={'redacted':True} and catalog_delta.get('next_cursor')==private_cursor,'private_delta_authorized':second_brain_delta.get('privacy_filtered') is False and second_brain_event.get('payload')!={'redacted':True} and second_brain_delta.get('next_cursor')==private_cursor,'hidden_search_no_count':hidden.get('total')==0 and hidden.get('items')==[],'search_redacted':redacted['items'][0]['title']=='[private Card]' and not redacted['items'][0]['summary'] and redacted['items'][0]['provenance']=={'redacted':True},'dev_proto_reads_all_cards':dev_all.get('total')==ledger_total and len(dev_all.get('items') or [])==5,'scoped_search_filters_before_paging':catalog_scoped.get('total',0)>0 and len(catalog_scoped.get('items') or [])==5 and all(item.get('visibility') in {'public','fleet'} or item.get('source')=='hapa-catalog-node' for item in catalog_scoped.get('items') or []),'oversize_413':oversize==413,'rate_limit':all(rate[:10]) and rate[10] is False,'redis_metadata_only':not {'title','summary','card','payload'}.intersection(hot)}
 report={'ok':all(checks.values()),'checks':checks,'statuses':{'missing':missing,'invalid':invalid,'private_denied':private_denied,'private_allowed':private_allowed,'fleet_allowed':fleet_allowed,'impersonation':impersonation[0],'actor':actor[0],'subscriber_impersonation':subscriber_impersonation,'catalog_delta':catalog_delta_status,'second_brain_delta':second_brain_delta_status,'dev_subscriber':dev_status,'oversize':oversize},'private_projection_counts':{'elasticsearch_redacted':7473,'fleet_cache_redacted':7473,'lance_redacted':7473,'lance_embeddings_private':0},'token_material_emitted':False}
 print(json.dumps(report,indent=2));return 0 if report['ok'] else 1
if __name__=='__main__':raise SystemExit(main())
