import struct

MAGIC = b"\xee\xee\xff\xff"
HEADER_SIZE = 8
MIN_FRAME = 10
MAX_FRAME = 4_000_000
RECV_SIZE = 262144


def build(cmd, body):
    content = cmd + body
    return MAGIC + struct.pack("<I", HEADER_SIZE + len(content)) + content


def command(frame):
    return frame[HEADER_SIZE:MIN_FRAME]


def recv_frame(sock):
    hdr = b""
    while len(hdr) < HEADER_SIZE:
        chunk = sock.recv(HEADER_SIZE - len(hdr))
        if not chunk:
            return None
        hdr += chunk
    if hdr[:4] != MAGIC:
        return None
    total = struct.unpack("<I", hdr[4:8])[0]
    body = b""
    while len(body) < total - HEADER_SIZE:
        chunk = sock.recv(min(65535, total - HEADER_SIZE - len(body)))
        if not chunk:
            return None
        body += chunk
    return hdr + body


class FrameBuffer:
    def __init__(self):
        self.buf = bytearray()

    def feed(self, data):
        b = self.buf
        b += data
        frames = []
        while len(b) >= HEADER_SIZE:
            if b[:4] != MAGIC:
                i = b.find(MAGIC)
                if i < 0:
                    del b[:len(b) - 3]
                    break
                del b[:i]
                if len(b) < HEADER_SIZE:
                    break
            total = struct.unpack_from("<I", b, 4)[0]
            if total < MIN_FRAME or total > MAX_FRAME:
                del b[:1]
                continue
            if len(b) < total:
                break
            frames.append(bytes(b[:total]))
            del b[:total]
        return frames
