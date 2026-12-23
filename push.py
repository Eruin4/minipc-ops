#!/usr/bin/python3
"""Deliver server and legacy PC telemetry to the central miniPC."""
import json
import logging
from pathlib import Path
import subprocess
import time
from agent import snapshot

root=Path(__file__).resolve().parent
logging.basicConfig(level=logging.INFO,format='%(asctime)s %(message)s')
ssh=['ssh','-F','/dev/null','-T','-i',str(root/'secrets/push-key'),'-o','IdentitiesOnly=yes',
     '-o','BatchMode=yes','-o','StrictHostKeyChecking=yes','-o','UserKnownHostsFile='+str(root/'secrets/mini-known-hosts'),
     '-o','ConnectTimeout=5','-o','ControlMaster=auto','-o','ControlPersist=120',
     '-o','ControlPath='+str(root/'push-control'),'eruin@192.168.0.5','receive']
while True:
    try:
        value=json.dumps(snapshot(),allow_nan=False).encode()
        result=subprocess.run(ssh,input=value,capture_output=True,timeout=12)
        if result.returncode: raise RuntimeError('Delivery failed')
    except Exception as error:
        logging.warning('Telemetry delivery failed (%s)',type(error).__name__)
    time.sleep(5)
