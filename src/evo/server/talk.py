import threading
import time

from ..config import TALK_MAX
from ..device.talk import TalkSession
from ..logger import log
from .websocket import BINARY, CLOSE, PING, PONG, TEXT, WebSocket

IDLE_TIMEOUT = 15
FLUSH_SEC = 0.06
FLUSH_BYTES = 480
KEEPALIVE_SEC = 5


def _downlink(ts, ws, stop):
    last_keepalive = 0.0
    last_tx = 0.0
    pending = bytearray()
    while not stop.is_set() and ts.alive:
        pending += ts.read_downlink(FLUSH_SEC)
        now = time.time()
        if pending and (len(pending) >= FLUSH_BYTES or now - last_tx >= FLUSH_SEC):
            ws.send(bytes(pending))
            pending.clear()
            last_tx = now
        if now - last_keepalive >= KEEPALIVE_SEC:
            last_keepalive = now
            ts.keepalive()


def _uplink(ts, ws):
    started = time.time()
    while ts.alive:
        op, data = ws.recv()
        if op is None:
            return ""
        if op == CLOSE:
            ws.close(1000)
            return ""
        if op == BINARY and data:
            ts.send_audio(data)
        elif op == PING:
            ws.send(data, PONG)
        if TALK_MAX > 0 and time.time() - started >= TALK_MAX:
            ws.close(1000)
            return " (Maximaldauer erreicht)"
    return ""


def serve(sock, wake, ring):
    ws = WebSocket(sock)
    ts = TalkSession(wake, ring)
    try:
        ts.start()
        log("Talk-Session gestartet")
    except Exception as e:
        log("Talk-Start fehlgeschlagen: %s" % e)
        ws.close(1011)
        return
    stop = threading.Event()
    note = ""
    try:
        sock.settimeout(IDLE_TIMEOUT)
        ws.send(b"ready", TEXT)
        threading.Thread(target=_downlink, args=(ts, ws, stop), daemon=True).start()
        note = _uplink(ts, ws)
    except Exception:
        pass
    finally:
        stop.set()
        ts.stop()
        log("Talk-Session beendet" + note)
