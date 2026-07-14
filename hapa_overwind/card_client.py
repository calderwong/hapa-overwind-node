"""Thin authoritative HTTP SDK shared by operators and agent tools."""
from __future__ import annotations
import json
from typing import Any,Dict,Mapping,Optional
from urllib.error import HTTPError
from urllib.parse import quote,urlencode
from urllib.request import Request,urlopen

class HapaCardClientError(RuntimeError):
 def __init__(self,status:int,payload:Mapping[str,Any]):super().__init__(str(payload.get('message') or payload.get('error') or status));self.status=status;self.payload=dict(payload)
class HapaCardClient:
 def __init__(self,base_url='http://127.0.0.1:8788',token='',origin_node='',admin=False):self.base_url=base_url.rstrip('/');self.token=token;self.origin_node=origin_node;self.admin=admin
 def request(self,method:str,path:str,body:Optional[Mapping[str,Any]]=None,admin=False)->Dict[str,Any]:
  headers={'Content-Type':'application/json'}
  if self.token:headers['Authorization']=f'Bearer {self.token}'
  if self.origin_node:headers['X-Hapa-Origin-Node']=self.origin_node
  if admin or self.admin:headers['X-Hapa-Admin']='true'
  req=Request(self.base_url+path,data=json.dumps(dict(body)).encode() if body is not None else None,method=method,headers=headers)
  try:
   with urlopen(req,timeout=30) as r:return json.load(r)
  except HTTPError as exc:
   try:payload=json.loads(exc.read())
   except Exception:payload={'error':'http_error','message':str(exc)}
   raise HapaCardClientError(exc.code,payload) from exc
 def get(self,card_id:str):return self.request('GET',f'/v1/cards/{quote(card_id,safe="")}')
 def search(self,q='',**params):return self.request('GET','/v1/cards/search?'+urlencode({'q':q,**{k:v for k,v in params.items() if v not in (None,'')}}))
 def history(self,card_id:str,**params):return self.request('GET',f'/v1/cards/{quote(card_id,safe="")}/history?'+urlencode(params))
 def comments(self,card_id:str,**params):return self.request('GET',f'/v1/cards/{quote(card_id,safe="")}/comments?'+urlencode(params))
 def lineage(self,card_id:str,**params):return self.request('GET',f'/v1/cards/{quote(card_id,safe="")}/lineage?'+urlencode(params))
 def observability(self):return self.request('GET','/v1/cards/observability')
 def mutate(self,operation:str,body:Mapping[str,Any],card_id='',confirm=False):
  privileged={'tombstone','restore','comment_moderate','relationship_tombstone'}
  if operation in privileged and not confirm:raise ValueError(f'{operation} requires explicit confirmation')
  q=quote(card_id,safe='')
  paths={'create':'/v1/cards','revise':f'/v1/cards/{q}/revisions','tombstone':f'/v1/cards/{q}/tombstone','restore':f'/v1/cards/{q}/restore','comment':f'/v1/cards/{q}/comments','comment_moderate':f'/v1/cards/{q}/comments','relationship':f'/v1/cards/{q}/relationships','relationship_tombstone':f'/v1/cards/{q}/relationships'}
  if operation not in paths:raise ValueError(f'unsupported client mutation: {operation}')
  return self.request('POST',paths[operation],body)
 def admin_status(self):return self.request('GET','/v1/admin/cards/sync',admin=True)
 def admin_repair(self,body:Mapping[str,Any],confirm=False):
  if not confirm:raise ValueError('admin repair requires explicit confirmation')
  return self.request('POST','/v1/admin/cards/repair',body,admin=True)
