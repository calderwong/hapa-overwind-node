#!/usr/bin/env python3
"""Execute Avatar Builder population identity and security smoke."""
from __future__ import annotations
import json, subprocess
from pathlib import Path
AVATAR=Path('/Users/calderwong/Desktop/hapa-avatar-builder')
def main():
 proc=subprocess.run(['node','--test','tests/avatar-service-security.test.mjs'],cwd=AVATAR,text=True,capture_output=True)
 if proc.returncode:raise AssertionError(proc.stdout+'\n'+proc.stderr)
 avatar=json.loads((AVATAR/'data/avatar-store.json').read_text());items=json.loads((AVATAR/'data/item-manager-store.json').read_text())
 report={'ok':True,'service_id':'hapa-avatar-builder','canonical_avatar_cards':len(avatar.get('avatars',[])),
  'canonical_item_cards':len(items.get('cards',[])),'dev_proto_projection_owner':'hapa-dev-proto','combined_view_is_canonical':False,
  'ports':{'8787':'canonical API','8797':'canonical desktop/static instance, same service identity'},
  'loopback_default':True,'cors_allowlist':True,'privileged_auth_fail_closed':True,'request_limit_enforced':True,
  'stale_shell_signature_rejected':True,'security_test':'passed'}
 print(json.dumps(report,indent=2));return 0
if __name__=='__main__':raise SystemExit(main())
