import base64
import hashlib
import struct
import threading

GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"
MAX_PAYLOAD = 65536

TEXT = 0x1
BINARY = 0x2
CLOSE = 0x8
PING = 0x9
PONG = 0xA


def accept_key(key):
    return base64.b64encode(hashlib.sha1((key + GUID).encode()).digest()).decode()


def _unmask(data, mask):
    n = len(data)
    if not n:
        return b""
    m = (mask * (n // 4 + 1))[:n]
    return (int.from_bytes(data, "little") ^ int.from_bytes(m, "little")).to_bytes(n, "little")


class WebSocket:
    def __init__(self, sock):
        self.sock = sock
        self.lock = threading.Lock()

    def _recvn(self, n):
        buf = b""
        while len(buf) < n:
            try:
                chunk = self.sock.recv(n - len(buf))
            except Exception:
                return None
            if not chunk:
                return None
            buf += chunk
        return buf

    def _length(self, short):
        if short == 126:
            ext = self._recvn(2)
            return struct.unpack(">H", ext)[0] if ext else None
        if short == 127:
            ext = self._recvn(8)
            return struct.unpack(">Q", ext)[0] if ext else None
        return short

    def recv(self):
        hdr = self._recvn(2)
        if not hdr:
            return None, None
        length = self._length(hdr[1] & 0x7f)
        if length is None:
            return None, None
        if length > MAX_PAYLOAD:
            self.close(1009)
            return None, None
        mask = None
        if hdr[1] & 0x80:
            mask = self._recvn(4)
            if not mask:
                return None, None
        data = self._recvn(length) if length else b""
        if data is None:
            return None, None
        if mask:
            data = _unmask(data, mask)
        return hdr[0] & 0x0f, data

    def send(self, data, opcode=BINARY):
        n = len(data)
        hdr = bytearray([0x80 | opcode])
        if n < 126:
            hdr.append(n)
        elif n < 65536:
            hdr.append(126)
            hdr += struct.pack(">H", n)
        else:
            hdr.append(127)
            hdr += struct.pack(">Q", n)
        with self.lock:
            try:
                self.sock.sendall(bytes(hdr) + data)
                return True
            except Exception:
                return False

    def close(self, code=1000):
        return self.send(struct.pack(">H", code), CLOSE)
