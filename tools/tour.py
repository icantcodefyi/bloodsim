"""Records the phone footage for the launch film: Settings, scrolling, quick settings.

usage: python3 tools/tour.py VM_DIR OUT.mp4
Boots VM_DIR headless in bloodsim, gives it a dark red theme and a clean status bar, and
records with Android's own screenrecord. VM_DIR keeps the theme.
"""
import sys
from simlib import *

vm, out = sys.argv[1], sys.argv[2]
start = time.time()
p = subprocess.Popen(['out/bloodsim', vm, '--cold', '--headless'], stdin=subprocess.PIPE, stderr=subprocess.DEVNULL)
try:
    up(start)
    while sh('getprop sys.boot_completed') != '1': time.sleep(.2)
    sh("""settings put secure theme_customization_overlay_packages '{"android.theme.customization.system_palette":"D01020","android.theme.customization.accent_color":"D01020","android.theme.customization.color_source":"preset","android.theme.customization.theme_style":"VIBRANT"}'""")
    sh('settings put global sysui_demo_allowed 1; cmd uimode night yes')
    for c in ('enter', 'clock -e hhmm 1000', 'battery -e level 100 -e plugged false',
              'network -e wifi show -e level 4 -e fully true', 'notifications -e visible false'):
        sh('am broadcast -a com.android.systemui.demo -e command ' + c)
    time.sleep(10)
    sh('am start -W -n com.android.settings/.Settings'); time.sleep(3)
    sh('input keyevent HOME'); time.sleep(2)

    def swipe(y0, y1, ms):
        p.stdin.write(f'swipe 16383 {y0 * 32767 // 2400} 16383 {y1 * 32767 // 2400} {ms}\n'.encode()); p.stdin.flush()
    settings = lambda: subprocess.Popen(A + ['shell', 'am start -n com.android.settings/.Settings'], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    steps = [(.6, settings), (1.9, (1800, 700, 260)), (2.9, (1800, 600, 240)), (3.9, (700, 1900, 240)),
             (4.8, (700, 1900, 240)), (6.0, (4, 1500, 280)), (7.2, (300, 1700, 280))]
    rec = subprocess.Popen(A + ['shell', 'screenrecord --time-limit 10 --bit-rate 40000000 /data/local/tmp/tour.mp4'])
    time.sleep(1.2); begin = time.time()
    for at, step in steps:
        time.sleep(max(0, at - (time.time() - begin)))
        step() if callable(step) else swipe(*step)
    rec.wait()
    subprocess.run(A + ['pull', '/data/local/tmp/tour.mp4', out], check=True, capture_output=True)
finally:
    p.kill()
