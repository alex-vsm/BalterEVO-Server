import os, re, io, ssl, math, time, json, hmac, wave, select, socket, struct, base64, hashlib, secrets, threading, subprocess, urllib.request, urllib.error
from contextlib import contextmanager
from email.utils import formatdate
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from socketserver import ThreadingTCPServer, BaseRequestHandler
from urllib.parse import parse_qs, urlparse

import evo_waker as uw

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
WEB  = os.path.join(ROOT, "web")
SECRETS = os.path.join(ROOT, "secrets")
LOGS    = os.path.join(ROOT, "logs")
CACHE   = os.path.join(ROOT, "cache")
MEDIA   = os.path.join(ROOT, "media")
os.makedirs(SECRETS, exist_ok=True)
os.makedirs(LOGS, exist_ok=True)

HOST        = uw.HOST
PORT        = uw.PORT
USER        = uw.USER
PIN         = uw.PIN
MODE        = os.environ.get("EVO_MODE", "ondemand").lower()
BINDS       = [b.strip() for b in os.environ.get("EVO_BIND", "0.0.0.0").split(",") if b.strip()] or ["0.0.0.0"]
HTTPS_PORT  = int(os.environ.get("EVO_HTTPS_PORT", "8443"))
RTSP_PORT   = int(os.environ.get("EVO_RTSP_PORT", "8554"))
MEDIA_PORT  = int(os.environ.get("EVO_MEDIA_PORT", "0"))
GONG_REPEAT = int(os.environ.get("EVO_GONG_REPEAT", "3"))
DOOR_FIELD  = int(os.environ.get("EVO_DOOR_FIELD", "1"))
DOOR_SETTLE = float(os.environ.get("EVO_DOOR_WAKE_SETTLE", "1.2"))
SESSION_SEC = int(os.environ.get("EVO_SESSION_SEC", "18"))
GRACE       = int(os.environ.get("EVO_GRACE", "8"))
RTSP_IDLE   = int(os.environ.get("EVO_RTSP_IDLE", "20"))
TALK_MAX    = int(os.environ.get("EVO_TALK_MAX", "300"))
RING_ENABLE = os.environ.get("EVO_RING", "1") != "0"
RING_DEDUP  = float(os.environ.get("EVO_RING_DEDUP", "8"))
RING_HOLD   = int(os.environ.get("EVO_RING_HOLD", "0"))
RING_WEBHOOK = os.environ.get("EVO_RING_WEBHOOK", "").strip()
RING_WH_CERT = os.environ.get("EVO_RING_WEBHOOK_CERT", "").strip()
RING_WH_KEY  = os.environ.get("EVO_RING_WEBHOOK_KEY", "").strip()
RING_WH_CA   = os.environ.get("EVO_RING_WEBHOOK_CA", "").strip()
RING_WH_INSECURE = os.environ.get("EVO_RING_WEBHOOK_INSECURE", "0") != "0"
FFMPEG      = os.environ.get("EVO_FFMPEG", "ffmpeg")
SNAP_FPS    = os.environ.get("EVO_SNAP_FPS", "1")
SNAP_MIN    = int(os.environ.get("EVO_SNAP_MIN_BYTES", "8000"))
SNAP_KEYONLY = os.environ.get("EVO_SNAP_KEYONLY", "0") != "0"
SNAP_PERSIST = os.environ.get("EVO_SNAP_PERSIST", "1") != "0"
CERT        = os.environ.get("EVO_CERT", os.path.join(SECRETS, "cert.pem"))
KEY         = os.environ.get("EVO_KEY",  os.path.join(SECRETS, "key.pem"))
TOKEN_FILE  = os.path.join(SECRETS, "evo_token.txt")
LOGFILE     = os.path.join(LOGS, "evo_server.log")
SNAP_FILE   = os.path.join(CACHE, "snapshot.jpg")

SNAP_SAVE_SEC     = 60
WAKE_MAX          = 3600
BODY_MAX          = 65536
WS_MAX            = 65536
TALK_IDLE         = 15
TLS_HANDSHAKE_SEC = 10
WEBHOOK_DELAYS    = (0, 2, 5)
RTSP_PLAY_RE      = re.compile(rb"(?:^|\n)PLAY [^\r\n]* RTSP/")
RANGE_RE          = re.compile(r"bytes=(\d*)-(\d*)$")
MEDIA_TYPES       = {".mp3": "audio/mpeg", ".wav": "audio/wav", ".ogg": "audio/ogg", ".oga": "audio/ogg",
                     ".opus": "audio/ogg", ".m4a": "audio/mp4", ".aac": "audio/aac", ".flac": "audio/flac"}

log = uw.RotatingLog(LOGFILE)


