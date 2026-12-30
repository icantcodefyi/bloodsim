"""Writes the results table in README.md from bench/stock.json and bench/blood.json."""
import json, statistics

ROWS = [
    ('Restore a snapshot, until `adb shell` answers', 'restore_to_shell_s', 's', 2),
    ('Restore a snapshot, until Settings has been launched', 'restore_to_app_s', 's', 2),
    ('Full boot, until `sys.boot_completed`', 'cold_boot_s', 's', 2),
    ('First boot ever, on blank user data', 'first_boot_s', 's', 1),
    ('Save a snapshot', 'snapshot_save_s', 's', 2),
    ('`adb shell true`', 'adb_shell_ms', 'ms', 0),
    ('`adb push`, 200 MB', 'adb_push_200m_s', 's', 2),
    ('Launch Settings, cold', 'settings_cold_launch_ms', 'ms', 0),
    ('SHA-256 of 1 GB, one thread', 'cpu_1_thread_s', 's', 2),
    ('SHA-256 of 1 GB on each of four threads', 'cpu_4_threads_s', 's', 2),
    ('Start 500 processes', 'fork_exec_500_s', 's', 2),
    ('Write and sync 512 MB', 'disk_write_512m_s', 's', 2),
    ('Download 64 MB from the Mac', 'download_64m_s', 's', 2),
    ('Scrolling Settings, median frame', 'scroll_p50_ms', 'ms', 0),
    ('Scrolling Settings, 99th-percentile frame', 'scroll_p99_ms', 'ms', 0),
    ('Host CPU when idle (100% = one core)', 'idle_cpu_percent', '%', 1),
    ('Host memory', 'footprint_mb', 'MB', 0),
]
stock, blood = (json.load(open(f'bench/{n}.json')) for n in ('stock', 'blood'))
out = ['| | Stock emulator | bloodsim | bloodsim is |', '| --- | ---: | ---: | ---: |']
for label, key, unit, digits in ROWS:
    s, b = statistics.median(stock[key]), statistics.median(blood[key])
    word = 'less' if unit in ('%', 'MB') else 'faster'
    r = s / b if b else 0
    if 0.95 <= r <= 1.05 or (unit == 'ms' and abs(s - b) <= 1):  # frame times are whole milliseconds
        note = 'the same'
    elif r > 1:
        note = f'**{r:.1f}× {word}**'
    else:
        note = f'{1 / r:.1f}× {"more" if word == "less" else "slower"}'
    out.append(f'| {label} | {s:.{digits}f} {unit} | {b:.{digits}f} {unit} | {note} |')
text = open('README.md').read()
a, b = text.index('<!-- results -->'), text.index('<!-- /results -->')
open('README.md', 'w').write(text[:a] + '<!-- results -->\n' + '\n'.join(out) + '\n' + text[b:])
print('\n'.join(out))
