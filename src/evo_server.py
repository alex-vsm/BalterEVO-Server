import os, ssl, time, json, socket, struct, base64, hashlib, secrets, threading, subprocess, re, urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from socketserver import ThreadingTCPServer, BaseRequestHandler
from urllib.parse import parse_qs, urlparse

import evo_waker as uw

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
WEB  = os.path.join(ROOT, "web")
SECRETS = os.path.join(ROOT, "secrets")
LOGS    = os.path.join(ROOT, "logs")
os.makedirs(SECRETS, exist_ok=True)
os.makedirs(LOGS, exist_ok=True)

HOST        = uw.HOST
PORT        = uw.PORT
USER        = uw.USER
PIN         = uw.PIN
MODE        = os.environ.get("EVO_MODE", "ondemand").lower()
BINDS       = [b.strip() for b in os.environ.get("EVO_BIND", "0.0.0.0").split(",") if b.strip()] or ["0.0.0.0"]
SNAP_HOST   = next((b for b in BINDS if b not in ("0.0.0.0", "::")), "127.0.0.1")
HTTPS_PORT  = int(os.environ.get("EVO_HTTPS_PORT", "8443"))
RTSP_PORT   = int(os.environ.get("EVO_RTSP_PORT", "8554"))
DOOR_FIELD  = int(os.environ.get("EVO_DOOR_FIELD", "1"))
SESSION_SEC = int(os.environ.get("EVO_SESSION_SEC", "18"))
GRACE       = int(os.environ.get("EVO_GRACE", "8"))
RTSP_IDLE   = int(os.environ.get("EVO_RTSP_IDLE", "20"))  # Stream-Leerlauf -> Zwangstrennung
RING_ENABLE = os.environ.get("EVO_RING", "1") != "0"
RING_WEBHOOK = os.environ.get("EVO_RING_WEBHOOK", "").strip()
RING_WH_CERT = os.environ.get("EVO_RING_WEBHOOK_CERT", "").strip()
RING_WH_KEY  = os.environ.get("EVO_RING_WEBHOOK_KEY", "").strip()
RING_WH_CA   = os.environ.get("EVO_RING_WEBHOOK_CA", "").strip()
RING_WH_INSECURE = os.environ.get("EVO_RING_WEBHOOK_INSECURE", "0") != "0"
FFMPEG      = os.environ.get("EVO_FFMPEG", "ffmpeg")
SNAP_FPS    = os.environ.get("EVO_SNAP_FPS", "1")   # Frames/s des passiven Mitschnitts
CERT        = os.environ.get("EVO_CERT", os.path.join(SECRETS, "cert.pem"))
KEY         = os.environ.get("EVO_KEY",  os.path.join(SECRETS, "key.pem"))
TOKEN_FILE  = os.path.join(SECRETS, "evo_token.txt")
LOGFILE     = os.path.join(LOGS, "evo_server.log")


def log(msg):
    line = time.strftime("%Y-%m-%d %H:%M:%S ") + msg
    print(line, flush=True)
    try:
        with open(LOGFILE, "a", encoding="utf-8") as f: f.write(line + "\n")
    except Exception: pass


def load_token():
    t = os.environ.get("EVO_TOKEN", "").strip()
    if t: return t
    if os.path.exists(TOKEN_FILE):
        t = open(TOKEN_FILE).read().strip()
        if t: return t
    t = secrets.token_urlsafe(24)
    open(TOKEN_FILE, "w").write(t + "\n")
    log("API-Token erzeugt -> " + TOKEN_FILE)
    return t

TOKEN = load_token()

_ICP = os.path.join(WEB, "intercom.html")
INTERCOM_HTML = open(_ICP, encoding="utf-8").read() if os.path.exists(_ICP) else \
    "<!doctype html><title>EVO</title><p>intercom.html fehlt."


def ensure_cert():
    if os.path.exists(CERT) and os.path.exists(KEY): return True
    log("Erzeuge self-signed TLS-Zertifikat via openssl")
    try:
        subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes",
                        "-keyout", KEY, "-out", CERT, "-days", "3650", "-subj", "/CN=balter-evo"],
                       check=True, capture_output=True)
        return True
    except Exception as e:
        log("openssl fehlgeschlagen (%s); cert.pem/key.pem bereitstellen oder EVO_CERT/EVO_KEY setzen" % e)
        return False


