import subprocess,time
A=['adb','-s','127.0.0.1:5601']
def sh(c,t=6):
    try: return subprocess.run(A+['shell',c],capture_output=True,text=True,timeout=t).stdout.strip()
    except subprocess.TimeoutExpired: return 'TIMEOUT'
def go(*x):
    x=[] if 'restore' in x else ['--cold']
    return subprocess.Popen(['out/bloodsim','vm','--headless',*x],stdin=subprocess.PIPE,stdout=open('out/console.log','ab'),stderr=open('out/err.log','ab'))
def up(t,lim=25):
    while time.time()-t<lim:
        try: subprocess.run(['adb','connect','127.0.0.1:5601'],capture_output=True,timeout=5)
        except subprocess.TimeoutExpired: continue
        if sh('echo ok',3)=='ok': return round(time.time()-t,3)
        subprocess.run(['adb','disconnect','127.0.0.1:5601'],capture_output=True)
