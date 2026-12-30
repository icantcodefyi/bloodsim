"""Runs the same measurements against the stock Android emulator or bloodsim.

usage: python3 tools/bench.py stock AVD_NAME
       python3 tools/bench.py blood IMAGE_DIR

Both run the same system image, headless, with 4 cores, 4 GiB and the host GPU. Nothing else heavy
should be running. WARNING: "stock" wipes the AVD and overwrites its quick-boot snapshot; give it one
made for this. "blood" builds a scratch VM in out/bench-vm. Results go to out/bench-NAME.json.
"""
import http.server, json, os, re, shutil, signal, statistics, subprocess, sys, threading, time

NAME, TARGET = sys.argv[1], sys.argv[2]
BLOOD = NAME == 'blood'
VM = 'out/bench-vm'
SDK = os.environ.get('ANDROID_HOME', os.path.expanduser('~/Library/Android/sdk'))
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
    """One launch. `how` is first (blank user data), cold (full boot) or restore (snapshot)."""

    def __init__(self, how):
        self.log = open(f'out/bench-{NAME}.log', 'ab')
        self.t0 = time.time()
        if BLOOD:
            if how == 'first':
                shutil.rmtree(VM, ignore_errors=True)
                subprocess.run(['./setup.sh', VM, TARGET], check=True, stdout=self.log)
            args = ['out/bloodsim', VM, '--headless'] + ([] if how == 'restore' else ['--cold'])
        else:
            args = [f'{SDK}/emulator/emulator', '-avd', TARGET, '-port', '5580', '-no-window', '-no-audio',
                    '-no-boot-anim', '-no-snapshot-save']
            args += {'first': ['-wipe-data'], 'cold': ['-no-snapshot-load'], 'restore': []}[how]
        Machine.live = self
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

    def snapshot(self):
        t = time.time()
        if BLOOD:
            n = open(f'out/bench-{NAME}.log').read().count('saved in')
            self.p.stdin.write(b'save\n')
            self.p.stdin.flush()
            while open(f'out/bench-{NAME}.log').read().count('saved in') == n:
                time.sleep(0.01)
        else:
            out = quiet(ADB + ['emu', 'avd', 'snapshot', 'save', 'default_boot'], 120)
            assert out.endswith('OK'), out
        return time.time() - t

    def stop(self):
        # Clean exits, so the stock emulator's disk images stay consistent.
        sh('sync', 20)
        if BLOOD:
            self.p.stdin.write(b'stop\n')
            self.p.stdin.flush()
        else:
            quiet(ADB + ['emu', 'kill'])
        try:
            self.p.wait(30)
        except subprocess.TimeoutExpired:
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
MB = 1 << 20


def serve(blob):
    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.end_headers()
            self.wfile.write(blob)

        def log_message(self, *a):
            pass
    web = http.server.ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    threading.Thread(target=web.serve_forever, daemon=True).start()
    return web.server_port


def boots():
    first = []
    for i in range(3):
        m = Machine('first')
        first.append(m.until(BOOTED, '1'))
        # Android saves its first-run settings, such as the Wi-Fi network, about 20 s in.
        time.sleep(40 if i == 2 else 3)
        m.stop()
    record('first_boot_s', first)
    cold = []
    for i in range(6):
        m = Machine('cold')
        cold.append(m.until(BOOTED, '1'))
        if i < 5:
            time.sleep(3)
            m.stop()
    record('cold_boot_s', cold)
    return m


def running(m):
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
    blob = os.urandom(200 * MB)
    with open('out/push.bin', 'wb') as h:
        h.write(blob)
    push = []
    for _ in range(5):
        t = time.time()
        subprocess.run(ADB + ['push', '-Z', 'out/push.bin', f], capture_output=True, check=True)
        push.append(time.time() - t)
    record('adb_push_200m_s', push)
    sh(f'rm {f}')

    joined = time.time() + 60
    while 'Wifi is connected' not in sh('cmd wifi status'):
        assert time.time() < joined, 'the guest has no network'
        time.sleep(0.5)
    port = serve(blob[:64 * MB])
    get = f"printf 'GET / HTTP/1.0\\r\\n\\r\\n' | nc 10.0.2.2 {port} | wc -c"
    got = sh(get)
    assert int(got) > 64 * MB, got
    record('download_64m_s', [guest_seconds(get + ' >/dev/null') for _ in range(5)])

    launch = []
    for _ in range(10):
        sh('am force-stop com.android.settings; sleep 1')
        out = sh('am start -W -n com.android.settings/.Settings')
        launch.append(float(re.search(r'TotalTime: (\d+)', out)[1]))
        sh('input keyevent HOME; sleep 1')
    record('settings_cold_launch_ms', launch)

    frames = {'scroll_frames': [], 'scroll_janky': [], 'scroll_p50_ms': [], 'scroll_p90_ms': [], 'scroll_p99_ms': []}
    pats = (r'Total frames rendered: (\d+)', r'Janky frames: (\d+)', r'50th percentile: (\d+)ms',
            r'90th percentile: (\d+)ms', r'99th percentile: (\d+)ms')
    for _ in range(3):
        sh('am start -W -n com.android.settings/.Settings; sleep 2; dumpsys gfxinfo com.android.settings reset')
        for _ in range(5):
            sh('input swipe 540 1800 540 600 200; input swipe 540 600 540 1800 200')
        info = sh('dumpsys gfxinfo com.android.settings')
        for key, pat in zip(frames, pats):
            frames[key].append(float(re.search(pat, info)[1]))
    for key in frames:
        record(key, frames[key])
    sh('input keyevent HOME')

    time.sleep(20)
    pids = m.pids()
    idle = []
    for _ in range(3):
        a = cpu_seconds(pids)
        time.sleep(10)
        idle.append((cpu_seconds(pids) - a) / 10 * 100)
    record('idle_cpu_percent', idle)
    record('footprint_mb', [footprint_mb(pids)])
    record('snapshot_save_s', [m.snapshot()])
    m.stop()


def restores():
    usable, app = [], []
    for _ in range(10):
        m = Machine('restore')
        usable.append(m.until(BOOTED, '1'))
        out = sh('am start -W -n com.android.settings/.Settings')
        assert 'Status: ok' in out, out
        app.append(time.time() - m.t0)
        assert int(float(sh('cat /proc/uptime').split()[0])) > 60, 'this was a full boot, not a restore'
        m.stop()
    record('restore_to_shell_s', usable)
    record('restore_to_app_s', app)


try:
    running(boots())
    restores()
finally:
    if Machine.live.p.poll() is None:
        os.killpg(os.getpgid(Machine.live.p.pid), signal.SIGKILL)
    json.dump(results, open(f'out/bench-{NAME}.json', 'w'), indent=1)
