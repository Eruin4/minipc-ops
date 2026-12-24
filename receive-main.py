#!/usr/bin/python3
"""Receive one telemetry snapshot through a forced SSH command."""
import json
import os
from pathlib import Path
import sys
import tempfile

root=Path(__file__).resolve().parent/'state'
value=sys.stdin.buffer.read(2*1024*1024+1)
if len(value)>2*1024*1024: raise SystemExit('Snapshot too large')
data=json.loads(value)
if data.get('telemetry',{}).get('server',{}).get('machine')!='eruinserver':
    raise SystemExit('Invalid telemetry source')
root.mkdir(mode=0o700,exist_ok=True)
fd,name=tempfile.mkstemp(prefix='.main-',dir=root)
try:
    with os.fdopen(fd,'wb') as stream: stream.write(value)
    os.replace(name,root/'main.json')
finally:
    Path(name).unlink(missing_ok=True)
print('RECEIVED')
