#!/usr/bin/python3
"""Central telemetry, service checks, and display policy for the miniPC."""
import copy
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import hmac
import http.client
import json
import logging
import math
import os
from pathlib import Path
import socket
import sqlite3
import ssl
import subprocess
import sys
import threading
import tempfile
import time
import urllib.error
import urllib.request

ROOT = Path(__file__).resolve().parent
STATE_DIR = ROOT / 'state'
LOG = logging.getLogger('minipc-hub')
MAX_BODY = 16384


class State:
    def __init__(self, clock=time.monotonic, wallclock=time.time, persistence=None):
        self.clock = clock
        self.wallclock = wallclock
        self.persistence = Path(persistence) if persistence else None
        self.lock = threading.RLock()
        self.source = {}
        self.source_at = None
        self.direct_pc = None
        self.direct_at = None
        self.direct_received = None
        self.room = {}
        self.room_at = None
        self.checks = {}
        self.history = []
        self.mini = {}
        self.mini_at = None
        self.direct_required = bool(self.persistence and self.persistence.exists())
        if self.direct_required:
            try:
                saved=json.loads(self.persistence.read_text())
                epoch=saved['received_epoch']
                if type(epoch) not in (int,float) or not math.isfinite(epoch) or not isinstance(saved['payload'],dict):
                    raise ValueError('Invalid PC checkpoint')
                self.direct_pc=saved['payload']
                self.direct_at=self.clock()-max(0,self.wallclock()-epoch)
                self.direct_received=saved['received_at']
            except (OSError,ValueError,KeyError,TypeError):
                LOG.warning('PC checkpoint unavailable; waiting for a direct report')

    def set_source(self, data):
        if not isinstance(data.get('telemetry'), dict):
            raise ValueError('Invalid telemetry')
        with self.lock:
            self.source = data['telemetry']
            sampled_at=data.get('sampled_at')
            age=max(0,self.wallclock()-sampled_at) if type(sampled_at) in (int,float) and math.isfinite(sampled_at) else 0
            self.source_at = self.clock()-age
            for name, check in data.get('checks', {}).items():
                self.checks[name] = check
            self.checks['server-link'] = {'status': 'up'}

    def accept_pc(self, payload, normalize):
        normalized = normalize(payload)
        with self.lock:
            self.direct_pc = normalized
            self.direct_at = self.clock()
            self.direct_received = datetime.now(timezone.utc).isoformat()
            self.direct_required = True
            if self.persistence:
                self.persistence.parent.mkdir(mode=0o700,parents=True,exist_ok=True)
                fd,name=tempfile.mkstemp(prefix='.pc-',dir=self.persistence.parent)
                try:
                    with os.fdopen(fd,'w') as stream:
                        json.dump({'payload':normalized,'received_epoch':self.wallclock(),'received_at':self.direct_received},stream,allow_nan=False)
                    os.replace(name,self.persistence)
                except OSError:
                    LOG.exception('Cannot save PC telemetry checkpoint')
                finally:
                    Path(name).unlink(missing_ok=True)
            memory = normalized.get('memory') or {}
            network = normalized.get('network') or {}
            self.history.append({'at': self.direct_received,
                                 'cpu': normalized.get('cpu_percent'), 'ram': memory.get('percent'),
                                 'gpu': normalized.get('gpu_percent'),
                                 'network_down': network.get('received_bps'),
                                 'network_up': network.get('transmitted_bps')})
            self.history = self.history[-360:]

    def payload(self):
        with self.lock:
            result = copy.deepcopy(self.source)
            now = self.clock()
            source_live = self.source_at is not None and now - self.source_at < 20
            server = result.get('server') or {}
            server['online'] = source_live
            server['age_seconds'] = round(max(0,now-self.source_at),1) if self.source_at is not None else None
            result['mini_pc'] = copy.deepcopy(self.mini)
            result['mini_pc']['age_seconds'] = round(max(0,now-self.mini_at),1) if self.mini_at is not None else None
            result['mini_pc']['online'] = self.mini_at is not None and now-self.mini_at<20
            result['server'] = server
            if self.direct_pc is not None:
                pc = copy.deepcopy(self.direct_pc)
                age = max(0, now - self.direct_at)
                pc.update(online=age < 15, age_seconds=round(age, 1), received_at=self.direct_received)
                result['history'] = copy.deepcopy(self.history)
                authority = 'direct'
                display_online = pc['online']
            else:
                pc = result.get('main_pc') or {}
                authority = 'direct' if self.direct_required else 'server-relay'
                # A broken server connection is not evidence that the PC shut down.
                known = not self.direct_required and source_live and pc.get('received_at') is not None and type(pc.get('online')) is bool
                display_online = pc.get('online') if known else None
                if not source_live:
                    pc['online'] = False
            result['main_pc'] = pc
            result['display_policy'] = {'online': display_online, 'source': authority,
                                         'server_link_online': source_live}
            result['room_temperature'] = copy.deepcopy(self.room) if self.room_at is not None and now-self.room_at < 120 else {'celsius': None, 'humidity_percent': None}
            checks = copy.deepcopy(self.checks)
            if not source_live:
                checks['server-link'] = {'status': 'down'}
                for name in ['kingogpt', 'iot', 'vtuber', 'dashboard', 'hermes', 'voice', 'server-disk']:
                    checks[name] = {'status': 'unknown', 'detail': 'Server link unavailable'}
            counts = {kind: sum(c.get('status') == kind for c in checks.values()) for kind in ['up','warn','down','unknown']}
            failures = [name+': '+c.get('detail',c.get('status','unknown')) for name,c in checks.items() if c.get('status') in ['down','warn','unknown']]
            result['service_health'] = {'counts': counts, 'checks': checks,
                                         'summary': f"CHECKS  {counts['up']} OK / {counts['warn']} WARN / {counts['down']} DOWN / {counts['unknown']} UNKNOWN",
                                         'issue': failures[0] if failures else 'All monitored services available'}
            result['updated_at'] = datetime.now(timezone.utc).isoformat()
            return result


