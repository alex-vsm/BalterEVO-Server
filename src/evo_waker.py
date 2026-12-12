import socket, select, struct, threading, time, hashlib, re, os

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def load_env(path):
    try:
        with open(path, encoding="utf-8-sig", errors="replace") as f:
            lines = f.read().splitlines()
    except OSError:
        return
    for raw in lines:
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[7:].lstrip()
        key, sep, val = line.partition("=")
        key = key.strip()
        if not sep or not key:
            continue
        val = val.strip()
        q = val[:1]
        if q in ("'", '"') and q in val[1:]:
            val = val[1:val.index(q, 1)]
        else:
            val = re.split(r"\s+#", val, maxsplit=1)[0].rstrip()
        os.environ.setdefault(key, val)


load_env(os.path.join(ROOT, "evo.env"))

HOST = os.environ.get("EVO_HOST", "192.168.1.10")
PORT = int(os.environ.get("EVO_PORT", "5801"))
USER = os.environ.get("EVO_USER", "admin")
PIN  = os.environ.get("EVO_PIN", "")
SESSION_SEC = int(os.environ.get("EVO_SESSION_SEC", "18"))
LOG_MAX  = int(os.environ.get("EVO_LOG_MAX_KB", "1024")) * 1024
LOG_KEEP = int(os.environ.get("EVO_LOG_KEEP", "3"))
LOGFILE = os.path.join(ROOT, "logs", "evo_waker.log")

MAGIC     = b"\xee\xee\xff\xff"
MAX_FRAME = 4_000_000
RECV_SIZE = 262144
TOKEN_RE  = re.compile(rb"LTE[A-Za-z0-9+/]+=*")

STATE = {"woke": False}

CONSULT   = bytes.fromhex("eeeeffff700000000101000000000000000000000101020103010102000000000000000000000000000000000400000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000")
LOGIN_TPL = bytearray.fromhex("eeeeffff3102000005010000000000000000000061646d696e0000000000000000000000000000000000000000000000000000003037343830356435396230396465386166623165363139313863306335353462000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000001000000050000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000004730303238")
KEEPALIVE = bytes.fromhex("eeeeffff340000000100000000000000000000003030303030303030303030303030303030303030303030303030303030303030")
REALPLAY  = bytearray.fromhex("eeeeffff240000002102000000000000000000000300375800000100010097b200000000")
F2302     = bytearray.fromhex("eeeeffff240000002302000000007b580000000003003758040097190100000001000000")
F010A     = [bytes.fromhex(x) for x in [
    "eeeeffff1d000000010a00000100129700000000fa0700000100000000",
    "eeeeffff3c000000010a00000000296300000000a0070000200000000000000000000000000000000000000000000000000000000000000000000000",
    "eeeeffff1d000000010a000000008a5e00000000000800000100000000",
    "eeeeffff1d000000010a00000000a0e100000000f80700000100000000"]]


class RotatingLog:
    def __init__(self, path, max_bytes=LOG_MAX, keep=LOG_KEEP):
        self.path = path
        self.max_bytes = max_bytes
        self.keep = keep
        self.lock = threading.Lock()

    def __call__(self, msg):
        line = "%s %s" % (time.strftime("%Y-%m-%d %H:%M:%S"), msg)
        try:
            print(line, flush=True)
        except Exception:
            pass
        with self.lock:
            try:
                os.makedirs(os.path.dirname(self.path), exist_ok=True)
                if self.max_bytes > 0 and os.path.exists(self.path) \
                        and os.path.getsize(self.path) >= self.max_bytes:
                    self._rotate()
                with open(self.path, "a", encoding="utf-8") as f:
                    f.write(line + "\n")
            except Exception:
                pass

    def _rotate(self):
        try:
            if self.keep < 1:
                os.remove(self.path)
                return
            for i in range(self.keep - 1, 0, -1):
                src = "%s.%d" % (self.path, i)
                if os.path.exists(src):
                    os.replace(src, "%s.%d" % (self.path, i + 1))
            os.replace(self.path, self.path + ".1")
        except OSError:
            pass


log = RotatingLog(LOGFILE)


def md5h(s): return hashlib.md5(s.encode() if isinstance(s, str) else s).hexdigest()
def md5r(s): return hashlib.md5(s.encode() if isinstance(s, str) else s).digest()

def sofia(pw):
    m = md5r(pw); o = ""
    for i in range(0, 16, 2):
        n = (m[i] + m[i + 1]) % 62
        o += chr(48 + n) if n < 10 else chr(55 + n) if n < 36 else chr(61 + n)
    return o

