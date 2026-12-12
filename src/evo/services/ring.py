import json
import select
import socket
import struct
import threading
import time
from contextlib import contextmanager

from ..config import PIN, PORT, RING_DEDUP, RING_HOLD, WEBHOOK_URL
from ..device import packets
from ..device.frames import MIN_FRAME, FrameBuffer, command
from ..device.session import connect, login, send_wake
from ..logger import log
from ..util import hard_close
from . import webhook

ID_PREFIX = b"AI"
ID_MAX = 24
TYPE_OFFSET = 58
KEEPALIVE_SEC = 4
SILENCE_SEC = 15


def ring_id(body):
    i = body.find(ID_PREFIX)
    if i < 0:
        return ""
    out = []
    for b in body[i:i + ID_MAX]:
        if 48 <= b <= 57 or 65 <= b <= 90:
            out.append(chr(b))
        else:
            break
    return "".join(out)


def ring_type(body):
    try:
        return struct.unpack_from("<I", body, TYPE_OFFSET)[0]
    except Exception:
        return 0


class RingListener:
    def __init__(self, wake, rtsp):
        self.wake = wake
        self.rtsp = rtsp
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
        sub = ([], threading.Event())
        with self.lock:
            self.subs.append(sub)
        return sub

    def unsubscribe(self, sub):
        with self.lock:
            if sub in self.subs:
                self.subs.remove(sub)

    def feed_frame(self, frame):
        if command(frame) == packets.CMD_EVENT:
            body = frame[MIN_FRAME:]
            self._fire(ring_id(body), ring_type(body))

    def _fire(self, rid, rtype):
        now = time.time()
        with self.lock:
            if self.last_ts and now - self.last_ts < RING_DEDUP:
                return
            self.last_ts, self.last_id, self.last_type = now, rid, rtype
            self.count += 1
            subs = list(self.subs)
        cut = None
        if RING_HOLD > 0 and (not self.wake.idle.is_set() or self.rtsp.playing() > 0):
            cut = self.rtsp.hold_and_cut(RING_HOLD, "Klingel-Vorrang")
        log("Klingel-Event (%s type=%d)" % (rid or "?", rtype))
        if cut is not None:
            log("Klingel-Vorrang: Geraet fuer %ds freigegeben, %d RTSP-Verbindung(en) getrennt" % (RING_HOLD, cut))
        payload = json.dumps({"event": "ring", "id": rid, "type": rtype, "ts": int(now)})
        for queue, event in subs:
            queue.append(payload)
            event.set()
        if WEBHOOK_URL:
            threading.Thread(target=webhook.post, args=(payload,), daemon=True).start()

    def yield_device(self, timeout=3.0):
        with self.lock:
            sock = self.sock
        if sock is not None:
            try:
                sock.shutdown(socket.SHUT_RDWR)
            except Exception:
                pass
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

    def _may_run(self):
        return self.pause == 0 and self.wake.idle.is_set() and not self.wake.active()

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
            sock = None
            try:
                if not self._may_run():
                    continue
                sock = connect()
                with self.lock:
                    self.sock = sock
                if not self._may_run():
                    continue
                send_wake(sock, login(sock))
                backoff = 2
                sock.settimeout(2)
                self._listen(sock)
            except Exception as e:
                if self._may_run():
                    backoff = min(backoff * 2, 20)
                    log("Ring-Listener: %s (neu in %ds)" % (e, backoff))
            finally:
                with self.lock:
                    self.sock = None
                hard_close(sock)
                self.idle.set()
            time.sleep(backoff if backoff > 2 else 1)

    def _listen(self, sock):
        buf = FrameBuffer()
        last_keepalive = 0.0
        last_rx = time.time()
        while self._may_run():
            ready, _, _ = select.select((sock,), (), (), 0.5)
            if ready:
                try:
                    data = sock.recv(65536)
                except socket.timeout:
                    data = None
                if data == b"":
                    return
                if data:
                    last_rx = time.time()
                    for frame in buf.feed(data):
                        self.feed_frame(frame)
            now = time.time()
            if now - last_rx > SILENCE_SEC:
                return
            if now - last_keepalive >= KEEPALIVE_SEC:
                last_keepalive = now
                try:
                    sock.sendall(packets.KEEPALIVE)
                except Exception:
                    return