STATE = State(persistence=STATE_DIR/'direct-pc.json')


def source_loop():
    last_stamp=None
    while True:
        try:
            path=STATE_DIR/'main.json'
            stamp=path.stat().st_mtime_ns
            if stamp!=last_stamp:
                value=path.read_bytes()
                if len(value)>2*1024*1024: raise ValueError('Telemetry too large')
                if time.time()-path.stat().st_mtime<20:
                    STATE.set_source(json.loads(value))
                last_stamp=stamp
        except (OSError, ValueError) as error:
            LOG.warning('Server telemetry unavailable (%s)', type(error).__name__)
        time.sleep(2)


def mini_loop():
    from mini_metrics import MiniMetrics
    sampler=MiniMetrics()
    while True:
        try:
            value=sampler.sample()
            with STATE.lock:
                STATE.mini=value
                STATE.mini_at=STATE.clock()
        except (OSError,ValueError,KeyError) as error:
            LOG.warning('MiniPC sampling unavailable (%s)',type(error).__name__)
        time.sleep(5)


def room_loop():
    sys.path.insert(0,str(ROOT.parent/'server-status'))
    from status_dashboard import read_room_sensor
    while True:
        try:
            value = read_room_sensor(path=Path.home()/'.config/tuya-automation/room-sensor.json')
            with STATE.lock:
                STATE.room = {'celsius': value['temperature_celsius'],
                               'humidity_percent': value['humidity_percent']}
                STATE.room_at = STATE.clock()
        except (OSError, ValueError, RuntimeError, KeyError) as error:
            LOG.warning('Room sensor unavailable (%s)', type(error).__name__)
        time.sleep(30)


def tls_request(hostname, ip, port, path, context, headers=None):
    conn = http.client.HTTPSConnection(hostname, port, context=context, timeout=6)
    conn._create_connection = lambda address, timeout, source_address=None: socket.create_connection((ip, address[1]),timeout,source_address)
    try:
        conn.request('GET',path,headers=headers or {})
        response = conn.getresponse()
        response.read(16384)
        return response.status
    finally:
        conn.close()


PHONE_MODE_FILE = Path('/var/lib/eruin-phone-vpn/mode')
PHONE_STATUS_FILE = Path('/run/eruin-phone-vpn/status.json')


