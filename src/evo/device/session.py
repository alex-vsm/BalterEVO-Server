import select
import socket
import time

from ..config import HOST, PIN, PORT
from ..util import hard_close
from . import auth, packets
from .frames import RECV_SIZE, FrameBuffer, recv_frame

SID_MARKER = b"\x01\x00\x00\x00\x05\x00\x00\x00"
SID_SIZE = 4
SID_FALLBACK = slice(316, 320)
KEEPALIVE_SEC = 5
DRAIN_FRAMES = 8


def connect(timeout=6):
    return socket.create_connection((HOST, PORT), timeout=timeout)


def extract_sid(reply):
    i = reply.find(SID_MARKER)
    start = i + len(SID_MARKER)
    if i >= 0 and start + SID_SIZE <= len(reply):
        return reply[start:start + SID_SIZE]
    return reply[SID_FALLBACK]


def login(sock):
    sock.sendall(packets.CONSULT)
    reply = recv_frame(sock)
    if not reply:
        raise IOError("keine Consult-Antwort")
    token = auth.challenge(reply)
    if not token:
        raise IOError("kein Token in Consult-Antwort")
    digest = auth.digest(token, PIN)
    sock.sendall(packets.login(digest))
    answer = recv_frame(sock)
    if not answer or answer[packets.DIGEST_SLICE] != digest:
        raise IOError("Login abgelehnt (falsche PIN?)")
    return extract_sid(answer)


def send_wake(sock, sid):
    for frame in packets.wake_sequence(sid):
        sock.sendall(frame)


class Session:
    def __init__(self, ctrl, media, sid):
        self.ctrl = ctrl
        self.media = media
        self.sid = sid

    def close(self):
        hard_close(self.ctrl)
        hard_close(self.media)

    def run(self, deadline, on_event=None, keep_going=None):
        socks = (self.ctrl, self.media)
        buf = FrameBuffer() if on_event else None
        last_keepalive = 0.0
        try:
            while True:
                now = time.time()
                if now >= deadline or (keep_going is not None and not keep_going()):
                    return
                if now - last_keepalive >= KEEPALIVE_SEC:
                    last_keepalive = now
                    for sock in socks:
                        sock.sendall(packets.KEEPALIVE)
                ready, _, _ = select.select(socks, (), (), min(0.25, deadline - now))
                for sock in ready:
                    try:
                        data = sock.recv(RECV_SIZE)
                    except socket.timeout:
                        continue
                    if not data:
                        raise IOError("Gegenstelle hat geschlossen")
                    if buf is not None and sock is self.ctrl:
                        for frame in buf.feed(data):
                            on_event(frame)
                if ready:
                    time.sleep(0.01)
        finally:
            self.close()


def open_session():
    ctrl = connect()
    media = None
    try:
        sid = login(ctrl)
        send_wake(ctrl, sid)
        ctrl.settimeout(0.5)
        try:
            for _ in range(DRAIN_FRAMES):
                recv_frame(ctrl)
        except Exception:
            pass
        media = connect()
        media.sendall(packets.realplay(sid))
    except Exception:
        hard_close(ctrl)
        hard_close(media)
        raise
    ctrl.settimeout(0.05)
    media.settimeout(0.05)
    return Session(ctrl, media, sid)
