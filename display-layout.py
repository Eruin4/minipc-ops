#!/usr/bin/python3
"""Apply the portrait monitor layout when an HDMI cable appears."""
import os
import subprocess
import time

previous=None
while True:
    try:
        p=subprocess.run(['xrandr','--query'],capture_output=True,text=True,timeout=3)
        lines=p.stdout.splitlines()
        current=None
        modes=[]
        for line in lines:
            if line and not line[0].isspace():
                parts=line.split()
                if len(parts)>1 and parts[1]=='connected':
                    if current: break
                    current=parts[0]
                elif current: break
            elif current and line.strip(): modes.append(line.split()[0])
        signature=(current,tuple(modes))
        if current and signature!=previous:
            command=['xrandr','--output',current,'--primary','--rotate','left','--pos','0x0']
            command+=['--mode','1920x1200'] if '1920x1200' in modes else ['--auto']
            result=subprocess.run(command,capture_output=True,text=True,timeout=5)
            if result.returncode==0:
                previous=signature
                subprocess.run(['xset','s','off'],capture_output=True,timeout=3)
                subprocess.run(['xset','+dpms'],capture_output=True,timeout=3)
                subprocess.run(['xset','dpms','0','0','0'],capture_output=True,timeout=3)
                print('Portrait monitor configured:',current,flush=True)
        if not current: previous=None
    except (OSError,subprocess.TimeoutExpired):
        pass
    time.sleep(3)
