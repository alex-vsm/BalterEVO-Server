import threading
import time

from ..config import DOOR_FIELD, DOOR_SETTLE, PIN
from ..logger import log
from ..util import hard_close
from . import packets
from .frames import recv_frame
from .session import connect, login, open_session


class Door:
    def __init__(self, wake, ring):
        self.wake = wake
        self.ring = ring
        self.lock = threading.Lock()

    def open(self, field=DOOR_FIELD):
        with self.lock:
            if self.wake.active():
                return self._open_direct(field)
            return self._open_woken(field)

    def _open_direct(self, field):
        sock = None
        try:
            sock = connect()
            login(sock)
            return self._trigger(sock, field)
        except Exception as e:
            log("Tuer-Fehler: %s" % e)
            return False
        finally:
            hard_close(sock)

    def _open_woken(self, field):
        with self.ring.paused():
            try:
                session = open_session()
            except Exception as e:
                log("Tuer-Fehler (Wecken): %s" % e)
                return False
            try:
                if DOOR_SETTLE > 0:
                    time.sleep(DOOR_SETTLE)
                return self._trigger(session.ctrl, field, " (kurz geweckt)")
            except Exception as e:
                log("Tuer-Fehler: %s" % e)
                return False
            finally:
                session.close()

    @staticmethod
    def _trigger(sock, field, note=""):
        sock.sendall(packets.door(field, PIN))
        sock.settimeout(3)
        try:
            ack = recv_frame(sock)
        except Exception:
            ack = None
        log("Tuer Feld=%d%s -> %s" % (field, note, "quittiert" if ack else "keine Antwort"))
        return ack is not None