def phone_vpn_check(run=subprocess.run, now=time.time, mode_file=PHONE_MODE_FILE, status_file=PHONE_STATUS_FILE):
    """Phone exit path on this host. Catches the 2026-12-04 failure: services up but policy rule 1000 gone."""
    def out(*args):
        return run(list(args), capture_output=True, text=True, timeout=4).stdout.strip()
    try:
        if out('systemctl', 'is-active', 'eruin-phone-vpn-guard.service') != 'active':
            return {'status': 'down', 'detail': 'Guard inactive; phone exit blocked by failsafe'}
        try:
            mode = mode_file.read_text().strip()
        except OSError:
            mode = 'vpn'
        if mode == 'direct':
            return {'status': 'up', 'detail': 'Direct mode (home line)'}
        priorities = {str(r.get('priority')) for r in json.loads(out('ip', '-4', '-j', 'rule', 'show') or '[]')}
        if not {'1000', '1001'} <= priorities:
            return {'status': 'down', 'detail': 'Phone policy rule missing; phone blocked'}
        if out('systemctl', 'is-active', 'eruin-phone-vpn.service') != 'active':
            return {'status': 'down', 'detail': 'Proton tunnel stopped; phone blocked'}
        status = json.loads(status_file.read_text())
        checked = status.get('checked_at_unix')
        if not status.get('healthy') or type(checked) not in (int, float) or now() - checked > 180:
            return {'status': 'down', 'detail': 'Proton tunnel unhealthy; phone blocked'}
        return {'status': 'up', 'detail': f"Proton {status.get('vpn_ip')}"}
    except (OSError, ValueError, subprocess.SubprocessError):
        return {'status': 'unknown', 'detail': 'Could not read phone VPN state'}


def local_checks():
    checks = {}
    for name, ip in [('dns-primary','192.168.0.5'),('dns-secondary','192.168.0.3')]:  # miniPC is primary since 2026-12-06
        try:
            p = subprocess.run(['dig', '@'+ip, 'example.org', 'A', '+time=2', '+tries=1'],
                               capture_output=True, text=True, timeout=4)
        except subprocess.TimeoutExpired:
            checks[name] = {'status': 'down', 'detail': 'DNS query timed out'}
            continue
        except OSError:
            checks[name] = {'status': 'unknown', 'detail': 'Could not run DNS probe'}
            continue
        checks[name] = {'status':'up' if p.returncode==0 and 'status: NOERROR' in p.stdout and 'ANSWER: 0' not in p.stdout else 'down'}
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open('http://127.0.0.1:8091/health',timeout=3) as response:
            checks['iot-mini'] = {'status':'up' if response.status==200 else 'down'}
    except OSError:
        checks['iot-mini'] = {'status':'down'}
    try:
        status = tls_request('eruin.mooo.com','192.168.0.5',443,'/google-automation/',ssl.create_default_context())
        checks['website'] = {'status':'up' if status==200 else 'down'}
        with socket.create_connection(('192.168.0.5',443),timeout=4) as sock:
            with ssl.create_default_context().wrap_socket(sock,server_hostname='eruin.mooo.com') as secure:
                days=(ssl.cert_time_to_seconds(secure.getpeercert()['notAfter'])-time.time())/86400
        checks['certificate']={'status':'warn' if days<14 else 'up','detail':f'{days:.0f} days remaining'}
    except (OSError,ValueError,KeyError):
        checks['website']={'status':'down'}
        checks['certificate']={'status':'unknown'}
    try:
        relay=ROOT.parent/'antigrid/.runtime'
        token=json.loads((relay/'control.json').read_text())['apiToken']
        context=ssl.create_default_context(cafile=str(relay/'tls/server.crt'))
        status=tls_request('192.168.0.5','192.168.0.5',18082,'/debug/status',context,{'Authorization':'Bearer '+token})
        checks['antigrid']={'status':'up' if status==200 else 'down'}
    except (OSError,ValueError,KeyError):
        checks['antigrid']={'status':'down'}
    checks['phone-vpn']=phone_vpn_check()
    return checks