def load_token():
    t = os.environ.get("EVO_TOKEN", "").strip()
    if t: return t
    if os.path.exists(TOKEN_FILE):
        with open(TOKEN_FILE) as f:
            t = f.read().strip()
        if t: return t
    t = secrets.token_urlsafe(24)
    with open(TOKEN_FILE, "w") as f:
        f.write(t + "\n")
    log("API-Token erzeugt -> " + TOKEN_FILE)
    return t

TOKEN = load_token()
TOKEN_B = TOKEN.encode()

_ICP = os.path.join(WEB, "intercom.html")
if os.path.exists(_ICP):
    with open(_ICP, encoding="utf-8") as _f:
        INTERCOM_HTML = _f.read()
else:
    INTERCOM_HTML = "<!doctype html><title>EVO</title><p>intercom.html fehlt."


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


def _hard_close(s):
    if s is None: return
    try: s.shutdown(socket.SHUT_RDWR)
    except Exception: pass
    try: s.close()
    except Exception: pass


def _door_send(c, field, note=""):
    c.sendall(build_door(field))
    c.settimeout(3)
    try: ack = uw.recv_frame(c)
    except Exception: ack = None
    log("Tuer Feld=%d%s -> %s" % (field, note, "quittiert" if ack else "keine Antwort"))
    return ack is not None


DOOR_LOCK = threading.Lock()


def open_door(field=DOOR_FIELD):
    with DOOR_LOCK:
        if WAKE.active():
            c = None
            try:
                c = uw.connect()
                uw.login(c)
                return _door_send(c, field)
            except Exception as e:
                log("Tuer-Fehler: %s" % e); return False
            finally:
                _hard_close(c)
        with RING.paused():
            try:
                s = uw.open_session()
            except Exception as e:
                log("Tuer-Fehler (Wecken): %s" % e); return False
            try:
                if DOOR_SETTLE > 0: time.sleep(DOOR_SETTLE)
                return _door_send(s["c1"], field, " (kurz geweckt)")
            except Exception as e:
                log("Tuer-Fehler: %s" % e); return False
            finally:
                uw._close(s)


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


def _stop_proc(p):
    try: p.terminate()
    except Exception: pass
    try:
        p.wait(timeout=3)
    except Exception:
        try:
            p.kill(); p.wait(timeout=3)
        except Exception: pass
    try: p.stdout.close()
    except Exception: pass


class Snapshotter:
    def __init__(self):
        self.lock = threading.Lock()
        self.gen = 0
        self.active = False
        self.proc = None
        self.latest = (None, 0.0)
        self.saved_ts = 0.0

    def load(self):
        if not SNAP_PERSIST: return
        try:
            with open(SNAP_FILE, "rb") as f:
                data = f.read()
            if data[:2] == b"\xff\xd8":
                ts = os.path.getmtime(SNAP_FILE)
                self.latest = (data, ts)
                self.saved_ts = ts
        except OSError:
            pass

    def start(self):
        with self.lock:
            if self.active:
                return
            self.active = True
            self.gen += 1
            gen = self.gen
        threading.Thread(target=self._run, args=(gen,), daemon=True).start()

    def stop(self):
        with self.lock:
            self.active = False
            self.gen += 1
            p, self.proc = self.proc, None
        if p:
            try: p.terminate()
            except Exception: pass

    def _current(self, gen):
        return self.active and self.gen == gen

    def _run(self, gen):
        delay = 2
        while self._current(gen):
            t0 = time.time()
            if not self._capture(gen) or not self._current(gen):
                break
            delay = 2 if time.time() - t0 > 30 else min(delay * 2, 30)
            log("Snapshotter: ffmpeg beendet, neuer Versuch in %ds" % delay)
            time.sleep(delay)

    def _capture(self, gen):
        src = "rtsp://%s:%s@%s:554/mode=real&idc=1&ids=1" % (USER, PIN, HOST)
        cmd = [FFMPEG, "-nostdin", "-loglevel", "error",
               "-rtsp_transport", "tcp", "-fflags", "nobuffer", "-flags", "low_delay"]
        if SNAP_KEYONLY:
            cmd += ["-skip_frame", "nokey"]
        cmd += ["-i", src, "-an", "-vf", "fps=%s" % SNAP_FPS, "-q:v", "4",
                "-f", "image2pipe", "-vcodec", "mjpeg", "-"]
        try:
            p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        except Exception as e:
            log("Snapshotter-Start fehlgeschlagen: %s" % e)
            return False
        with self.lock:
            current = self._current(gen)
            if current:
                self.proc = p
        if not current:
            _stop_proc(p)
            return True
        buf = b""
        try:
            while self._current(gen):
                chunk = p.stdout.read1(65536)
                if not chunk:
                    break
                buf += chunk
                frames, buf = _split_jpegs(buf)
                for fr in frames:
                    if SNAP_MIN and len(fr) < SNAP_MIN:
                        continue
                    self.latest = (fr, time.time())
                if len(buf) > 2_000_000:
                    buf = buf[-500_000:]
                self._save(False)
        except Exception:
            pass
        finally:
            with self.lock:
                if self.proc is p:
                    self.proc = None
            _stop_proc(p)
            self._save(True)
        return True

    def _save(self, force):
        if not SNAP_PERSIST: return
        img, ts = self.latest
        if not img or ts <= self.saved_ts: return
        if not force and ts - self.saved_ts < SNAP_SAVE_SEC: return
        tmp = SNAP_FILE + ".tmp"
        try:
            os.makedirs(CACHE, exist_ok=True)
            with open(tmp, "wb") as f:
                f.write(img)
            os.replace(tmp, SNAP_FILE)
            os.utime(SNAP_FILE, (ts, ts))
            self.saved_ts = ts
        except OSError as e:
            log("Standbild speichern fehlgeschlagen: %s" % e)


