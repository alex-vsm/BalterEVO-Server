import re
import socket
import threading
import time
from socketserver import BaseRequestHandler, ThreadingTCPServer

from ..config import CAMERA_RTSP_PORT, HOST, RTSP_IDLE
from ..logger import log
from ..util import hard_close

PLAY_RE = re.compile(rb"(?:^|\n)PLAY [^\r\n]* RTSP/")
SNIFF_WINDOW = 4096
CHUNK = 65536


class RtspConn:
    def __init__(self, wake, cli, peer):
        self.wake = wake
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
        self.head = (self.head + data)[-SNIFF_WINDOW:]
        if not PLAY_RE.search(self.head):
            return False
        self.play()
        return True

    def play(self):
        with self.lock:
            if self.playing or self.closed:
                return
            refused = self.wake.hold_left() > 0
            if not refused:
                self.playing = True
                self.wake.client_inc()
                self.wake.wake_for(5)
        if refused:
            self.kill("Klingel-Vorrang")
        else:
            log("RTSP-Client %s: PLAY, weckt Sensor" % self.peer)

    def kill(self, note):
        if not self.note:
            self.note = note
        hard_close(self.cam)
        hard_close(self.cli)

    def finish(self):
        with self.lock:
            self.closed = True
            played = self.playing
        if played:
            self.wake.client_dec()
        return played

    def info(self, now):
        return {"peer": self.peer, "seconds": int(now - self.since), "playing": self.playing}


class RtspRegistry:
    def __init__(self, wake):
        self.wake = wake
        self.lock = threading.Lock()
        self.conns = set()

    def add(self, conn):
        with self.lock:
            left = self.wake.hold_left()
            if left > 0:
                return left
            self.conns.add(conn)
            return 0

    def remove(self, conn):
        with self.lock:
            self.conns.discard(conn)

    def hold_and_cut(self, seconds, note):
        with self.lock:
            self.wake.hold(seconds)
            conns = list(self.conns)
        for conn in conns:
            conn.kill(note)
        return len(conns)

    def playing(self):
        with self.lock:
            return sum(1 for c in self.conns if c.playing)

    def info(self):
        with self.lock:
            conns = sorted(self.conns, key=lambda c: c.since)
        now = time.time()
        return [c.info(now) for c in conns]


def _pump(src, dst, done, flow, sniff):
    try:
        while True:
            data = src.recv(CHUNK)
            if not data:
                break
            if sniff is not None and sniff(data):
                sniff = None
            dst.sendall(data)
            if flow is not None:
                flow[0] = time.time()
    except Exception:
        pass
    finally:
        done.set()


class RtspHandler(BaseRequestHandler):
    def handle(self):
        registry = self.server.registry
        try:
            peer = self.client_address[0]
        except Exception:
            peer = "?"
        cli = self.request
        conn = RtspConn(registry.wake, cli, peer)
        left = registry.add(conn)
        if left:
            log("RTSP-Client abgewiesen: %s (Klingel-Vorrang, noch %.0fs)" % (peer, left))
            hard_close(cli)
            return
        started = time.time()
        log("RTSP-Client verbunden: %s" % peer)
        try:
            self._proxy(conn)
        except Exception:
            pass
        finally:
            hard_close(conn.cam)
            hard_close(cli)
            registry.remove(conn)
            played = conn.finish()
            notes = [n for n in (conn.note, "" if played else "ohne PLAY") if n]
            log("RTSP-Client getrennt: %s (%.0fs%s)" % (peer, time.time() - started,
                                                         "".join(", " + n for n in notes)))

    @staticmethod
    def _proxy(conn):
        done = threading.Event()
        flow = [time.time()]
        conn.cam = socket.create_connection((HOST, CAMERA_RTSP_PORT), timeout=6)
        conn.cam.settimeout(RTSP_IDLE if RTSP_IDLE > 0 else None)
        threading.Thread(target=_pump, args=(conn.cli, conn.cam, done, None, conn.sniff), daemon=True).start()
        threading.Thread(target=_pump, args=(conn.cam, conn.cli, done, flow, None), daemon=True).start()
        while not done.wait(1):
            if RTSP_IDLE > 0 and time.time() - flow[0] > RTSP_IDLE:
                conn.kill("kein Datenfluss")
                break


class RtspServer(ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True

    def __init__(self, addr, registry):
        self.registry = registry
        super().__init__(addr, RtspHandler)
