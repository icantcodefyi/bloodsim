"""Snapshots a booted guest with an app on screen, restores it in a new process, and checks that
the picture survives and that the restored guest can still draw."""
from simlib import *
import sys

def log(): return open('out/err.log').read()
def cmd(p, line, done, limit=20):
    n = log().count(done); p.stdin.write(line.encode() + b'\n'); p.stdin.flush()
    end = time.time() + limit
    while time.time() < end and p.poll() is None and log().count(done) == n: time.sleep(.01)
    return log().count(done) > n
def shot(p, name):
    if not cmd(p, f'shot out/{name}.rgba', 'shot saved', 5): return None
    d = open(f'out/{name}.rgba', 'rb'); w, h = map(int, d.readline().split()); px = d.read()
    subprocess.run(['ffmpeg', '-v', 'error', '-y', '-f', 'rawvideo', '-pix_fmt', 'rgba', '-s', f'{w}x{h}', '-i', '-', f'out/{name}.png'], input=px)
    return px
def diff(a, b):
    if not a or not b: return None
    n = sum(a[i:i+3] != b[i:i+3] for i in range(0, len(a), 4 * 97)); return round(n / (len(a) / 388) * 100, 2)

open('out/err.log', 'w').close()
if 'reuse' not in sys.argv:
    t = time.time(); p = go(); up(t)
    while sh('getprop sys.boot_completed') != '1': time.sleep(.05)
    print('booted', round(time.time() - t, 2)); time.sleep(3)
    sh('settings put global bluetooth_on 0; am start -W -n com.android.settings/.Settings'); time.sleep(3)
    a = shot(p, 'snap-a'); boot = sh('cat /proc/sys/kernel/random/boot_id')
    print('crashes before save', sh('logcat -d -b crash | grep -E "Cmdline|Process:" | cut -c1-120')); print('saved', cmd(p, 'save', 'saved in', 40))
    sh('input swipe 540 1800 540 600 200'); time.sleep(1); print('original draws: changed %', diff(a, shot(p, 'snap-o')))
    p.kill(); p.wait(); subprocess.run(['adb', 'disconnect', '127.0.0.1:5601'], capture_output=True)
else:
    a = open('out/snap-a.rgba', 'rb').read().split(b'\n', 1)[1]; boot = None
for i in range(2):
    t = time.time(); p = go('restore'); print('restore -> adb', up(t, 10), 'exit', p.poll())
    if p.poll() is not None: break
    print('same boot', boot == sh('cat /proc/sys/kernel/random/boot_id'))
    b = shot(p, f'snap-b{i}'); print('picture differs by %', diff(a, b))
    sh('input swipe 540 1800 540 600 200'); time.sleep(1)
    print('focus', sh('dumpsys window | grep mCurrentFocus'), 'uptime', sh('cat /proc/uptime'))
    c = shot(p, f'snap-c{i}'); print('after a swipe %', diff(b, c))
    print(sh('am force-stop com.android.settings; am start -W -n com.android.settings/.Settings | grep -E "Status|TotalTime"', 15))
    print('crashes', sh('logcat -d -b crash -t 200 | grep -E "Cmdline|Abort|FATAL|Process:" | sort -k7 | uniq -c -f6 | cut -c1-170'))
    p.kill(); p.wait(); subprocess.run(['adb', 'disconnect', '127.0.0.1:5601'], capture_output=True)
print(log()[-2500:])
