"""Takes the pictures used by the README and the film. usage: python3 tools/captures.py VM_DIR WINID_TOOL"""
import sys
from simlib import *

def cap(name):
    i = subprocess.run([sys.argv[2]], capture_output=True, text=True).stdout.split()
    subprocess.run(['screencapture', '-x', '-o', '-l', i[0], f'film/{name}.png'], check=True)

subprocess.run(['adb', 'disconnect', '127.0.0.1:5601'], capture_output=True)
t = time.time(); p = subprocess.Popen(['out/bloodsim', sys.argv[1], '--cold'], stdin=subprocess.PIPE, stderr=open('out/err.log', 'wb')); up(t)
while sh('getprop sys.boot_completed') != '1': time.sleep(.2)
time.sleep(12); cap('window-home')
subprocess.run(A + ['exec-out', 'screencap -p'], stdout=open('film/home.png', 'wb'))
sh('am start -W -n com.android.settings/.Settings'); time.sleep(2); cap('window-app')
p.kill()