def _login():
    c = socket.create_connection((HOST, PORT), timeout=6)
    c.sendall(uw.CONSULT)
    r = uw.recv_frame(c)
    m = re.search(rb'LTE[A-Za-z0-9+/]+=*', r or b'')
    if not m: raise IOError("kein Token in Consult-Antwort")
    h = uw.md5h(m.group().decode() + ":" + uw.sofia(PIN))
    lg = bytearray(uw.LOGIN_TPL); lg[52:84] = h.encode()
    c.sendall(bytes(lg))
    lr = uw.recv_frame(c)
    if not lr or lr[52:84] != h.encode(): raise IOError("Login abgelehnt (falsche PIN?)")
    return c, uw.extract_sid(lr)


def _frame(cmd, body):
    content = cmd + body
    return b"\xee\xee\xff\xff" + struct.pack("<I", 8 + len(content)) + content


def build_door(field=DOOR_FIELD):
    h = uw.sofia(PIN).encode()
    payload = b"\x00\x00" + struct.pack("<H", field) + h + b"\x00" * 24
    body = (b"\x00\x00\x00\x00" + secrets.token_bytes(2) + b"\x00\x00\x00\x00"
            + struct.pack("<I", 0x07fe) + struct.pack("<I", len(payload)) + payload)
    return _frame(b"\x01\x0a", body)


def build_talk_start(sid):
    return _frame(b"\x01\x04", b"\x00\x00" + b"\x00" * 8 + b"\x03\x00" + sid + b"\x00" * 20)


AUDIO_HDR = b"\x00\x00" + b"\x00" * 8 + b"\x02\xf4\x01\x01" + b"\x18\x00\x01\x00" + b"\x00\x00\x00\x00"
def build_audio(pcma):
    return _frame(b"\x02\x0e", AUDIO_HDR + pcma)


def open_door(field=DOOR_FIELD):
    c, _ = _login()
    try:
        c.sendall(build_door(field))
        c.settimeout(3)
        try: ack = uw.recv_frame(c)
        except Exception: ack = None
        log("Tuer Feld=%d -> %s" % (field, "quittiert" if ack else "keine Antwort"))
        return ack is not None
    finally:
        try: c.close()
        except Exception: pass


def _grab_jpeg(timeout=20):
    src = "rtsp://%s:%s@%s:%d/mode=real&idc=1&ids=1" % (USER, PIN, SNAP_HOST, RTSP_PORT)
    WAKE.wake_for(timeout)
    cmd = [FFMPEG, "-nostdin", "-loglevel", "error",
           "-rtsp_transport", "tcp", "-fflags", "nobuffer", "-flags", "low_delay",
           "-i", src, "-an", "-frames:v", "1", "-q:v", "4", "-f", "image2", "-"]
    try:
        p = subprocess.run(cmd, capture_output=True, timeout=timeout + 4)
        if p.returncode == 0 and p.stdout[:2] == b"\xff\xd8":
            return p.stdout
        log("Snapshot ohne Bild (ffmpeg rc=%s)" % p.returncode)
    except Exception as e:
        log("Snapshot fehlgeschlagen: %s" % e)
    return None


_snap = {"jpg": None, "ts": 0.0}


def _split_jpegs(buf):
    frames = []
    start = buf.find(b"\xff\xd8")
    while start >= 0:
        end = buf.find(b"\xff\xd9", start + 2)
        if end < 0:
            break
        frames.append(buf[start:end + 2])
        start = buf.find(b"\xff\xd8", end + 2)
    return frames, (buf[start:] if start >= 0 else b"")


