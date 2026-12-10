#!/usr/bin/python3
"""Export the existing server telemetry and health over a restricted SSH key."""
import json
import os
import pathlib
import subprocess
import time
import urllib.error
import urllib.request


def filesystem_usage(filesystems):
    stats = os.statvfs('/')
    available = stats.f_bavail * stats.f_frsize
    total = stats.f_blocks * stats.f_frsize
    used = total - available
    root = {'key': 'root', 'label': 'SYSTEM ROOT', 'total_bytes': total,
            'used_bytes': used, 'percent': round(used * 100 / total, 1) if total else None}
    try:
        shared_storage = os.stat('/srv/storage').st_dev == os.stat('/').st_dev
    except OSError:
        shared_storage = False
    if shared_storage:
        root['label'] = 'SYSTEM / DATA'
        disks = [root] + [disk for disk in filesystems if disk.get('key') not in {'root', 'storage'}]
    else:
        disks = [disk for disk in filesystems if disk.get('key') != 'root'] + [root]
    return disks, available


def snapshot():
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open('http://127.0.0.1:8088/status.json', timeout=6) as response:
        data = json.load(response)
    checks = {}
    for name, port, path in [('kingogpt', 8000, '/health'), ('iot', 8091, '/health'),
                             ('vtuber', 12393, '/'), ('dashboard', 8088, '/health')]:
        try:
            with opener.open(f'http://127.0.0.1:{port}{path}', timeout=2) as response:
                checks[name] = {'status': 'up' if response.status == 200 else 'down'}
        except (OSError, ValueError, urllib.error.URLError):
            checks[name] = {'status': 'down'}
    for name, unit in [('hermes', 'hermes-gateway.service'), ('voice', 'voice-gpu.service')]:
        p = subprocess.run(['systemctl', '--user', 'is-active', unit], capture_output=True,
                           text=True, timeout=3)
        checks[name] = {'status': 'up' if p.returncode == 0 else 'down'}
    server = data.setdefault('server', {})
    server['filesystems'], available = filesystem_usage(server.get('filesystems', []))
    checks['server-disk'] = {'status': 'warn' if available < 2 * 1024**3 else 'up',
                             'detail': f'Root free {available / 1024**3:.1f} GiB'}
    return {'sampled_at': time.time(), 'telemetry': data, 'checks': checks}


if __name__ == '__main__':
    try:
        print(json.dumps(snapshot(), allow_nan=False))
    except Exception as error:
        print(json.dumps({'error': type(error).__name__}))
        raise SystemExit(1)
