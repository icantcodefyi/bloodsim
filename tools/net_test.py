"""Boots, waits for Wi-Fi to join, then checks DNS, TCP in both directions, the Mac's loopback and a restore."""
from simlib import *
import hashlib, http.server, os, threading

BLOB = os.urandom(64 << 20)
got = {}

class H(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200); self.send_header('Content-Length', str(len(BLOB))); self.end_headers(); self.wfile.write(BLOB)
    def log_message(self, *a): pass

def sink(s):
    while True:
        c, _ = s.accept(); h = hashlib.sha256(); n = 0; t = time.time()
        while b := c.recv(1 << 20): h.update(b); n += len(b)
        got['up'] = (h.hexdigest(), n, time.time() - t); c.sendall(b'done'); c.close()

import socket
web = http.server.ThreadingHTTPServer(('127.0.0.1', 0), H); threading.Thread(target=web.serve_forever, daemon=True).start()
s = socket.create_server(('127.0.0.1', 0)); threading.Thread(target=sink, args=(s,), daemon=True).start()
wp, sp = web.server_port, s.getsockname()[1]

def wait(cmd, ok, lim):
    t = time.time()
    while time.time() - t < lim:
        o = sh(cmd)
        if ok(o): return round(time.time() - t, 2)
        time.sleep(.2)
    return f'FAILED: {o[-600:]!r}'

def transfers():
    out = sh(f"s=$EPOCHREALTIME; printf 'GET / HTTP/1.0\\r\\n\\r\\n' | nc 10.0.2.2 {wp} | tail -c {len(BLOB)} | sha256sum; echo $s $EPOCHREALTIME", 40).split()
    dt = float(out[3]) - float(out[2])
    print('download', 'ok' if out[0] == hashlib.sha256(BLOB).hexdigest() else 'CORRUPT', round(len(BLOB) / dt / 1e6), 'MB/s')
    want = sh('head -c 67108864 /dev/zero | tr "\\0" x | sha256sum').split()[0]
    sh(f'head -c 67108864 /dev/zero | tr "\\0" x | nc 10.0.2.2 {sp}', 40)
    u = got.get('up'); print('upload', 'ok' if u and u[0] == want else f'CORRUPT {u}', u and round(u[1] / u[2] / 1e6), 'MB/s')

subprocess.run(['adb', 'disconnect', '127.0.0.1:5601'], capture_output=True)
t = time.time(); p = go(); up(t)
print('boot', wait('getprop sys.boot_completed', lambda o: o == '1', 40))
print('wifi joined after', wait('cmd wifi status', lambda o: 'Wifi is connected' in o, 40))
print('network validated after', wait('dumpsys connectivity | grep NetworkAgentInfo', lambda o: 'VALIDATED' in o, 30))
print(sh('ip -br -4 addr show wlan0; ip route; ping -c 2 10.0.2.2 | tail -2'))
print('dns', sh('ping -c 1 -W 1 example.com 2>&1 | head -1'))
print('refused port', sh('echo | nc -w 3 10.0.2.2 1; echo rc $?'))
transfers()
p.stdin.write(b'save\n'); p.stdin.flush(); time.sleep(4); p.kill(); p.wait()
subprocess.run(['adb', 'disconnect', '127.0.0.1:5601'], capture_output=True)
t = time.time(); p = go('restore'); print('restored', up(t))
print('wifi after restore', wait('cmd wifi status', lambda o: 'Wifi is connected' in o, 5))
transfers()
time.sleep(12); print('still joined', 'Wifi is connected' in sh('cmd wifi status'))
p.kill()
