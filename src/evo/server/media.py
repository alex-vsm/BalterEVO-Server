import hashlib
import os
import re
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

from ..audio.chime import chime_wav
from ..config import MEDIA

GONG = "gong.wav"
RANGE_RE = re.compile(r"bytes=(\d*)-(\d*)$")
MEDIA_TYPES = {".mp3": "audio/mpeg", ".wav": "audio/wav", ".ogg": "audio/ogg", ".oga": "audio/ogg",
               ".opus": "audio/ogg", ".m4a": "audio/mp4", ".aac": "audio/aac", ".flac": "audio/flac"}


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
    if name == GONG:
        return chime_wav((query or {}).get("n", [None])[0]), ctype
    return None, None


def byte_range(header, size):
    m = RANGE_RE.match(header.strip())
    if not m or not (m.group(1) or m.group(2)):
        return 0, size - 1, False
    if m.group(1):
        start = int(m.group(1))
        end = min(int(m.group(2)), size - 1) if m.group(2) else size - 1
    else:
        start = max(0, size - int(m.group(2)))
        end = size - 1
    return start, end, True


class MediaHandler(BaseHTTPRequestHandler):
    server_version = "EvoServer/1.0"
    protocol_version = "HTTP/1.1"
    timeout = 30

    def log_message(self, *args):
        pass

    def do_GET(self):
        self._serve(True)

    def do_HEAD(self):
        self._serve(False)

    def _empty(self, code, headers=None):
        self.send_response(code)
        for name, value in (headers or {}).items():
            self.send_header(name, value)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def _serve(self, with_body):
        url = urlparse(self.path)
        data, ctype = media_file(url.path.lstrip("/"), parse_qs(url.query))
        if data is None:
            return self._empty(404)
        etag = '"%s"' % hashlib.md5(data).hexdigest()
        if self.headers.get("If-None-Match") == etag and not self.headers.get("Range"):
            return self._empty(304, {"ETag": etag})
        size = len(data)
        start, end, partial = byte_range(self.headers.get("Range", ""), size)
        if partial and start > end:
            return self._empty(416, {"Content-Range": "bytes */%d" % size})
        self.send_response(206 if partial else 200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(end - start + 1))
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("ETag", etag)
        self.send_header("Access-Control-Allow-Origin", "*")
        if partial:
            self.send_header("Content-Range", "bytes %d-%d/%d" % (start, end, size))
        self.end_headers()
        if with_body:
            self.wfile.write(data[start:end + 1])


class MediaServer(ThreadingHTTPServer):
    allow_reuse_address = True
    daemon_threads = True

    def __init__(self, addr):
        super().__init__(addr, MediaHandler)
