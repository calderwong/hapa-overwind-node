#!/usr/bin/env python3
from __future__ import annotations
import hashlib,json,secrets,os
from pathlib import Path

ROOT=Path.home()/'.hapa-overwind';TOKENS=ROOT/'identities';REGISTRY=ROOT/'card-identities.json'
IDENTITIES={
 'hapa-dev-proto':{'origins':['hapa-dev-proto'],'actors':['*'],'subscriber_ids':['hapa-dev-proto-atlas'],'scopes':['read','write','subscribe','read_all_cards']},
 'hapa-avatar-builder':{'origins':['hapa-avatar-builder'],'actors':['*'],'scopes':['read','write','subscribe']},
 'hapa-catalog-node':{'origins':['hapa-catalog-node'],'actors':['*'],'scopes':['read','write','subscribe']},
 'hapa-lance-node':{'origins':['hapa-lance-node'],'actors':['*'],'scopes':['read','write','subscribe']},
 'hapa-anvil-node':{'origins':['hapa-anvil-node'],'actors':['*'],'scopes':['read','write','subscribe']},
 'hapa-lore-node':{'origins':['hapa-lore-node'],'actors':['*'],'scopes':['read','write','subscribe']},
 'hapa-second-brain':{'origins':['hapa-second-brain','hapa-second-brain-agent-notes'],'actors':['*'],'scopes':['read','write','subscribe','private']},
 'hapa-worldbuilding-wiki':{'origins':[],'actors':[],'scopes':['read','subscribe']},
 'hapa-node-space':{'origins':[],'actors':[],'scopes':['read','subscribe']},
 'hapa-agent-tools':{'origins':['hapa-agent-tools'],'actors':['hapa-agent-tools'],'scopes':['read','write','subscribe']},
}
def main():
 TOKENS.mkdir(parents=True,exist_ok=True);rows=[]
 for identity,claims in IDENTITIES.items():
  path=TOKENS/f'{identity}.token'
  if path.exists():token=path.read_text().strip()
  else:
   token='hapa_node_'+secrets.token_urlsafe(32);path.write_text(token+'\n');os.chmod(path,0o600)
  rows.append({'identity_id':identity,'token_sha256':hashlib.sha256(token.encode()).hexdigest(),**claims})
 payload={'schema':'hapa.card.auth-identity-registry.v1','identities':rows};REGISTRY.write_text(json.dumps(payload,indent=2)+'\n');os.chmod(REGISTRY,0o600)
 print(json.dumps({'ok':True,'registry':str(REGISTRY),'identities':[x['identity_id'] for x in rows]},indent=2))
if __name__=='__main__':main()
