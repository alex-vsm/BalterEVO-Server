import select
import socket
import time

from ..util import hard_close
from . import packets
from .frames import RECV_SIZE, FrameBuffer
from .session import connect, open_session


class TalkSession:
    def __init__(self, wake, ring):
        self.wake = wake
        self.ring = ring
        self.session = None
        self.talk = None
        self.alive = False
        self.counted = False
        self.readable = []
        self.buffers = {}

    def start(self):
        with self.ring.paused():
            session = open_session()
            talk = None
            try:
                talk = connect()
                talk.sendall(packets.talk_start(session.sid))
            except Exception:
                session.close()
                hard_close(talk)
                raise
            self.session, self.talk = session, talk
            for sock in (talk, session.media, session.ctrl):
                sock.settimeout(2)
            self.buffers = {session.media: FrameBuffer(), session.ctrl: FrameBuffer()}
            self.readable = [session.media, session.ctrl, talk]
            self.alive = True
            self.wake.talk_inc()
            self.counted = True

    def send_audio(self, pcma):
        if not self.alive:
            return
        size = packets.AUDIO_CHUNK
        try:
            for i in range(0, len(pcma) - size + 1, size):
                self.talk.sendall(packets.audio(pcma[i:i + size]))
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
                data = sock.recv(RECV_SIZE)
            except socket.timeout:
                continue
            except OSError:
                data = b""
            if not data:
                self.readable.remove(sock)
                continue
            buf = self.buffers.get(sock)
            if buf is None:
                continue
            for frame in buf.feed(data):
                out += packets.audio_payload(frame)
        if ready:
            time.sleep(0.01)
        return bytes(out)

    def keepalive(self):
        for sock in (self.session.ctrl, self.session.media):
            try:
                sock.sendall(packets.KEEPALIVE)
            except Exception:
                pass

    def stop(self):
        self.alive = False
        hard_close(self.talk)
        if self.session is not None:
            self.session.close()
        if self.counted:
            self.counted = False
            self.wake.talk_dec()