SNAPPER = Snapshotter()


class Wake:
    def __init__(self):
        self.lock = threading.Lock()
        self.kick = threading.Event()
        self.idle = threading.Event()
        self.idle.set()
        self.rtsp_clients = 0
        self.talk_sessions = 0
        self.wake_until = 0.0
        self.hold_until = 0.0
        self.last_demand = 0.0
        self.woke = False
        self.sessions = 0

    def active(self):
        with self.lock:
            now = time.time()
            if self.talk_sessions > 0:
                self.last_demand = now; return True
            if now < self.hold_until: return False
            if MODE == "always": return True
            if self.rtsp_clients > 0:
                self.last_demand = now; return True
            if now < self.wake_until: return True
            return (now - self.last_demand) < GRACE

    def reason(self):
        with self.lock:
            now = time.time()
            parts = []
            if self.talk_sessions: parts.append("talk=%d" % self.talk_sessions)
            if now < self.hold_until: return ", ".join(parts) or "klingel-vorrang"
            if MODE == "always": parts.append("always")
            if self.rtsp_clients: parts.append("rtsp=%d" % self.rtsp_clients)
            if not parts and now < self.wake_until: parts.append("wake %ds" % (self.wake_until - now))
            return ", ".join(parts) or "nachlauf"

    def wake_for(self, seconds):
        with self.lock: self.wake_until = max(self.wake_until, time.time() + seconds)
        self.kick.set()

    def hold(self, seconds):
        with self.lock:
            self.hold_until = max(self.hold_until, time.time() + seconds)
            self.wake_until = 0.0
            self.last_demand = 0.0
        self.kick.set()

    def hold_left(self):
        with self.lock: return max(0.0, self.hold_until - time.time())

    def client_inc(self):
        with self.lock:
            self.rtsp_clients += 1; self.last_demand = time.time()
            first = self.rtsp_clients == 1
        self.kick.set()
        if first: SNAPPER.start()
    def client_dec(self):
        with self.lock:
            now = time.time()
            self.rtsp_clients = max(0, self.rtsp_clients - 1)
            if now >= self.hold_until: self.last_demand = now
            last = self.rtsp_clients == 0
        if last: SNAPPER.stop()
    def talk_inc(self):
        with self.lock: self.talk_sessions += 1; self.last_demand = time.time()
        self.kick.set()
    def talk_dec(self):
        with self.lock: self.talk_sessions = max(0, self.talk_sessions - 1); self.last_demand = time.time()

    def loop(self):
        log("Wake-Manager laeuft (mode=%s, session=%ds)" % (MODE, SESSION_SEC))
        backoff = 3
        while True:
            self.kick.clear()
            try:
                if self.active():
                    self.idle.clear()
                    try:
                        RING.yield_device()
                        s = uw.open_session()
                        if not self.woke:
                            log("Sensor geweckt (%s: %s)" % (MODE, self.reason())); self.woke = True
                        uw.run_session(s, time.time() + SESSION_SEC,
                                       on_event=RING.feed_frame, keep_going=self.active)
                    finally:
                        self.idle.set()
                    self.sessions += 1; backoff = 3
                else:
                    if self.woke:
                        log("Leerlauf -> Sensor freigegeben (App frei)"); self.woke = False
                    self.kick.wait(1)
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
        self.sock = None
        self.pause = 0
        self.idle = threading.Event()
        self.idle.set()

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
            if self.last_ts and now - self.last_ts < RING_DEDUP:
                return
            self.last_ts = now; self.last_id = rid; self.last_type = rtype; self.count += 1
            subs = list(self.subs)
        cut = None
        if RING_HOLD > 0 and (not WAKE.idle.is_set() or RTSP_CONNS.playing() > 0):
            cut = RTSP_CONNS.hold_and_cut(RING_HOLD, "Klingel-Vorrang")
        log("Klingel-Event (%s type=%d)" % (rid or "?", rtype))
        if cut is not None:
            log("Klingel-Vorrang: Geraet fuer %ds freigegeben, %d RTSP-Verbindung(en) getrennt" % (RING_HOLD, cut))
        payload = json.dumps({"event": "ring", "id": rid, "type": rtype, "ts": int(now)})
        for q, ev in subs:
            q.append(payload); ev.set()
        if RING_WEBHOOK:
            threading.Thread(target=self._webhook, args=(payload,), daemon=True).start()

    def _webhook(self, payload):
        ctx = None
        try:
            if RING_WEBHOOK.lower().startswith("https"):
                ctx = ssl.create_default_context()
                if RING_WH_CA:
                    ctx.load_verify_locations(RING_WH_CA)
                if RING_WH_INSECURE:
                    ctx.check_hostname = False
                    ctx.verify_mode = ssl.CERT_NONE
                if RING_WH_CERT:
                    ctx.load_cert_chain(RING_WH_CERT, RING_WH_KEY or None)
        except Exception as e:
            log("Ring-Webhook-Fehler: %s" % e)
            return
        tries = len(WEBHOOK_DELAYS)
        for n, delay in enumerate(WEBHOOK_DELAYS, 1):
            if delay:
                time.sleep(delay)
            req = urllib.request.Request(RING_WEBHOOK, data=payload.encode(),
                                         headers={"Content-Type": "application/json"}, method="POST")
            try:
                with urllib.request.urlopen(req, timeout=6, context=ctx) as r:
                    r.read()
                if n > 1:
                    log("Ring-Webhook zugestellt (Versuch %d/%d)" % (n, tries))
                return
            except urllib.error.HTTPError as e:
                e.close()
                if e.code < 500:
                    log("Ring-Webhook-Fehler: %s" % e)
                    return
                log("Ring-Webhook-Fehler: %s (Versuch %d/%d)" % (e, n, tries))
            except Exception as e:
                log("Ring-Webhook-Fehler: %s (Versuch %d/%d)" % (e, n, tries))

    def feed_frame(self, fr):
        if len(fr) >= 10 and fr[8:10] == b"\x05\x05":
            body = fr[10:]
            self._fire(self._rid(body), self._rtype(body))

    def _may_run(self):
        return self.pause == 0 and WAKE.idle.is_set() and not WAKE.active()

    def yield_device(self, timeout=3.0):
        with self.lock:
            c = self.sock
        if c is not None:
            try: c.shutdown(socket.SHUT_RDWR)
            except Exception: pass
        if not self.idle.wait(timeout):
            log("Ring-Listener gibt Geraet nicht rechtzeitig frei")

    @contextmanager
    def paused(self):
        with self.lock:
            self.pause += 1
        try:
            self.yield_device()
            yield
        finally:
            with self.lock:
                self.pause -= 1

    def _listen(self, c):
        fb = uw.FrameBuffer()
        last_ka = 0.0
        last_rx = time.time()
        while self._may_run():
            ready, _, _ = select.select((c,), (), (), 0.5)
            if ready:
                try:
                    data = c.recv(65536)
                except socket.timeout:
                    data = None
                if data == b"":
                    return
                if data:
                    last_rx = time.time()
                    for fr in fb.feed(data):
                        self.feed_frame(fr)
            now = time.time()
            if now - last_rx > 15:
                return
            if now - last_ka >= 4:
                last_ka = now
                try:
                    c.sendall(uw.KEEPALIVE)
                except Exception:
                    return

    def loop(self):
        if not PIN:
            log("Ring-Listener aus (kein EVO_PIN)")
            return
        log("Ring-Listener laeuft (Port %d, ohne Realplay)" % PORT)
        backoff = 2
        while True:
            if not self._may_run():
                time.sleep(0.25)
                continue
            self.idle.clear()
            c = None
            try:
                if not self._may_run():
                    continue
                c = uw.connect()
                with self.lock:
                    self.sock = c
                if not self._may_run():
                    continue
                uw.send_wake_seq(c, uw.login(c))
                backoff = 2
                c.settimeout(2)
                self._listen(c)
            except Exception as e:
                if self._may_run():
                    backoff = min(backoff * 2, 20)
                    log("Ring-Listener: %s (neu in %ds)" % (e, backoff))
            finally:
                with self.lock:
                    self.sock = None
                _hard_close(c)
                self.idle.set()
            time.sleep(backoff if backoff > 2 else 1)


