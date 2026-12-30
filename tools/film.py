"""Fills the launch film with the benchmark's medians and installs it in a Bloodshot checkout.

usage: python3 tools/film.py BLOODSHOT_DIR
Then, in that directory: ./scripts/bloodshot render bloodsim target/bloodsim.mp4
"""
import json, shutil, statistics, sys

root = sys.argv[1]
stock, blood = (json.load(open(f'bench/{n}.json')) for n in ('stock', 'blood'))
s = lambda k: statistics.median(stock[k])
b = lambda k: statistics.median(blood[k])
figures = f"""priv const STOCK_RESUME: f32 = {s('restore_to_shell_s'):.4f}
priv const BLOOD_RESUME: f32 = {b('restore_to_shell_s'):.4f}
priv const STOCK_BOOT: f32 = {s('cold_boot_s'):.4f}
priv const BLOOD_BOOT: f32 = {b('cold_boot_s'):.4f}
"""
text = open('film/bloodsim.blood').read().replace('// FIGURES\n', figures)
pairs = [('First boot ever', 'first_boot_s', lambda v: f'{v:.1f} s'),
         ('Idle CPU, of one core', 'idle_cpu_percent', lambda v: f'{v:.1f}%'),
         ('Memory on the Mac', 'footprint_mb', lambda v: f'{v / 1024:.1f} GB'),
         ('Download 64 MB', 'download_64m_s', lambda v: f'{v:.2f} s')]
for i, (name, key, fmt) in enumerate(pairs, 1):
    text = text.replace(f'PAIR_{i}', f'Pair {{ key: "p{i}", name: "{name}", y: {130 + 84 * (i - 1)}.0, stock: {s(key):.4f}, '
                        f'blood: {b(key):.4f}, stock_label: "{fmt(s(key))}", blood_label: "{fmt(b(key))}" }}')
open(f'{root}/src/examples/flagship/bloodsim.blood', 'w').write(text)
for name in ('home', 'window-home', 'window-app'):
    shutil.copy(f'film/{name}.png', f'{root}/target/bloodsim-{name}.png')
