"""Boots in a window, quits with a save, resumes, saves again from the resumed guest, resumes again.
Captures only the simulator's own window (needs out/winid)."""
from simlib import *

def win(*a): return subprocess.Popen(['out/bloodsim', 'vm', *a], stdin=subprocess.PIPE, stderr=open('out/err.log', 'ab'))
def cap(n):
    i = subprocess.run(['out/winid'], capture_output=True, text=True).stdout.split()
    if i: subprocess.run(['screencapture', '-x', '-o', '-l', i[0], f'out/{n}.png'])
    else: print('no window')
def quit(p):
    t = time.time(); p.stdin.write(b'quit\n'); p.stdin.flush()
    print('quit rc', p.wait(20), round(time.time() - t, 2), 's')
    subprocess.run(['adb', 'disconnect', '127.0.0.1:5601'], capture_output=True)

open('out/err.log', 'w').close()
t = time.time(); p = win('--cold'); up(t)
while sh('getprop sys.boot_completed') != '1': time.sleep(.05)
print('boot', round(time.time() - t, 2)); time.sleep(3)
sh('settings put global bluetooth_on 0'); time.sleep(1); cap('w1'); quit(p)
t = time.time(); p = win(); print('resume adb', up(t))
sh('am start -W -n com.android.settings/.Settings'); time.sleep(1); cap('w2'); quit(p)
t = time.time(); p = win(); print('resume of a resumed save', up(t)); time.sleep(.5); cap('w3')
print(sh('dumpsys window | grep mCurrentFocus')); p.kill(); p.wait()
print(open('out/err.log').read())
