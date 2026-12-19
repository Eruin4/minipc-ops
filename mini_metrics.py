"""Small Linux host sampler for the miniPC panel."""
import os
from pathlib import Path
import socket
import time


def cpu_percent(previous, current):
    if previous is None:
        return None
    total, idle = current[0]-previous[0], current[1]-previous[1]
    if total <= 0 or idle < 0 or idle > total:
        return None
    return round(100*(total-idle)/total,1)


def network_rates(previous, current, elapsed):
    if previous is None or elapsed <= 0:
        return None
    received, transmitted = current[0]-previous[0], current[1]-previous[1]
    if received < 0 or transmitted < 0:
        return None
    return {'received_bps':round(received/elapsed,1),
            'transmitted_bps':round(transmitted/elapsed,1)}


class MiniMetrics:
    def __init__(self):
        self.cpu_previous = None
        self.network_previous = None
        self.network_at = None

    def sample(self):
        now=time.monotonic()
        ticks=[int(value) for value in Path('/proc/stat').read_text().splitlines()[0].split()[1:9]]
        current=(sum(ticks),ticks[3]+ticks[4])
        cpu=cpu_percent(self.cpu_previous,current)
        self.cpu_previous=current
        memory={}
        for line in Path('/proc/meminfo').read_text().splitlines():
            name,value=line.split(':',1)
            memory[name]=int(value.split()[0])*1024
        total=memory['MemTotal']
        available=memory.get('MemAvailable',memory['MemFree'])
        used=max(0,min(total,total-available))
        temperatures=[]
        for hwmon in Path('/sys/class/hwmon').glob('hwmon*'):
            try:
                if (hwmon/'name').read_text().strip()!='coretemp': continue
                for sensor in hwmon.glob('temp*_input'):
                    label=sensor.with_name(sensor.name.replace('_input','_label'))
                    if label.exists() and 'Package' in label.read_text():
                        value=int(sensor.read_text())/1000
                        if 0<=value<=150: temperatures.append(value)
            except (OSError,ValueError):
                continue
        network=None
        try:
            path=Path('/sys/class/net/enp2s0/statistics')
            current_network=(int((path/'rx_bytes').read_text()),int((path/'tx_bytes').read_text()))
            network=network_rates(self.network_previous,current_network,now-self.network_at if self.network_at is not None else 0)
            self.network_previous=current_network
            self.network_at=now
        except (OSError,ValueError):
            self.network_previous=None
            self.network_at=None
        disk=os.statvfs('/')
        disk_total=disk.f_blocks*disk.f_frsize
        disk_used=disk_total-disk.f_bavail*disk.f_frsize
        return {'machine':socket.gethostname(),'cpu_percent':cpu,
                'cpu_temp_celsius':max(temperatures) if temperatures else None,
                'memory':{'total_bytes':total,'used_bytes':used,'percent':round(used*100/total,1)},
                'disk':{'total_bytes':disk_total,'used_bytes':disk_used,
                        'percent':round(disk_used*100/disk_total,1) if disk_total else None},
                'network':network,'uptime_seconds':float(Path('/proc/uptime').read_text().split()[0]),
                'online':True}