class Snapshotter:
    def __init__(self):
        self.lock = threading.Lock()
        self.proc = None
        self.running = False

    def start(self):
        with self.lock:
            if self.running:
                return
            self.running = True
        threading.Thread(target=self._run, daemon=True).start()

    def stop(self):
        with self.lock:
            self.running = False
            p = self.proc
            self.proc = None
        if p:
            try: p.terminate()
            except Exception: pass

    def _run(self):
        src = "rtsp://%s:%s@%s:554/mode=real&idc=1&ids=1" % (USER, PIN, HOST)
        cmd = [FFMPEG, "-nostdin", "-loglevel", "error",
               "-rtsp_transport", "tcp", "-fflags", "nobuffer", "-flags", "low_delay",
               "-i", src, "-an", "-vf", "fps=%s" % SNAP_FPS, "-q:v", "4",
               "-f", "image2pipe", "-vcodec", "mjpeg", "-"]
        try:
            p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        except Exception as e:
            log("Snapshotter-Start fehlgeschlagen: %s" % e)
            with self.lock: self.running = False
            return
        with self.lock: self.proc = p
        buf = b""
        try:
            while self.running:
                chunk = p.stdout.read(4096)
                if not chunk:
                    break
                buf += chunk
                frames, buf = _split_jpegs(buf)
                if frames:
                    _snap["jpg"] = frames[-1]
                    _snap["ts"] = time.time()
                if len(buf) > 2_000_000:            # Schutz gegen unbegrenztes Wachsen
                    buf = buf[-500_000:]
        except Exception:
            pass
        finally:
            try: p.terminate()
            except Exception: pass
            with self.lock:
                if self.proc is p:
                    self.proc = None
                self.running = False


SNAPPER = Snapshotter()

_boot_lock = threading.Lock()


def _bootstrap_once():
    if not _boot_lock.acquire(blocking=False):
        return
    def run():
        try:
            img = _grab_jpeg()
            if img:
                _snap["jpg"] = img
                _snap["ts"] = time.time()
        finally:
            _boot_lock.release()
    threading.Thread(target=run, daemon=True).start()


def get_snapshot():
    img = _snap["jpg"]
    if img:
        return img
    if not SNAPPER.running:
        _bootstrap_once()
    return None


class Wake:
    def __init__(self):
        self.lock = threading.Lock()
        self.rtsp_clients = 0
        self.talk_sessions = 0
        self.wake_until = 0.0
        self.last_demand = 0.0
        self.woke = False
        self.sessions = 0

    def demanded(self):
        if MODE == "always": return True
        with self.lock:
            if self.rtsp_clients > 0 or self.talk_sessions > 0:
                self.last_demand = time.time(); return True
            if time.time() < self.wake_until: return True
            return (time.time() - self.last_demand) < GRACE

    def wake_for(self, seconds):
        with self.lock: self.wake_until = max(self.wake_until, time.time() + seconds)

    def client_inc(self):
        with self.lock:
            self.rtsp_clients += 1; self.last_demand = time.time()
            first = self.rtsp_clients == 1
        if first: SNAPPER.start()          # Stream aktiv -> passiven Mitschnitt starten
    def client_dec(self):
        with self.lock:
            self.rtsp_clients = max(0, self.rtsp_clients - 1); self.last_demand = time.time()
            last = self.rtsp_clients == 0
        if last: SNAPPER.stop()            # kein Stream mehr -> Mitschnitt stoppen
    def talk_inc(self):
        with self.lock: self.talk_sessions += 1; self.last_demand = time.time()
    def talk_dec(self):
        with self.lock: self.talk_sessions = max(0, self.talk_sessions - 1); self.last_demand = time.time()

    def session_active(self):
        if MODE == "always": return True
        with self.lock:
            if self.rtsp_clients > 0 or self.talk_sessions > 0: return True
            if time.time() < self.wake_until: return True
            return (time.time() - self.last_demand) < GRACE

    def loop(self):
        log("Wake-Manager laeuft (mode=%s, session=%ds)" % (MODE, SESSION_SEC))
        backoff = 3
        while True:
            try:
                if self.demanded():
                    uw.STATE["woke"] = False
                    uw.one_session(time.time() + SESSION_SEC, on_event=RING.feed_frame)
                    self.sessions += 1; backoff = 3
                    if not self.woke:
                        log("Sensor geweckt (%s)" % MODE); self.woke = True
                else:
                    if self.woke:
                        log("Leerlauf -> Sensor freigegeben (App frei)"); self.woke = False
                    time.sleep(1)
            except Exception as ex:
                self.woke = False
                log("Wake-Fehler: %s (neuer Versuch in %ds)" % (ex, backoff))
                time.sleep(backoff); backoff = min(backoff * 2, 30)

