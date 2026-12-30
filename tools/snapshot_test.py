from simlib import *
open('out/err.log','w').close(); open('out/console.log','w').close()
t=time.time(); p=go(); print('cold adb',up(t))
print(sh('echo hi > /data/local/tmp/mark; setsid sleep 9999 >/dev/null 2>&1 </dev/null & sleep 0.2; pgrep -f "sleep 9999"; cat /proc/uptime; cat /proc/sys/kernel/random/boot_id'))
p.stdin.write(b'stats\n');p.stdin.flush();time.sleep(.2)
p.stdin.write(b'save\n');p.stdin.flush()
for _ in range(200):
    if 'saved in' in open('out/err.log').read() or 'cannot' in open('out/err.log').read(): break
    time.sleep(.1)
print('after save still alive:',sh('cat /proc/uptime'))
p.kill();p.wait();subprocess.run(['adb','disconnect','127.0.0.1:5601'],capture_output=True)
for k in range(3):
    t=time.time(); p=go('restore'); print('restore->adb',up(t,12),'exit',p.poll())
    print(sh('cat /proc/uptime; cat /proc/sys/kernel/random/boot_id; pgrep -f "sleep 9999"; cat /data/local/tmp/mark'))
    p.kill();p.wait();subprocess.run(['adb','disconnect','127.0.0.1:5601'],capture_output=True)
print(open('out/err.log').read())
