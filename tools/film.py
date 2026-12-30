"""Fills the launch film with the benchmark's medians and installs it in a Bloodshot checkout.

usage: python3 tools/film.py BLOODSHOT_DIR [TOUR.mp4]
TOUR.mp4 is a screen recording from tools/tour.py. Then, in the Bloodshot directory:
./scripts/bloodshot render bloodsim target/bloodsim.mp4
"""
import json, os, shutil, statistics, subprocess, sys

root = sys.argv[1]
stock, blood = (json.load(open(f'bench/{n}.json')) for n in ('stock', 'blood'))
s = lambda k: statistics.median(stock[k])
b = lambda k: statistics.median(blood[k])
def times(k):
    r = s(k) / b(k)
    return f'{r:.0f}' if r >= 10 else f'{r:.1f}'
text = open('film/bloodsim.blood').read()
text = text.replace('// FIGURES\n', f"""priv const STOCK_RESUME: f32 = {s('restore_to_shell_s'):.4f}
priv const BLOOD_RESUME: f32 = {b('restore_to_shell_s'):.4f}
priv const STOCK_BOOT: f32 = {s('cold_boot_s'):.4f}
priv const BLOOD_BOOT: f32 = {b('cold_boot_s'):.4f}
""")
text = text.replace('${RESUME_TIMES}', times('restore_to_shell_s') + '×').replace('${BOOT_TIMES}', times('cold_boot_s') + '×')
rows = [('FIRST BOOT EVER', 'first_boot_s', lambda v: f'{v:.1f} S'), ('SAVE A SNAPSHOT', 'snapshot_save_s', lambda v: f'{v:.2f} S'),
        ('IDLE CPU, OF ONE CORE', 'idle_cpu_percent', lambda v: f'{v:.1f} %'), ('MEMORY ON THE MAC', 'footprint_mb', lambda v: f'{v / 1024:.1f} GB')]
for i, (name, key, fmt) in enumerate(rows, 1):
    text = text.replace(f'ROW_{i},', f'Row {{ name: "{name}", stock: {s(key):.4f}, blood: {b(key):.4f}, stock_label: "{fmt(s(key))}", '
                        f'blood_label: "{fmt(b(key))}", times: "{times(key)}" }},')
grid = [('FASTER RESUME', 'restore_to_shell_s'), ('FASTER BOOT', 'cold_boot_s'), ('FASTER DOWNLOADS', 'download_64m_s'), ('LESS IDLE CPU', 'idle_cpu_percent')]
for i, (name, key) in enumerate(grid, 1):
    text = text.replace(f'GRID_{i}', f'("{times(key)}", "{name}")')
open(f'{root}/src/examples/flagship/bloodsim.blood', 'w').write(text)
subprocess.run([sys.executable, 'film/silk.py', f'{root}/target/bs_silk.png'], check=True)
if len(sys.argv) > 2:
    for name, start, length in (('bs_app', 1.6, 4.6), ('bs_qs', 8.52, 1.0)):
        shutil.rmtree(f'{root}/target/{name}', ignore_errors=True); os.makedirs(f'{root}/target/{name}')
        subprocess.run(['ffmpeg', '-v', 'error', '-y', '-ss', str(start), '-t', str(length), '-i', sys.argv[2], '-vf',
                        'fps=60,scale=900:2000:flags=lanczos', '-start_number', '0', f'{root}/target/{name}/%06d.png'], check=True)
