"""Boots bloodsim and reports when the framework is up, with a screenshot in out/shot.png."""
import sys
from simlib import *
open('out/err.log', 'w').close()
t = time.time()
p = go(*sys.argv[1:])
print('adb shell', up(t))
booted = None
while time.time() - t < 30 and p.poll() is None:
    if sh('getprop sys.boot_completed', 3) == '1':
        booted = round(time.time() - t, 2)
        break
    if time.time() - t > 12 and sh('getprop init.svc.surfaceflinger', 3) == 'restarting':
        print('surfaceflinger is crash-looping'); break
    time.sleep(.05)
print('boot_completed', booted, 'exit', p.poll())
time.sleep(4)
if p.poll() is None:
    p.stdin.write(b'shot out/shot.rgba\nstats\n'); p.stdin.flush(); time.sleep(1.5)
    print(sh('getprop | grep -E "init.svc\\." | grep restarting'))
    print(sh('logcat -d -b crash | grep -E "Cmdline|Abort|signal|FATAL|Exception" | sort | uniq -c | sort -rn | cut -c1-220 | head -20', 15))
    try:
        from subprocess import run
        d = open('out/shot.rgba', 'rb'); w, h = d.readline().split()
        run(['ffmpeg', '-v', 'error', '-y', '-f', 'rawvideo', '-pix_fmt', 'rgba', '-s', f'{int(w)}x{int(h)}', '-i', '-', 'out/shot.png'], input=d.read(), check=True)
        print('shot', w, h)
    except Exception as e:
        print('no shot:', e)
p.kill(); p.wait()
print(open('out/err.log').read()[-3000:])