RING = RingListener()


class RTSPConn:
    def __init__(self, cli, peer):
        self.cli = cli
        self.cam = None
        self.peer = peer
        self.since = time.time()
        self.lock = threading.Lock()
        self.playing = False
        self.closed = False
        self.note = ""
        self.head = b""

    def sniff(self, data):
        self.head = (self.head + data)[-4096:]
        if not RTSP_PLAY_RE.search(self.head):
            return False
        self.play()
        return True

    def play(self):
        with self.lock:
            if self.playing or self.closed:
                return
            refused = WAKE.hold_left() > 0
            if not refused:
                self.playing = True
                WAKE.client_inc(); WAKE.wake_for(5)
        if refused:
            self.kill("Klingel-Vorrang")
        else:
            log("RTSP-Client %s: PLAY, weckt Sensor" % self.peer)

    def kill(self, note):
        if not self.note:
            self.note = note
        _hard_close(self.cam)
        _hard_close(self.cli)

    def finish(self):
        with self.lock:
            self.closed = True
            played = self.playing
        if played:
            WAKE.client_dec()
        return played

    def info(self, now):
        return {"peer": self.peer, "seconds": int(now - self.since), "playing": self.playing}


class RTSPConns:
    def __init__(self):
        self.lock = threading.Lock()
        self.conns = set()

    def add(self, conn):
        with self.lock:
            left = WAKE.hold_left()
            if left > 0:
                return left
            self.conns.add(conn)
            return 0

    def remove(self, conn):
        with self.lock:
            self.conns.discard(conn)

    def hold_and_cut(self, seconds, note):
        with self.lock:
            WAKE.hold(seconds)
            conns = list(self.conns)
        for c in conns:
            c.kill(note)
        return len(conns)

    def playing(self):
        with self.lock:
            return sum(1 for c in self.conns if c.playing)

    def info(self):
        with self.lock:
            conns = sorted(self.conns, key=lambda c: c.since)
        now = time.time()
        return [c.info(now) for c in conns]