WAKE = Wake()


class RingListener:
    def __init__(self):
        self.lock = threading.Lock()
        self.last_ts = 0.0
        self.last_id = ""
        self.last_type = 0
        self.count = 0
        self.subs = []

    def status(self):
        with self.lock:
            return {"last_ring": int(self.last_ts) if self.last_ts else 0,
                    "last_ring_id": self.last_id,
                    "ring_count": self.count,
                    "ring_ago": (int(time.time() - self.last_ts) if self.last_ts else None)}

    def subscribe(self):
        pair = ([], threading.Event())
        with self.lock:
            self.subs.append(pair)
        return pair

    def unsubscribe(self, pair):
        with self.lock:
            if pair in self.subs:
                self.subs.remove(pair)

    @staticmethod
    def _rid(body):
        i = body.find(b"AI")
        if i < 0:
            return ""
        out = []
        for b in body[i:i + 24]:
            if 48 <= b <= 57 or 65 <= b <= 90:
                out.append(chr(b))
            else:
                break
        return "".join(out)

    @staticmethod
    def _rtype(body):
        try:
            return struct.unpack_from("<I", body, 58)[0]
        except Exception:
            return 0

    def _fire(self, rid, rtype):
        now = time.time()
        with self.lock:
            if rid and rid == self.last_id and now - self.last_ts < 3:
                return
            self.last_ts = now; self.last_id = rid; self.last_type = rtype; self.count += 1
            subs = list(self.subs)
        log("Klingel-Event (%s type=%d)" % (rid or "?", rtype))
        payload = json.dumps({"event": "ring", "id": rid, "type": rtype, "ts": int(now)})
        for q, ev in subs:
            q.append(payload); ev.set()
        if RING_WEBHOOK:
            threading.Thread(target=self._webhook, args=(payload,), daemon=True).start()

    def _webhook(self, payload):
        try:
            req = urllib.request.Request(RING_WEBHOOK, data=payload.encode(),
                                         headers={"Content-Type": "application/json"}, method="POST")
            ctx = None
            if RING_WEBHOOK.lower().startswith("https"):
                ctx = ssl.create_default_context()
                if RING_WH_CA:
                    ctx.load_verify_locations(RING_WH_CA)
                if RING_WH_INSECURE:
                    ctx.check_hostname = False
                    ctx.verify_mode = ssl.CERT_NONE
                if RING_WH_CERT:
                    ctx.load_cert_chain(RING_WH_CERT, RING_WH_KEY or None)
            urllib.request.urlopen(req, timeout=6, context=ctx)
        except Exception as e:
            log("Ring-Webhook-Fehler: %s" % e)

    def _open(self):
        c = socket.create_connection((HOST, PORT), timeout=6)
        c.sendall(uw.CONSULT)
        r = uw.recv_frame(c)
        if not r:
            raise IOError("keine Consult-Antwort")
        m = re.search(rb'LTE[A-Za-z0-9+/]+=*', r)
        if not m:
            raise IOError("kein Token")
        h = uw.md5h(m.group().decode() + ":" + uw.sofia(PIN))
        login = bytearray(uw.LOGIN_TPL); login[52:84] = h.encode()
        c.sendall(bytes(login))
        lr = uw.recv_frame(c)
        if not lr or lr[52:84] != h.encode():
            raise IOError("Login abgelehnt")
        uw.send_wake_seq(c, uw.extract_sid(lr))
        return c

    def feed_frame(self, fr):
        if len(fr) >= 10 and fr[8:10] == b"\x05\x05":
            body = fr[10:]
            self._fire(self._rid(body), self._rtype(body))

    def loop(self):
        if not PIN:
            log("Ring-Listener aus (kein EVO_PIN)")
            return
        log("Ring-Listener laeuft (Port %d, ohne Realplay)" % PORT)
        magic = b"\xee\xee\xff\xff"
        backoff = 2
        while True:
            while WAKE.session_active():
                time.sleep(0.5)
            c = None
            try:
                c = self._open()
                backoff = 2
                c.settimeout(0.5)
                buf = b""; last_ka = 0.0; last_rx = time.time()
                while not WAKE.session_active():
                    try:
                        data = c.recv(65535)
                        if data == b"":
                            break
                        buf += data; last_rx = time.time()
                    except socket.timeout:
                        pass
                    while len(buf) >= 8:
                        if buf[:4] != magic:
                            i = buf.find(magic)
                            buf = buf[i:] if i >= 0 else b""
                            if len(buf) < 8:
                                break
                        tl = struct.unpack("<I", buf[4:8])[0]
                        if tl < 10 or tl > 4_000_000:
                            buf = buf[1:]; continue
                        if len(buf) < tl:
                            break
                        fr = buf[:tl]; buf = buf[tl:]
                        self.feed_frame(fr)
                    now = time.time()
                    if now - last_rx > 15:
                        break
                    if now - last_ka >= 4:
                        last_ka = now
                        try:
                            c.sendall(uw.KEEPALIVE)
                        except Exception:
                            break
            except Exception as e:
                log("Ring-Listener: %s (neu in %ds)" % (e, backoff))
                backoff = min(backoff * 2, 20)
            finally:
                if c:
                    try: c.close()
                    except Exception: pass
            time.sleep(backoff if backoff > 2 else 1)


