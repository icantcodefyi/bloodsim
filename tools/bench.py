"""Runs the same measurements against the stock Android emulator or bloodsim.

usage: python3 tools/bench.py stock|blood [RUNS]

Both boot the same system image with 4 cores and 4 GiB. Results go to out/bench-NAME.json.
"""
import json, os, re, signal, statistics, subprocess, sys, time

NAME = sys.argv[1]
RUNS = int(sys.argv[2]) if len(sys.argv) > 2 else 5
BLOOD = NAME == 'blood'
SERIAL = '127.0.0.1:5601' if BLOOD else 'emulator-5580'
ADB = ['adb', '-s', SERIAL]


def quiet(args, timeout=10):
    try:
        return subprocess.run(args, capture_output=True, text=True, timeout=timeout).stdout.strip()
    except subprocess.TimeoutExpired:
        return ''


def sh(cmd, timeout=60):
    return quiet(ADB + ['shell', cmd], timeout)


class Machine:
    def __init__(self, restore):
        self.log = open(f'out/bench-{NAME}.log', 'ab')
        if BLOOD:
            args = ['out/bloodsim', 'vm', '--headless'] + ([] if restore else ['--cold'])
        else:
            args = ['sh', '.avd/start-stock.sh'] + ([] if restore else ['-no-snapshot-load'])
            args += ['-no-snapshot-save']
        self.t0 = time.time()
        self.p = subprocess.Popen(args, stdin=subprocess.PIPE, stdout=self.log, stderr=self.log,
                                  start_new_session=True)

    def until(self, cmd, want, limit=180):
        """Seconds from launch until `cmd` prints `want` in the guest."""
        while time.time() - self.t0 < limit:
            if BLOOD:
                quiet(['adb', 'connect', SERIAL], 5)
            if sh(cmd, 5) == want:
                return time.time() - self.t0
            if self.p.poll() is not None:
                raise SystemExit(f'{NAME} exited with {self.p.returncode}')
            time.sleep(0.01)
        raise SystemExit(f'{NAME}: no {want!r} from {cmd!r} in {limit}s')

    def pids(self):
        out = quiet(['pgrep', '-g', str(os.getpgid(self.p.pid))])
        return [int(x) for x in out.split()]

    def stop(self):
        os.killpg(os.getpgid(self.p.pid), signal.SIGKILL)
        self.p.wait()
        if BLOOD:
            quiet(['adb', 'disconnect', SERIAL])
        time.sleep(2)


def footprint_mb(pids):
    """macOS "phys_footprint", the number Activity Monitor shows."""
    total = 0
    for pid in pids:
        m = re.search(r'Footprint: ([\d.]+) (KB|MB|GB)', quiet(['footprint', str(pid)], 30))
        if m:
            total += float(m[1]) * {'KB': 1 / 1024, 'MB': 1, 'GB': 1024}[m[2]]
    return total


def cpu_seconds(pids):
    total = 0
    for pid in pids:
        t = quiet(['ps', '-o', 'time=', '-p', str(pid)])
        if t:
            parts = [float(x) for x in t.split(':')]
            total += sum(x * 60 ** i for i, x in enumerate(reversed(parts)))
    return total


def guest_seconds(cmd):
    """Runs `cmd` in the guest and returns its own measurement of the wall time."""
    out = sh(f's=$EPOCHREALTIME; {cmd}; e=$EPOCHREALTIME; echo T $s $e', 300)
    a, b = out.splitlines()[-1].split()[1:]
    return float(b) - float(a)


results = {}


def record(key, values):
    results[key] = [round(v, 4) for v in values]
    print(f'{key:28} median {statistics.median(values):9.3f}   '
          f'min {min(values):9.3f}   max {max(values):9.3f}   n={len(values)}', flush=True)


BOOTED = 'getprop sys.boot_completed'


def main():
    boots = []
    for i in range(RUNS):
        m = Machine(False)
        boots.append(m.until(BOOTED, '1'))
        if i < RUNS - 1:
            m.stop()
    record('cold_boot_s', boots)

    time.sleep(30)
    lat = []
    for _ in range(50):
        t = time.time()
        sh('true')
        lat.append((time.time() - t) * 1000)
    record('adb_shell_ms', lat)

    record('cpu_1_thread_s', [guest_seconds('head -c 1000000000 /dev/zero | sha256sum >/dev/null') for _ in range(5)])
    four = 'for i in 1 2 3 4; do head -c 1000000000 /dev/zero | sha256sum >/dev/null & done; wait'
    record('cpu_4_threads_s', [guest_seconds(four) for _ in range(5)])
    record('fork_exec_500_s', [guest_seconds('i=0; while [ $i -lt 500 ]; do /system/bin/true; i=$((i+1)); done')
                               for _ in range(5)])
    f = '/data/local/tmp/bench.bin'
    record('disk_write_512m_s', [guest_seconds(f'dd if=/dev/zero of={f} bs=1m count=512 conv=fsync 2>/dev/null')
                                 for _ in range(5)])
    sh(f'rm {f}')
    blob = 'out/push.bin'
    if not os.path.exists(blob):
        with open(blob, 'wb') as h:
            h.write(os.urandom(200 << 20))
    push = []
    for _ in range(5):
        t = time.time()
        subprocess.run(ADB + ['push', '-Z', blob, f], capture_output=True, check=True)
        push.append(time.time() - t)
    record('adb_push_200m_s', push)
    sh(f'rm {f}')

    launch = []
    for _ in range(10):
        sh('am force-stop com.android.settings; sleep 1')
        out = sh('am start -W -n com.android.settings/.Settings')
        launch.append(float(re.search(r'TotalTime: (\d+)', out)[1]))
        sh('input keyevent HOME; sleep 1')
    record('settings_cold_launch_ms', launch)

    sh('am start -W -n com.android.settings/.Settings; sleep 2; dumpsys gfxinfo com.android.settings reset')
    for _ in range(10):
        sh('input swipe 540 1800 540 600 200; input swipe 540 600 540 1800 200')
    info = sh('dumpsys gfxinfo com.android.settings')
    for key, pat in (('scroll_frames', r'Total frames rendered: (\d+)'),
                     ('scroll_janky', r'Janky frames: (\d+)'),
                     ('scroll_p50_ms', r'50th percentile: (\d+)ms'),
                     ('scroll_p90_ms', r'90th percentile: (\d+)ms'),
                     ('scroll_p99_ms', r'99th percentile: (\d+)ms')):
        record(key, [float(re.search(pat, info)[1])])
    sh('input keyevent HOME')

    time.sleep(20)
    pids = m.pids()
    a = cpu_seconds(pids)
    time.sleep(20)
    record('idle_cpu_percent', [(cpu_seconds(pids) - a) / 20 * 100])
    record('footprint_mb', [footprint_mb(pids)])
    m.stop()

    # Both snapshots must already exist, saved after boot_completed with the home screen up.
    warm = []
    for _ in range(max(RUNS, 10)):
        m = Machine(True)
        warm.append(m.until(BOOTED, '1'))
        m.stop()
    record('restore_to_shell_s', warm)


try:
    main()
finally:
    json.dump(results, open(f'out/bench-{NAME}.json', 'w'), indent=1)
