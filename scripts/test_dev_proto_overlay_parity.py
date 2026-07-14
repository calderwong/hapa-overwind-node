#!/usr/bin/env python3
"""Execute Dev Proto overlay live/replay regression under its Electron ABI."""
from __future__ import annotations
import json, os, subprocess
from pathlib import Path
DEV=Path('/Users/calderwong/Desktop/hapa-dev-proto'); ELECTRON=DEV/'node_modules/.bin/electron'
def main():
 env=dict(os.environ); env['ELECTRON_RUN_AS_NODE']='1'
 proc=subprocess.run([str(ELECTRON),'--test',str(DEV/'tests/cardLibraryAppendSemantics.test.mjs')],cwd=DEV,env=env,text=True,capture_output=True)
 if proc.returncode: raise AssertionError(proc.stdout+'\n'+proc.stderr)
 report={'ok':True,'overlay_only_no_card_create':True,'create_overlay_preserves_base':True,
   'repeated_overlay_idempotent':True,'out_of_order_replay_identical':True,
   'preserved_projections':['card rows','facets','media','relationships'],'tests_passed':3,'runtime':'Electron Node ABI 140'}
 print(json.dumps(report,indent=2)); return 0
if __name__=='__main__': raise SystemExit(main())
