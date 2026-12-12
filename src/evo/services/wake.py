import threading
import time

from ..config import GRACE, MODE, SESSION_SEC
from ..device.session import open_session
from ..logger import log

ALWAYS = MODE == "always"


class Wake:
    def __init__(self, snapshots):
        self.snapshots = snapshots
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
                self.last_demand = now
                return True
            if now < self.hold_until:
                return False
            if ALWAYS:
                return True
            if self.rtsp_clients > 0:
                self.last_demand = now
                return True
            if now < self.wake_until:
                return True
            return (now - self.last_demand) < GRACE

    def reason(self):
        with self.lock:
            now = time.time()
            parts = []
            if self.talk_sessions:
                parts.append("talk=%d" % self.talk_sessions)
            if now < self.hold_until:
                return ", ".join(parts) or "klingel-vorrang"
            if ALWAYS:
                parts.append("always")
            if self.rtsp_clients:
                parts.append("rtsp=%d" % self.rtsp_clients)
            if not parts and now < self.wake_until:
                parts.append("wake %ds" % (self.wake_until - now))
            return ", ".join(parts) or "nachlauf"

    def status(self):
        with self.lock:
            st = {"mode": MODE, "woke": self.woke,
                  "rtsp_clients": self.rtsp_clients,
                  "talk_sessions": self.talk_sessions,
                  "sessions": self.sessions}
        st["wake_reason"] = self.reason() if st["woke"] else None
        st["ring_hold"] = int(round(self.hold_left()))
        return st

    def wake_for(self, seconds):
        with self.lock:
            self.wake_until = max(self.wake_until, time.time() + seconds)
        self.kick.set()

    def hold(self, seconds):
        with self.lock:
            self.hold_until = max(self.hold_until, time.time() + seconds)
            self.wake_until = 0.0
            self.last_demand = 0.0
        self.kick.set()

    def hold_left(self):
        with self.lock:
            return max(0.0, self.hold_until - time.time())

    def client_inc(self):
        with self.lock:
            self.rtsp_clients += 1
            self.last_demand = time.time()
            first = self.rtsp_clients == 1
        self.kick.set()
        if first:
            self.snapshots.start()

    def client_dec(self):
        with self.lock:
            now = time.time()
            self.rtsp_clients = max(0, self.rtsp_clients - 1)
            if now >= self.hold_until:
                self.last_demand = now
            last = self.rtsp_clients == 0
        if last:
            self.snapshots.stop()

    def talk_inc(self):
        with self.lock:
            self.talk_sessions += 1
            self.last_demand = time.time()
        self.kick.set()

    def talk_dec(self):
        with self.lock:
            self.talk_sessions = max(0, self.talk_sessions - 1)
            self.last_demand = time.time()

    def loop(self, ring):
        log("Wake-Manager laeuft (mode=%s, session=%ds)" % (MODE, SESSION_SEC))
        backoff = 3
        while True:
            self.kick.clear()
            try:
                if self.active():
                    self._run_session(ring)
                    self.sessions += 1
                    backoff = 3
                else:
                    if self.woke:
                        log("Leerlauf -> Sensor freigegeben (App frei)")
                        self.woke = False
                    self.kick.wait(1)
            except Exception as e:
                self.woke = False
                log("Wake-Fehler: %s (neuer Versuch in %ds)" % (e, backoff))
                time.sleep(backoff)
                backoff = min(backoff * 2, 30)

    def _run_session(self, ring):
        self.idle.clear()
        try:
            ring.yield_device()
            session = open_session()
            if not self.woke:
                log("Sensor geweckt (%s: %s)" % (MODE, self.reason()))
                self.woke = True
            session.run(time.time() + SESSION_SEC, on_event=ring.feed_frame, keep_going=self.active)
        finally:
            self.idle.set()
