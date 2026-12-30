from simlib import *
t=time.time();p=go();print('adb',up(t));time.sleep(2)
print(sh('getevent -p | head -40'))
import threading
r={}
th=threading.Thread(target=lambda:r.update(o=sh('timeout 4 getevent -lt 2>&1 | grep -v add | head -30',8)));th.start();time.sleep(1)
p.stdin.write(b'tap 16000 8000\nkey 158\n');p.stdin.flush();th.join();print(r['o']);p.kill()
