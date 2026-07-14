"""Minimal MCP stdio server for Universal Hapa Card tools."""
from __future__ import annotations
import json,os,sys
from .agent_tools import TOOL_DEFINITIONS,call_tool
from .card_client import HapaCardClient
def run()->None:
 client=HapaCardClient(os.environ.get('HAPA_OVERWIND_URL','http://127.0.0.1:8788'),os.environ.get('HAPA_OVERWIND_TOKEN',''),os.environ.get('HAPA_OVERWIND_ORIGIN_NODE',''),admin=os.environ.get('HAPA_OVERWIND_ADMIN','').lower() in {'1','true','yes'})
 for raw in sys.stdin:
  try:
   req=json.loads(raw);method=req.get('method');params=req.get('params') or {}
   if method=='initialize':result={'protocolVersion':'2025-03-26','capabilities':{'tools':{}},'serverInfo':{'name':'hapa-overwind-cards','version':'1.0.0'}}
   elif method=='tools/list':result={'tools':TOOL_DEFINITIONS}
   elif method=='tools/call':result={'content':[{'type':'text','text':json.dumps(call_tool(params['name'],params.get('arguments') or {},client),separators=(',',':'))}]}
   else:raise ValueError(f'unsupported method: {method}')
   print(json.dumps({'jsonrpc':'2.0','id':req.get('id'),'result':result}),flush=True)
  except Exception as exc:print(json.dumps({'jsonrpc':'2.0','id':locals().get('req',{}).get('id'),'error':{'code':-32000,'message':str(exc)}}),flush=True)
if __name__=='__main__':run()