RTSP_CONNS = RTSPConns()


class RTSPHandler(BaseRequestHandler):
    def handle(self):
        try: peer = self.client_address[0]
        except Exception: peer = "?"
        cli = self.request
        conn = RTSPConn(cli, peer)
        left = RTSP_CONNS.add(conn)
        if left:
            log("RTSP-Client abgewiesen: %s (Klingel-Vorrang, noch %.0fs)" % (peer, left))
            _hard_close(cli)
            return
        t0 = time.time()
        log("RTSP-Client verbunden: %s" % peer)
        done = threading.Event()
        flow = [time.time()]
        try:
            conn.cam = socket.create_connection((HOST, 554), timeout=6)
            cam = conn.cam
            cam.settimeout(RTSP_IDLE if RTSP_IDLE > 0 else None)
            threading.Thread(target=self._pump, args=(cli, cam, done, None, conn.sniff), daemon=True).start()
            threading.Thread(target=self._pump, args=(cam, cli, done, flow, None), daemon=True).start()
            while not done.wait(1):
                if RTSP_IDLE > 0 and time.time() - flow[0] > RTSP_IDLE:
                    conn.kill("kein Datenfluss")
                    break
        except Exception:
            pass
        finally:
            _hard_close(conn.cam)
            _hard_close(cli)
            RTSP_CONNS.remove(conn)
            played = conn.finish()
            notes = [n for n in (conn.note, "" if played else "ohne PLAY") if n]
            log("RTSP-Client getrennt: %s (%.0fs%s)" % (peer, time.time() - t0,
                                                         "".join(", " + n for n in notes)))

    @staticmethod
    def _pump(src, dst, done, flow, sniff):
        try:
            while True:
                d = src.recv(65536)
                if not d: break
                if sniff is not None and sniff(d):
                    sniff = None
                dst.sendall(d)
                if flow is not None:
                    flow[0] = time.time()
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
        self.counted = False
        self.readable = []
        self.bufs = {}

    def start(self):
        with RING.paused():
            s = uw.open_session()
            talk = None
            try:
                talk = uw.connect()
                talk.sendall(build_talk_start(s["sid"]))
            except Exception:
                uw._close(s)
                _hard_close(talk)
                raise
            self.ctrl, self.media, self.sid, self.talk = s["c1"], s["c2"], s["sid"], talk
            for c in (self.talk, self.media, self.ctrl):
                c.settimeout(2)
            self.bufs = {self.media: uw.FrameBuffer(), self.ctrl: uw.FrameBuffer()}
            self.readable = [self.media, self.ctrl, self.talk]
            self.alive = True
            WAKE.talk_inc()
            self.counted = True

    def send_audio(self, pcma):
        if not self.alive: return
        try:
            for i in range(0, len(pcma) - 319, 320):
                self.talk.sendall(build_audio(pcma[i:i + 320]))
        except Exception:
            self.alive = False

    def read_downlink(self, timeout):
        if not self.readable:
            time.sleep(timeout)
            return b""
        try:
            ready, _, _ = select.select(self.readable, (), (), timeout)
        except (OSError, ValueError):
            self.alive = False
            return b""
        out = bytearray()
        for sock in ready:
            try:
                d = sock.recv(uw.RECV_SIZE)
            except socket.timeout:
                continue
            except OSError:
                d = b""
            if not d:
                self.readable.remove(sock)
                continue
            fb = self.bufs.get(sock)
            if fb is None:
                continue
            for f in fb.feed(d):
                if f[8:10] == b"\x02\x0e" and len(f) > 32:
                    out += f[32:]
        if ready:
            time.sleep(0.01)
        return bytes(out)

    def keepalive(self):
        for s in (self.ctrl, self.media):
            try: s.sendall(uw.KEEPALIVE)
            except Exception: pass

    def stop(self):
        self.alive = False
        for s in (self.talk, self.media, self.ctrl):
            _hard_close(s)
        if self.counted:
            self.counted = False
            WAKE.talk_dec()


