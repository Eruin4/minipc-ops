#!/usr/bin/python3
import os
from pathlib import Path
import subprocess
import time
from PIL import ImageGrab,ImageStat

root=Path.home()/'project'
wm=subprocess.Popen(['openbox','--sm-disable'],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
app=subprocess.Popen([str(root/'rtk-hardware-monitor/hardware-dashboard')],stdout=subprocess.PIPE,stderr=subprocess.PIPE)
try:
    time.sleep(7)
    assert app.poll() is None,'Native dashboard exited'
    windows=subprocess.check_output(['xdotool','search','--name','Eruin Hardware Dashboard'],text=True).splitlines()
    assert windows
    geometry=subprocess.check_output(['xdotool','getwindowgeometry','--shell',windows[0]],text=True)
    assert 'WIDTH=1200' in geometry and 'HEIGHT=1920' in geometry,geometry
    screen=ImageGrab.grab(xdisplay=os.environ['DISPLAY'])
    assert screen.size==(1200,1920)
    assert max(ImageStat.Stat(screen).stddev)>10,'Screen is blank'
    evidence=root/'minipc-ops/evidence'; evidence.mkdir(exist_ok=True)
    screen.save(evidence/'live-before-cable.png')
    rss=[line.strip() for line in Path('/proc',str(app.pid),'status').read_text().splitlines() if line.startswith('VmRSS:')]
    print('LIVE_NATIVE_GUI_OK',screen.size,rss)
finally:
    app.terminate(); wm.terminate()
    try: app.wait(timeout=5)
    except subprocess.TimeoutExpired: app.kill(); app.wait()
    wm.wait(timeout=5)
