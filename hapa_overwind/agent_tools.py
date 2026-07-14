"""Agent/MCP tool definitions backed by the same HapaCardClient SDK."""
from __future__ import annotations
from typing import Any,Dict,Mapping
from .card_client import HapaCardClient

TOOL_DEFINITIONS=[
 {'name':'hapa_card_get','description':'Get one authoritative Hapa Card with revision and consistency metadata','inputSchema':{'type':'object','required':['card_id'],'properties':{'card_id':{'type':'string'}}}},
 {'name':'hapa_card_search','description':'Search authoritative Hapa Cards','inputSchema':{'type':'object','properties':{'q':{'type':'string'},'sources':{'type':'string'},'limit':{'type':'integer'}}}},
 {'name':'hapa_card_history','description':'Read immutable Card history','inputSchema':{'type':'object','required':['card_id'],'properties':{'card_id':{'type':'string'},'limit':{'type':'integer'}}}},
 {'name':'hapa_card_comments','description':'Read Card comments at an authoritative watermark','inputSchema':{'type':'object','required':['card_id'],'properties':{'card_id':{'type':'string'}}}},
 {'name':'hapa_card_lineage','description':'Read parent, child, ancestry, descendants, roots, and causal lineage','inputSchema':{'type':'object','required':['card_id'],'properties':{'card_id':{'type':'string'},'include_inactive':{'type':'boolean'}}}},
 {'name':'hapa_card_observability','description':'Read privacy-safe Card convergence SLOs, drift gates, and API latency','inputSchema':{'type':'object','properties':{}}},
 {'name':'hapa_card_mutate','description':'Append a Card mutation; privileged operations require confirm=true','inputSchema':{'type':'object','required':['operation','body'],'properties':{'operation':{'type':'string'},'card_id':{'type':'string'},'body':{'type':'object'},'confirm':{'type':'boolean'}}}},
 {'name':'hapa_card_admin_status','description':'Read scriptable Card sync diagnostics (admin scope)','inputSchema':{'type':'object','properties':{}}},
 {'name':'hapa_card_admin_repair','description':'Run a scoped audited Card repair; requires confirm=true','inputSchema':{'type':'object','required':['body','confirm'],'properties':{'body':{'type':'object'},'confirm':{'const':True}}}}
]
def call_tool(name:str,args:Mapping[str,Any],client:HapaCardClient)->Dict[str,Any]:
 if name=='hapa_card_get':return client.get(str(args['card_id']))
 if name=='hapa_card_search':return client.search(str(args.get('q') or ''),sources=args.get('sources'),limit=args.get('limit'))
 if name=='hapa_card_history':return client.history(str(args['card_id']),limit=args.get('limit',100))
 if name=='hapa_card_comments':return client.comments(str(args['card_id']))
 if name=='hapa_card_lineage':return client.lineage(str(args['card_id']),include_inactive=str(bool(args.get('include_inactive'))).lower())
 if name=='hapa_card_observability':return client.observability()
 if name=='hapa_card_mutate':return client.mutate(str(args['operation']),args.get('body') or {},str(args.get('card_id') or ''),confirm=bool(args.get('confirm')))
 if name=='hapa_card_admin_status':return client.admin_status()
 if name=='hapa_card_admin_repair':return client.admin_repair(args.get('body') or {},confirm=bool(args.get('confirm')))
 raise ValueError(f'unknown Hapa Card tool: {name}')