def checks_loop():
    db=sqlite3.connect(STATE_DIR/'health.sqlite3')
    db.execute('CREATE TABLE IF NOT EXISTS observations(at REAL,name TEXT,status TEXT,detail TEXT)')
    db.execute('CREATE INDEX IF NOT EXISTS observation_time ON observations(at)')
    previous={}
    while True:
        try:
            values=local_checks()
            with STATE.lock: STATE.checks.update(values)
            observed=STATE.payload()['service_health']['checks']
            now=time.time()
            db.executemany('INSERT INTO observations VALUES(?,?,?,?)',[(now,name,value['status'],value.get('detail','')) for name,value in observed.items()])
            db.execute('DELETE FROM observations WHERE at < ?',(now-30*86400,))
            db.commit()
            for name,value in observed.items():
                if previous.get(name)!=value['status']:
                    LOG.info('Health change: %s %s',name,value['status'])
            previous={name:value['status'] for name,value in observed.items()}
        except Exception as error:
            LOG.exception('Health sampling failed (%s)',type(error).__name__)
        time.sleep(30)


class Handler(BaseHTTPRequestHandler):
    def reply(self,status,value):
        data=json.dumps(value,allow_nan=False).encode()
        self.send_response(status)
        self.send_header('Content-Type','application/json')
        self.send_header('Content-Length',str(len(data)))
        self.send_header('Cache-Control','no-store')
        self.end_headers()
        self.wfile.write(data)

    def authenticated(self):
        value=self.headers.get('Authorization','').encode()
        return hmac.compare_digest(value,('Bearer '+self.server.token).encode())

    def do_GET(self):
        if self.path=='/health':
            return self.reply(200,{'ok':True,'service':'minipc-hub'})
        if self.client_address[0] not in ('127.0.0.1','::1') and not self.authenticated():
            return self.reply(401,{'error':'unauthorized'})
        result=STATE.payload()
        if self.path=='/control/display':
            return self.reply(200,{'main_pc':{'online':result['display_policy']['online']},**result['display_policy']})
        if self.path=='/status.json':
            return self.reply(200,result)
        if self.path=='/checks':
            return self.reply(200,result['service_health'])
        self.reply(404,{'error':'not-found'})

    def do_POST(self):
        if self.path!='/api/v1/main-pc':
            return self.reply(404,{'error':'not-found'})
        if self.client_address[0] not in ('127.0.0.1','192.168.0.2','192.168.0.3'):
            return self.reply(403,{'error':'source-not-allowed'})
        if self.headers.get('Origin') or not self.authenticated():
            return self.reply(401,{'error':'unauthorized'})
        try:
            length=int(self.headers.get('Content-Length','0'))
            if length<=0 or length>MAX_BODY or self.headers.get('Transfer-Encoding'):
                return self.reply(413,{'error':'body-size'})
            data=self.rfile.read(length)
            if len(data)!=length: raise ValueError()
            STATE.accept_pc(json.loads(data),self.server.normalize)
        except (ValueError,TypeError,KeyError):
            return self.reply(400,{'error':'invalid-payload'})
        self.reply(200,{'ok':True})

    def setup(self):
        super().setup()
        self.connection.settimeout(5)

    def log_message(self,*args):
        return


def main():
    logging.basicConfig(level=logging.INFO,format='%(asctime)s %(message)s')
    STATE_DIR.mkdir(mode=0o700,parents=True,exist_ok=True)
    sys.path.insert(0,str(ROOT.parent/'server-status'))
    from status_dashboard import normalize_main_pc_payload
    token=(ROOT/'secrets/main-pc-token').read_text().strip()
    for work in (source_loop,room_loop,checks_loop,mini_loop):
        threading.Thread(target=work,daemon=True).start()
    servers=[]
    for host in ['127.0.0.1','192.168.0.5']:
        server=ThreadingHTTPServer((host,8088),Handler)
        server.token=token
        server.normalize=normalize_main_pc_payload
        servers.append(server)
    threading.Thread(target=servers[0].serve_forever,daemon=True).start()
    servers[1].serve_forever()


if __name__=='__main__':
    main()
