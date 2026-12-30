from simlib import *
r=[]
open('out/err.log','w').close()
for i in range(5):
    subprocess.run(['adb','disconnect','127.0.0.1:5601'],capture_output=True)
    t=time.time();p=go();r.append(up(t))
    if i==4: p.stdin.write(b'stats\n');p.stdin.flush();time.sleep(.3)
    p.kill();p.wait()
print('cold boot to adb shell:',r);print(open('out/err.log').read()[-300:])
