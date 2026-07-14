#!/usr/bin/env python3
"""Create checksum-manifested, private Universal Card Postgres backups."""
from __future__ import annotations
import argparse,hashlib,json,os,shutil,subprocess,sys
from datetime import datetime,timedelta,timezone
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from hapa_overwind import settings  # noqa:E402
from hapa_overwind.card_ledger import psql  # noqa:E402
PG=settings.POSTGRES_PSQL.parent;DEFAULT_ROOT=Path.home()/'.hapa-overwind/backups/cards'
def sha(path):
 h=hashlib.sha256()
 with path.open('rb') as f:
  for chunk in iter(lambda:f.read(1024*1024),b''):h.update(chunk)
 return 'sha256:'+h.hexdigest()
def rows(sql,database=None):
 p=psql(sql,database=database)
 if p.returncode:raise RuntimeError(p.stderr.strip())
 return [x.strip() for x in p.stdout.splitlines() if x.strip()]
def digest(sql,database=None,sort_rows=False):
 values=rows(sql,database)
 if sort_rows:values=sorted(values,key=lambda value:value.split('|',1)[0])
 return 'sha256:'+hashlib.sha256('\n'.join(values).encode()).hexdigest()
def create_backup(output_root:Path=DEFAULT_ROOT,database=None,retention_days:int=14):
 database=database or settings.POSTGRES_DB;now=datetime.now(timezone.utc);backup_id=now.strftime('card-ledger-%Y%m%dT%H%M%S.%fZ')+f'-{os.getpid()}';directory=output_root/backup_id;directory.mkdir(parents=True,mode=0o700);os.chmod(directory,0o700)
 schema=directory/'postgres-schema.dump';cards=directory/'card-data.dump';table_names=rows("SELECT tablename FROM pg_tables WHERE schemaname='public' AND tablename LIKE 'hapa_card_%' ORDER BY tablename;",database);common=['-h',settings.POSTGRES_HOST,'-p',str(settings.POSTGRES_PORT),'-U',settings.POSTGRES_USER,'-Fc','-f']
 commands=[[str(PG/'pg_dump'),*common,str(schema),'--schema-only',database],[str(PG/'pg_dump'),*common,str(cards),'--data-only',*[f'--table=public.{x}' for x in table_names],database]]
 for command in commands:
  p=subprocess.run(command,text=True,capture_output=True,check=False)
  if p.returncode:raise RuntimeError(p.stderr.strip())
 for path in [schema,cards]:os.chmod(path,0o600)
 counts={name:int(rows(f'SELECT count(*) FROM public.{name};',database)[-1]) for name in table_names};head=int(rows('SELECT coalesce(max(ledger_position),0) FROM hapa_card_events;',database)[-1]);event_count=counts.get('hapa_card_events',0)
 manifest={'schema':'hapa.card.backup-manifest.v1','backup_id':backup_id,'created_at':now.isoformat(),'source_database':database,'rpo':{'event_loss':0,'captured_head':head,'target_max_seconds':900},'ledger':{'head':head,'event_count':event_count,'event_digest':digest('SELECT event_digest FROM hapa_card_events ORDER BY ledger_position;',database),'head_digest':digest("SELECT card_id||'|'||revision||'|'||head_event_digest FROM hapa_card_heads;",database,sort_rows=True)},'tables':counts,'required_sets':{'immutable_history':['hapa_card_events'],'identity':['hapa_card_aliases'],'receipts':['hapa_card_receipts'],'checkpoints':['hapa_card_producer_watermarks','hapa_card_subscriber_checkpoints'],'outbox':['hapa_card_outbox','hapa_card_outbox_deliveries','hapa_card_dead_letters'],'projections':['hapa_card_heads','hapa_card_comments','hapa_card_relationships']},'files':{'postgres-schema.dump':{'sha256':sha(schema),'bytes':schema.stat().st_size},'card-data.dump':{'sha256':sha(cards),'bytes':cards.stat().st_size}},'privacy':'contains private Card data; directory 0700 and files 0600; never publish'}
 manifest_path=directory/'manifest.json';manifest_path.write_text(json.dumps(manifest,indent=2)+'\n');os.chmod(manifest_path,0o600)
 cutoff=now-timedelta(days=max(1,retention_days))
 for path in output_root.glob('card-ledger-*'):
  if path!=directory and datetime.fromtimestamp(path.stat().st_mtime,timezone.utc)<cutoff:shutil.rmtree(path)
 return {**manifest,'directory':str(directory),'manifest_path':str(manifest_path)}
def verify(manifest_path:Path):
 data=json.loads(manifest_path.read_text());directory=manifest_path.parent;checks={name:sha(directory/name)==item['sha256'] and (directory/name).stat().st_size==item['bytes'] for name,item in data['files'].items()};return {'ok':all(checks.values()),'schema':'hapa.card.backup-verification.v1','backup_id':data['backup_id'],'checks':checks,'ledger':data['ledger']}
def main():
 p=argparse.ArgumentParser();p.add_argument('command',choices=['create','verify']);p.add_argument('--output-root',default=str(DEFAULT_ROOT));p.add_argument('--manifest');p.add_argument('--retention-days',type=int,default=14);args=p.parse_args();result=create_backup(Path(args.output_root),retention_days=args.retention_days) if args.command=='create' else verify(Path(args.manifest));print(json.dumps(result,indent=2));return 0 if result.get('ok',True) else 1
if __name__=='__main__':raise SystemExit(main())
