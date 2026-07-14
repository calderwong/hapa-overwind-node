"""Scoped local identities for the Universal Card HTTP boundary."""
from __future__ import annotations
import hashlib,hmac,json,os,time
from pathlib import Path
from typing import Any,Dict,List
from . import settings

_cache:Dict[str,Any]={"mtime":None,"claims":[]}

def token_digest(token:str)->str:return hashlib.sha256(token.encode()).hexdigest()

def _registry()->List[Dict[str,Any]]:
 path=settings.CARD_IDENTITY_REGISTRY
 try:mtime=path.stat().st_mtime
 except OSError:return[]
 if _cache["mtime"]!=mtime:
  try:data=json.loads(path.read_text())
  except Exception:data={}
  _cache.update(mtime=mtime,claims=list(data.get("identities") or []))
 return _cache["claims"]

def authenticate(header:str)->Dict[str,Any]:
 if not header.startswith("Bearer "):return{"authenticated":False,"identity_id":"anonymous","scopes":[],"origins":[],"actors":[]}
 token=header[7:]
 if not token:return{"authenticated":False,"identity_id":"anonymous","scopes":[],"origins":[],"actors":[]}
 if settings.TOKEN and hmac.compare_digest(token,settings.TOKEN):
  return{"authenticated":True,"identity_id":"overwind-local-operator-relay","scopes":["read","write","subscribe","admin","private","relay"],"origins":["*"],"actors":["*"],"subscriber_ids":["*"]}
 found=token_digest(token)
 for claim in _registry():
  if hmac.compare_digest(str(claim.get("token_sha256") or ""),found):
   return{"authenticated":True,"identity_id":str(claim.get("identity_id") or "node"),"scopes":list(claim.get("scopes") or ["read","write","subscribe"]),"origins":list(claim.get("origins") or []),"actors":list(claim.get("actors") or claim.get("origins") or []),"subscriber_ids":list(claim.get("subscriber_ids") or [claim.get("identity_id")])}
 return{"authenticated":False,"identity_id":"unknown","scopes":[],"origins":[],"actors":[]}

def has_scope(claims:Dict[str,Any],scope:str)->bool:return bool(claims.get("authenticated")) and (scope in claims.get("scopes",[]) or "*" in claims.get("scopes",[]))
def authorized_origins(claims:Dict[str,Any],requested:str)->List[str]:
 values=[x.strip() for x in requested.split(",") if x.strip()]
 allowed=set(claims.get("origins") or [])
 return values if "relay" in claims.get("scopes",[]) and "*" in allowed else [x for x in values if x in allowed]
def actor_allowed(claims:Dict[str,Any],actor_id:str)->bool:
 allowed=set(claims.get("actors") or []);return bool(actor_id) and ("*" in allowed or actor_id in allowed)
def subscriber_allowed(claims:Dict[str,Any],subscriber_id:str)->bool:
 allowed=set(claims.get('subscriber_ids') or []);return bool(subscriber_id) and ('*' in allowed or subscriber_id in allowed)

class RateLimiter:
 def __init__(self):self.buckets:Dict[str,List[float]]={}
 def allow(self,key:str,limit:int)->bool:
  now=time.monotonic();bucket=[x for x in self.buckets.get(key,[]) if now-x<60]
  if len(bucket)>=limit:self.buckets[key]=bucket;return False
  bucket.append(now);self.buckets[key]=bucket;return True