def recv_frame(sock):
    hdr = b""
    while len(hdr) < 8:
        c = sock.recv(8 - len(hdr))
        if not c: return None
        hdr += c
    if hdr[:4] != MAGIC: return None
    tl = struct.unpack("<I", hdr[4:8])[0]
    body = b""
    while len(body) < tl - 8:
        c = sock.recv(min(65535, tl - 8 - len(body)))
        if not c: return None
        body += c
    return hdr + body


class FrameBuffer:
    def __init__(self):
        self.buf = bytearray()

    def feed(self, data):
        b = self.buf
        b += data
        frames = []
        while len(b) >= 8:
            if b[:4] != MAGIC:
                i = b.find(MAGIC)
                if i < 0:
                    del b[:len(b) - 3]
                    break
                del b[:i]
                if len(b) < 8:
                    break
            tl = struct.unpack_from("<I", b, 4)[0]
            if tl < 10 or tl > MAX_FRAME:
                del b[:1]
                continue
            if len(b) < tl:
                break
            frames.append(bytes(b[:tl]))
            del b[:tl]
        return frames


def extract_sid(login_resp):
    mk = b"\x01\x00\x00\x00\x05\x00\x00\x00\x03\x00"
    i = login_resp.find(mk)
    if i >= 0 and i + 12 <= len(login_resp):
        return login_resp[i + 10:i + 12]
    return login_resp[318:320]

def send_wake_seq(c1, sid):
    c1.sendall(KEEPALIVE)
    f = bytearray(F2302); f[22:24] = sid; c1.sendall(bytes(f))
    for fr in F010A: c1.sendall(fr)

def connect(timeout=6):
    return socket.create_connection((HOST, PORT), timeout=timeout)

def login(c):
    c.sendall(CONSULT)
    r = recv_frame(c)
    if not r: raise IOError("keine Consult-Antwort")
    m = TOKEN_RE.search(r)
    if not m: raise IOError("kein Token in Consult-Antwort")
    h = md5h(m.group().decode() + ":" + sofia(PIN)).encode()
    lg = bytearray(LOGIN_TPL); lg[52:84] = h
    c.sendall(bytes(lg))
    lr = recv_frame(c)
    if not lr or lr[52:84] != h:
        raise IOError("Login abgelehnt (falsche PIN?)")
    return extract_sid(lr)

def _close_all(socks):
    for c in socks:
        if c is None: continue
        try: c.close()
        except Exception: pass

def open_session():
    c1 = connect()
    c2 = None
    try:
        sid = login(c1)
        send_wake_seq(c1, sid)
        c1.settimeout(0.5)
        try:
            for _ in range(8): recv_frame(c1)
        except Exception: pass
        c2 = connect()
        rp = bytearray(REALPLAY); rp[22:24] = sid
        c2.sendall(bytes(rp))
    except Exception:
        _close_all((c1, c2))
        raise
    c1.settimeout(0.05); c2.settimeout(0.05)
    return {"c1": c1, "c2": c2, "sid": sid, "born": time.time()}

def _close(s):
    _close_all((s["c1"], s["c2"]))

def run_session(s, deadline, on_event=None, keep_going=None):
    c1, c2 = s["c1"], s["c2"]
    fb = FrameBuffer() if on_event else None
    last_ka = 0.0
    try:
        while True:
            now = time.time()
            if now >= deadline or (keep_going is not None and not keep_going()):
                return
            if now - last_ka >= 5:
                last_ka = now
                c1.sendall(KEEPALIVE); c2.sendall(KEEPALIVE)
            ready, _, _ = select.select((c1, c2), (), (), min(0.25, deadline - now))
            for c in ready:
                try:
                    d = c.recv(RECV_SIZE)
                except socket.timeout:
                    continue
                if not d: raise IOError("Gegenstelle hat geschlossen")
                if fb is not None and c is c1:
                    for fr in fb.feed(d):
                        on_event(fr)
            if ready:
                time.sleep(0.01)
    finally:
        _close(s)

def one_session(deadline, on_event=None, keep_going=None):
    s = open_session()
    if not STATE["woke"]:
        log("Sensor geweckt"); STATE["woke"] = True
    run_session(s, deadline, on_event, keep_going)


if __name__ == "__main__":
    if not PIN:
        raise SystemExit("EVO_PIN (und EVO_HOST) zuerst setzen, z.B. in evo.env")
    log("Standalone-Dauerwecken  %s:%d  user=%s" % (HOST, PORT, USER))
    while True:
        try:
            one_session(time.time() + SESSION_SEC)
        except KeyboardInterrupt:
            break
        except Exception as e:
            STATE["woke"] = False
            log("Fehler: %s" % e); time.sleep(3)