RING = RingListener()


class RTSPHandler(BaseRequestHandler):
    def handle(self):
        WAKE.client_inc(); WAKE.wake_for(5)
        cli = self.request
        cam = None
        done = threading.Event()
        try:
            cam = socket.create_connection((HOST, 554), timeout=6)
            cam.settimeout(RTSP_IDLE)          # Kamera schweigt RTSP_IDLE s -> Stream tot -> trennen
            threading.Thread(target=self._pump, args=(cli, cam, done), daemon=True).start()
            threading.Thread(target=self._pump, args=(cam, cli, done), daemon=True).start()
            done.wait()                        # erste Richtung endet (EOF/Leerlauf) -> abbauen
        except Exception:
            pass
        finally:
            for s in (cam, cli):
                try: s.close()
                except Exception: pass
            WAKE.client_dec()

    @staticmethod
    def _pump(src, dst, done):
        try:
            while True:
                d = src.recv(65535)
                if not d: break
                dst.sendall(d)
        except Exception:
            pass
        finally:
            done.set()

class RTSPServer(ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True


class TalkSession:
    def __init__(self):
        self.ctrl = self.media = self.talk = self.sid = None
        self.alive = False

    def start(self):
        s = uw.open_session()
        self.ctrl, self.media, self.sid = s["c1"], s["c2"], s["sid"]
        self.talk = socket.create_connection((HOST, PORT), timeout=6)
        self.talk.sendall(build_talk_start(self.sid))
        self.talk.settimeout(0.05); self.media.settimeout(0.05); self.ctrl.settimeout(0.05)
        self.alive = True
        WAKE.talk_inc()

    def send_audio(self, pcma):
        if not self.alive: return
        try:
            for i in range(0, len(pcma) - 319, 320):
                self.talk.sendall(build_audio(pcma[i:i + 320]))
        except Exception:
            self.alive = False

    def read_downlink(self):
        out = bytearray()
        for sock in (self.media, self.ctrl):
            try:
                f = uw.recv_frame(sock)
                while f:
                    if f[8:10] == b"\x02\x0e" and len(f) > 32:
                        out += f[32:]
                    f = uw.recv_frame(sock)
            except Exception:
                pass
        try:
            while self.talk.recv(65535): pass
        except Exception: pass
        return bytes(out)

    def keepalive(self):
        for s in (self.ctrl, self.media):
            try: s.sendall(uw.KEEPALIVE)
            except Exception: pass

    def stop(self):
        self.alive = False
        for s in (self.talk, self.media, self.ctrl):
            try: s.close()
            except Exception: pass
        WAKE.talk_dec()


WS_MAGIC = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"

def ws_accept(key):
    return base64.b64encode(hashlib.sha1((key + WS_MAGIC).encode()).digest()).decode()

def _recvn(sock, n):
    buf = b""
    while len(buf) < n:
        try: c = sock.recv(n - len(buf))
        except Exception: return None
        if not c: return None
        buf += c
    return buf

def ws_recv(sock):
    hdr = _recvn(sock, 2)
    if not hdr: return None, None
    masked, ln = hdr[1] & 0x80, hdr[1] & 0x7f
    if ln == 126: ln = struct.unpack(">H", _recvn(sock, 2))[0]
    elif ln == 127: ln = struct.unpack(">Q", _recvn(sock, 8))[0]
    mask = _recvn(sock, 4) if masked else b"\x00\x00\x00\x00"
    data = _recvn(sock, ln) if ln else b""
    if data is None: return None, None
    if masked:
        data = bytes(data[i] ^ mask[i % 4] for i in range(len(data)))
    return hdr[0] & 0x0f, data

def ws_send(sock, data, opcode=0x2):
    hdr = bytearray([0x80 | opcode])
    n = len(data)
    if n < 126: hdr.append(n)
    elif n < 65536: hdr.append(126); hdr += struct.pack(">H", n)
    else: hdr.append(127); hdr += struct.pack(">Q", n)
    try: sock.sendall(bytes(hdr) + data)
    except Exception: pass


class Handler(BaseHTTPRequestHandler):
    server_version = "EvoServer/1.0"
    protocol_version = "HTTP/1.1"

    def _tok_ok(self):
        q = parse_qs(urlparse(self.path).query)
        tok = (q.get("token", [None])[0]
               or self.headers.get("X-Auth-Token")
               or (self.headers.get("Authorization", "").replace("Bearer ", "") or None))
        return tok == TOKEN

    def _json(self, code, obj):
        b = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(b)))
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers(); self.wfile.write(b)

    def _text(self, code, body, ctype="text/html; charset=utf-8"):
        b = body.encode() if isinstance(body, str) else body
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(b)))
        self.end_headers(); self.wfile.write(b)

    def log_message(self, *a): pass

    def do_GET(self):
        path = self.path.split("?")[0]
        if path in ("/", "/intercom", "/index.html"):
            if not self._tok_ok(): return self._text(401, "401 - Token noetig (?token=...)")
            return self._text(200, INTERCOM_HTML)
        if path == "/api/status":
            if not self._tok_ok(): return self._json(401, {"error": "unauthorized"})
            with WAKE.lock:
                st = {"mode": MODE, "woke": WAKE.woke,
                      "rtsp_clients": WAKE.rtsp_clients,
                      "talk_sessions": WAKE.talk_sessions,
                      "sessions": WAKE.sessions}
            st.update(RING.status())
            return self._json(200, st)
        if path == "/api/events":
            if not self._tok_ok(): return self._json(401, {"error": "unauthorized"})
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Cache-Control", "no-cache")
            self.send_header("Connection", "close")
            self.end_headers()
            q, ev = RING.subscribe()
            try:
                self.wfile.write(b": ok\n\n"); self.wfile.flush()
                while True:
                    if ev.wait(15):
                        ev.clear()
                        while q:
                            self.wfile.write(("data: %s\n\n" % q.pop(0)).encode()); self.wfile.flush()
                    else:
                        self.wfile.write(b": ping\n\n"); self.wfile.flush()
            except Exception:
                pass
            finally:
                RING.unsubscribe((q, ev))
            return
        if path in ("/api/snapshot.jpg", "/api/snapshot"):
            if not self._tok_ok(): return self._json(401, {"error": "unauthorized"})
            img = get_snapshot()
            if not img: return self._json(503, {"error": "snapshot failed (ffmpeg?)"})
            self.send_response(200)
            self.send_header("Content-Type", "image/jpeg")
            self.send_header("Content-Length", str(len(img)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers(); self.wfile.write(img)
            return
        if path == "/ws/talk":
            return self._ws_talk()
        return self._text(404, "404")

    def do_POST(self):
        path = self.path.split("?")[0]
        if not self._tok_ok(): return self._json(401, {"error": "unauthorized"})
        if path == "/api/door/open":
            field = DOOR_FIELD
            try:
                ln = int(self.headers.get("Content-Length", 0))
                if ln:
                    body = json.loads(self.rfile.read(ln) or b"{}")
                    if "field" in body: field = int(body["field"])
                    elif body.get("door") == 1: field = 0
                    elif body.get("door") == 2: field = 1
            except Exception: pass
            ok = open_door(field)
            return self._json(200 if ok else 502, {"ok": ok, "field": field})
        if path == "/api/wake":
            secs = 60
            try:
                ln = int(self.headers.get("Content-Length", 0))
                if ln: secs = int(json.loads(self.rfile.read(ln)).get("seconds", 60))
            except Exception: pass
            WAKE.wake_for(secs)
            return self._json(200, {"ok": True, "wake_seconds": secs})
        return self._json(404, {"error": "not found"})

    def _ws_talk(self):
        if not self._tok_ok(): return self._text(401, "401")
        key = self.headers.get("Sec-WebSocket-Key")
        if not key or self.headers.get("Upgrade", "").lower() != "websocket":
            return self._text(400, "400 - WebSocket erwartet")
        self.send_response(101)
        self.send_header("Upgrade", "websocket")
        self.send_header("Connection", "Upgrade")
        self.send_header("Sec-WebSocket-Accept", ws_accept(key))
        self.end_headers()
        sock = self.connection
        ts = TalkSession()
        try:
            ts.start(); log("Talk-Session gestartet")
        except Exception as e:
            log("Talk-Start fehlgeschlagen: %s" % e)
            ws_send(sock, b"", 0x8); return
        stop = threading.Event()
        def downlink():
            last_ka = 0
            while not stop.is_set() and ts.alive:
                a = ts.read_downlink()
                if a: ws_send(sock, a, 0x2)
                now = time.time()
                if now - last_ka >= 5: last_ka = now; ts.keepalive()
                time.sleep(0.02)
        threading.Thread(target=downlink, daemon=True).start()
        try:
            while True:
                op, data = ws_recv(sock)
                if op is None or op == 0x8: break
                if op == 0x2 and data: ts.send_audio(data)
                elif op == 0x9: ws_send(sock, data, 0xA)
        except Exception: pass
        finally:
            stop.set(); ts.stop(); log("Talk-Session beendet")

class HTTPSServer(ThreadingHTTPServer):
    allow_reuse_address = True
    daemon_threads = True


def main():
    if not PIN:
        log("WARNUNG: EVO_PIN nicht gesetzt - Login/Tuer/Talk schlagen fehl. evo.env anlegen.")
    log("Balter EVO Server  Ziel=%s:%d user=%s mode=%s" % (HOST, PORT, USER, MODE))
    log("API-Token in " + (TOKEN_FILE if not os.environ.get("EVO_TOKEN") else "EVO_TOKEN-Env"))

    threading.Thread(target=WAKE.loop, daemon=True).start()
    if RING_ENABLE:
        threading.Thread(target=RING.loop, daemon=True).start()

    for addr in BINDS:
        try:
            rtsp = RTSPServer((addr, RTSP_PORT), RTSPHandler)
            threading.Thread(target=rtsp.serve_forever, daemon=True).start()
            log("RTSP-Proxy  %s:%d" % (addr, RTSP_PORT))
        except Exception as e:
            log("RTSP-Proxy %s:%d fehlgeschlagen: %s" % (addr, RTSP_PORT, e))

    if not ensure_cert():
        log("Kein TLS-Zertifikat -> HTTPS-API deaktiviert (RTSP + Wake laufen weiter)")
        while True: time.sleep(3600)

    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.load_cert_chain(CERT, KEY)
    started = 0
    for addr in BINDS:
        try:
            httpd = HTTPSServer((addr, HTTPS_PORT), Handler)
            httpd.socket = ctx.wrap_socket(httpd.socket, server_side=True)
            threading.Thread(target=httpd.serve_forever, daemon=True).start()
            log("HTTPS-API   %s:%d" % (addr, HTTPS_PORT))
            started += 1
        except Exception as e:
            log("HTTPS-API %s:%d fehlgeschlagen: %s" % (addr, HTTPS_PORT, e))
    if not started:
        log("Keine HTTPS-Bindung moeglich - Abbruch")
        return
    log("Intercom https://<host>:%d/?token=<TOKEN>" % HTTPS_PORT)
    try:
        while True:
            time.sleep(3600)
    except KeyboardInterrupt:
        log("gestoppt")


if __name__ == "__main__":
    main()
