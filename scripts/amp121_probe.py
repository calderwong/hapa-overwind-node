#!/usr/bin/env python3
"""Inspect hapa_card_events schema + existing amp121 twin-memory cards."""
import subprocess
import sys

sys.path.insert(0, '/Users/calderwong/Desktop/hapa-overwind-node')
from hapa_overwind import settings  # noqa: E402


def sql(q):
    proc = subprocess.run(
        [str(settings.POSTGRES_PSQL), '-h', settings.POSTGRES_HOST, '-d', settings.POSTGRES_DB,
         '-t', '-A', '-F', '|', '-c', q],
        text=True, capture_output=True, check=False,
    )
    return proc.stdout.strip() or f'ERR: {proc.stderr[:300]}'


print(sql("select column_name from information_schema.columns where table_name='hapa_card_events' order by ordinal_position"))
print('---')
print(sql("select count(*) from hapa_card_events where card_id like '%dHdpbi1tZW1vcnk6%'"))