WS_MAGIC = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"

def ws_accept(key):
    return base64.b64encode(hashlib.sha1((key + WS_MAGIC).encode()).digest()).decode()

def _unmask(data, mask):
    n = len(data)
    if not n: return b""
    m = (mask * (n // 4 + 1))[:n]
    return (int.from_bytes(data, "little") ^ int.from_bytes(m, "little")).to_bytes(n, "little")


class WebSocket:
    def __init__(self, sock):
        self.sock = sock
        self.lock = threading.Lock()

    def _recvn(self, n):
        buf = b""
        while len(buf) < n:
            try: c = self.sock.recv(n - len(buf))
            except Exception: return None
            if not c: return None
            buf += c
        return buf

    def recv(self):
        hdr = self._recvn(2)
        if not hdr: return None, None
        masked, ln = hdr[1] & 0x80, hdr[1] & 0x7f
        if ln == 126:
            ext = self._recvn(2)
            if not ext: return None, None
            ln = struct.unpack(">H", ext)[0]
        elif ln == 127:
            ext = self._recvn(8)
            if not ext: return None, None
            ln = struct.unpack(">Q", ext)[0]
        if ln > WS_MAX:
            self.close(1009)
            return None, None
        mask = None
        if masked:
            mask = self._recvn(4)
            if not mask: return None, None
        data = self._recvn(ln) if ln else b""
        if data is None: return None, None
        if mask: data = _unmask(data, mask)
        return hdr[0] & 0x0f, data

    def send(self, data, opcode=0x2):
        n = len(data)
        hdr = bytearray([0x80 | opcode])
        if n < 126: hdr.append(n)
        elif n < 65536: hdr.append(126); hdr += struct.pack(">H", n)
        else: hdr.append(127); hdr += struct.pack(">Q", n)
        with self.lock:
            try:
                self.sock.sendall(bytes(hdr) + data)
                return True
            except Exception:
                return False

    def close(self, code=1000):
        return self.send(struct.pack(">H", code), 0x8)


def _talk_downlink(ts, ws, stop):
    last_ka = 0.0
    last_tx = 0.0
    pending = bytearray()
    while not stop.is_set() and ts.alive:
        pending += ts.read_downlink(0.06)
        now = time.time()
        if pending and (len(pending) >= 480 or now - last_tx >= 0.06):
            ws.send(bytes(pending)); pending.clear(); last_tx = now
        if now - last_ka >= 5:
            last_ka = now; ts.keepalive()


class Handler(BaseHTTPRequestHandler):
    server_version = "EvoServer/1.0"
    protocol_version = "HTTP/1.1"
    timeout = 60

    def _tok_ok(self):
        q = parse_qs(urlparse(self.path).query)
        auth = self.headers.get("Authorization", "")
        tok = (q.get("token", [None])[0]
               or self.headers.get("X-Auth-Token")
               or (auth[7:] if auth.startswith("Bearer ") else auth)
               or None)
        return tok is not None and hmac.compare_digest(tok.encode("utf-8", "replace"), TOKEN_B)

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

    def _body(self):
        try:
            n = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            n = 0
        if n <= 0:
            return {}
        if n > BODY_MAX:
            return None
        raw = self.rfile.read(n)
        try:
            obj = json.loads(raw or b"{}")
        except ValueError:
            return {}
        return obj if isinstance(obj, dict) else {}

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
            st["wake_reason"] = WAKE.reason() if st["woke"] else None
            st["ring_hold"] = int(round(WAKE.hold_left()))
            st["rtsp"] = RTSP_CONNS.info()
            img, ts = SNAPPER.latest
            st["snapshot_age"] = int(max(0, time.time() - ts)) if img else None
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
            img, ts = SNAPPER.latest
            if not img: return self._json(503, {"error": "kein Standbild (kein aktiver Stream)"})
            self.send_response(200)
            self.send_header("Content-Type", "image/jpeg")
            self.send_header("Content-Length", str(len(img)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("Last-Modified", formatdate(ts, usegmt=True))
            self.send_header("X-Snapshot-Age", str(int(max(0, time.time() - ts))))
            self.end_headers(); self.wfile.write(img)
            return
        if path == "/ws/talk":
            return self._ws_talk()
        return self._text(404, "404")

    def do_POST(self):
        path = self.path.split("?")[0]
        body = self._body()
        if body is None:
            self.close_connection = True
            return self._json(413, {"error": "body too large"})
        if not self._tok_ok(): return self._json(401, {"error": "unauthorized"})
        if path == "/api/door/open":
            field = DOOR_FIELD
            try:
                if "field" in body: field = int(body["field"])
                elif body.get("door") == 1: field = 0
                elif body.get("door") == 2: field = 1
            except (TypeError, ValueError):
                field = DOOR_FIELD
            if not 0 <= field <= 0xFFFF:
                return self._json(400, {"ok": False, "error": "field ungueltig", "field": field})
            ok = open_door(field)
            return self._json(200 if ok else 502, {"ok": ok, "field": field})
        if path == "/api/wake":
            try:
                secs = int(body.get("seconds", 60))
            except (TypeError, ValueError):
                secs = 60
            secs = max(0, min(secs, WAKE_MAX))
            WAKE.wake_for(secs)
            return self._json(200, {"ok": True, "wake_seconds": secs})
        return self._json(404, {"error": "not found"})

    def _ws_talk(self):
        self.close_connection = True
        if not self._tok_ok(): return self._text(401, "401")
        key = self.headers.get("Sec-WebSocket-Key")
        if not key or self.headers.get("Upgrade", "").lower() != "websocket":
            return self._text(400, "400 - WebSocket erwartet")
        self.send_response(101)
        self.send_header("Upgrade", "websocket")
        self.send_header("Connection", "Upgrade")
        self.send_header("Sec-WebSocket-Accept", ws_accept(key))
        self.end_headers()
        ws = WebSocket(self.connection)
        ts = TalkSession()
        try:
            ts.start(); log("Talk-Session gestartet")
        except Exception as e:
            log("Talk-Start fehlgeschlagen: %s" % e)
            ws.close(1011); return
        stop = threading.Event()
        note = ""
        try:
            self.connection.settimeout(TALK_IDLE)
            ws.send(b"ready", 0x1)
            threading.Thread(target=_talk_downlink, args=(ts, ws, stop), daemon=True).start()
            t0 = time.time()
            while ts.alive:
                op, data = ws.recv()
                if op is None: break
                if op == 0x8:
                    ws.close(1000); break
                if op == 0x2 and data: ts.send_audio(data)
                elif op == 0x9: ws.send(data, 0xA)
                if TALK_MAX > 0 and time.time() - t0 >= TALK_MAX:
                    note = " (Maximaldauer erreicht)"
                    ws.close(1000); break
        except Exception: pass
        finally:
            stop.set(); ts.stop(); log("Talk-Session beendet" + note)

class HTTPSServer(ThreadingHTTPServer):
    allow_reuse_address = True
    daemon_threads = True
    ssl_ctx = None

    def finish_request(self, request, client_address):
        request.settimeout(TLS_HANDSHAKE_SEC)
        try:
            conn = self.ssl_ctx.wrap_socket(request, server_side=True)
        except Exception:
            return
        try:
            conn.settimeout(None)
            self.RequestHandlerClass(conn, client_address, self)
        finally:
            self.shutdown_request(conn)


CHIME_RATE   = 22050
CHIME_LEAD   = 0.4
CHIME_PERIOD = 2.2
_CHIME = {}
_DINGDONG = []


def _dingdong():
    if _DINGDONG:
        return _DINGDONG[0]
    rate = CHIME_RATE
    n = int(rate * 3.2)
    mix = [0.0] * n
    for freq, start in ((659.25, 0.0), (523.25, 0.6)):
        s0 = int(start * rate)
        for i in range(s0, n):
            t = (i - s0) / rate
            attack = min(1.0, t / 0.005)
            mix[i] += attack * (math.exp(-1.6 * t) * math.sin(2 * math.pi * freq * t)
                                + 0.35 * math.exp(-3.0 * t) * math.sin(4 * math.pi * freq * t)
                                + 0.12 * math.exp(-5.0 * t) * math.sin(6 * math.pi * freq * t))
    _DINGDONG.append(mix)
    return mix


def chime_wav(repeat=None):
    try:
        repeat = int(GONG_REPEAT if repeat is None else repeat)
    except (TypeError, ValueError):
        repeat = GONG_REPEAT
    repeat = max(1, min(repeat, 10))
    if repeat in _CHIME:
        return _CHIME[repeat]
    dd = _dingdong()
    lead, period = int(CHIME_RATE * CHIME_LEAD), int(CHIME_RATE * CHIME_PERIOD)
    mix = [0.0] * (lead + (repeat - 1) * period + len(dd))
    for k in range(repeat):
        o = lead + k * period
        for i, v in enumerate(dd):
            mix[o + i] += v
    peak = max(abs(v) for v in mix) or 1.0
    pcm = struct.pack("<%dh" % len(mix), *(int(v / peak * 29000) for v in mix))
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(CHIME_RATE)
        w.writeframes(pcm)
    _CHIME[repeat] = buf.getvalue()
    return _CHIME[repeat]


def media_file(name, query=None):
    if not name or "/" in name or "\\" in name or name.startswith("."):
        return None, None
    ctype = MEDIA_TYPES.get(os.path.splitext(name)[1].lower())
    if not ctype:
        return None, None
    path = os.path.join(MEDIA, name)
    if os.path.isfile(path):
        try:
            with open(path, "rb") as f:
                return f.read(), ctype
        except OSError:
            return None, None
    if name == "gong.wav":
        return chime_wav((query or {}).get("n", [None])[0]), ctype
    return None, None


class MediaHandler(BaseHTTPRequestHandler):
    server_version = "EvoServer/1.0"
    protocol_version = "HTTP/1.1"
    timeout = 30

    def log_message(self, *a): pass

    def do_GET(self): self._serve(True)
    def do_HEAD(self): self._serve(False)

    def _serve(self, body):
        url = urlparse(self.path)
        data, ctype = media_file(url.path.lstrip("/"), parse_qs(url.query))
        if data is None:
            self.send_response(404)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        etag = '"%s"' % hashlib.md5(data).hexdigest()
        if self.headers.get("If-None-Match") == etag and not self.headers.get("Range"):
            self.send_response(304)
            self.send_header("ETag", etag)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        size = len(data)
        start, end, code = 0, size - 1, 200
        m = RANGE_RE.match(self.headers.get("Range", "").strip())
        if m and (m.group(1) or m.group(2)):
            if m.group(1):
                start = int(m.group(1))
                end = min(int(m.group(2)), size - 1) if m.group(2) else size - 1
            else:
                start = max(0, size - int(m.group(2)))
            if start > end:
                self.send_response(416)
                self.send_header("Content-Range", "bytes */%d" % size)
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            code = 206
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(end - start + 1))
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("ETag", etag)
        self.send_header("Access-Control-Allow-Origin", "*")
        if code == 206:
            self.send_header("Content-Range", "bytes %d-%d/%d" % (start, end, size))
        self.end_headers()
        if body:
            self.wfile.write(data[start:end + 1])


class MediaServer(ThreadingHTTPServer):
    allow_reuse_address = True
    daemon_threads = True


def main():
    if not PIN:
        log("WARNUNG: EVO_PIN nicht gesetzt - Login/Tuer/Talk schlagen fehl. evo.env anlegen.")
    log("Balter EVO Server  Ziel=%s:%d user=%s mode=%s" % (HOST, PORT, USER, MODE))
    log("API-Token in " + (TOKEN_FILE if not os.environ.get("EVO_TOKEN") else "EVO_TOKEN-Env"))

    SNAPPER.load()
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

    if MEDIA_PORT > 0:
        chime_wav()
        for addr in BINDS:
            try:
                media = MediaServer((addr, MEDIA_PORT), MediaHandler)
                threading.Thread(target=media.serve_forever, daemon=True).start()
                log("Medien-HTTP %s:%d (Gong: /gong.wav)" % (addr, MEDIA_PORT))
            except Exception as e:
                log("Medien-HTTP %s:%d fehlgeschlagen: %s" % (addr, MEDIA_PORT, e))

    if not ensure_cert():
        log("Kein TLS-Zertifikat -> HTTPS-API deaktiviert (RTSP + Wake laufen weiter)")
        while True: time.sleep(3600)

    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.load_cert_chain(CERT, KEY)
    HTTPSServer.ssl_ctx = ctx
    started = 0
    for addr in BINDS:
        try:
            httpd = HTTPSServer((addr, HTTPS_PORT), Handler)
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
