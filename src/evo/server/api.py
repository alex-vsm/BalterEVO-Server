import json
import os
from email.utils import formatdate
from http.server import BaseHTTPRequestHandler
from urllib.parse import parse_qs, urlparse

from ..config import DOOR_FIELD, WEB
from . import talk, tokens
from .tls import TLSServer
from .websocket import accept_key

BODY_MAX = 65536
WAKE_DEFAULT = 60
WAKE_MAX = 3600
SSE_PING_SEC = 15
FALLBACK_PAGE = "<!doctype html><title>EVO</title><p>intercom.html fehlt."


def load_page():
    try:
        with open(os.path.join(WEB, "intercom.html"), encoding="utf-8") as f:
            return f.read()
    except OSError:
        return FALLBACK_PAGE


def door_field(body):
    try:
        if "field" in body:
            return int(body["field"])
        if body.get("door") == 1:
            return 0
        if body.get("door") == 2:
            return 1
    except (TypeError, ValueError):
        pass
    return DOOR_FIELD


def wake_seconds(body):
    try:
        secs = int(body.get("seconds", WAKE_DEFAULT))
    except (TypeError, ValueError):
        secs = WAKE_DEFAULT
    return max(0, min(secs, WAKE_MAX))


class ApiServer(TLSServer):
    def __init__(self, addr, ssl_ctx, services, token, page):
        self.services = services
        self.token = token
        self.page = page
        super().__init__(addr, ApiHandler, ssl_ctx)


class ApiHandler(BaseHTTPRequestHandler):
    server_version = "EvoServer/1.0"
    protocol_version = "HTTP/1.1"
    timeout = 60

    def log_message(self, *args):
        pass

    @property
    def services(self):
        return self.server.services

    def do_GET(self):
        route = {
            "/": self._page,
            "/intercom": self._page,
            "/index.html": self._page,
            "/api/status": self._status,
            "/api/events": self._events,
            "/api/snapshot": self._snapshot,
            "/api/snapshot.jpg": self._snapshot,
            "/ws/talk": self._talk,
        }.get(self._path())
        if route is None:
            return self._text(404, "404")
        route()

    def do_POST(self):
        body = self._body()
        if body is None:
            self.close_connection = True
            return self._json(413, {"error": "body too large"})
        if not self._authorized():
            return self._unauthorized()
        route = {
            "/api/door/open": self._door,
            "/api/wake": self._wake,
        }.get(self._path())
        if route is None:
            return self._json(404, {"error": "not found"})
        route(body)

    def _path(self):
        return self.path.split("?")[0]

    def _authorized(self):
        query = parse_qs(urlparse(self.path).query)
        auth = self.headers.get("Authorization", "")
        given = (query.get("token", [None])[0]
                 or self.headers.get("X-Auth-Token")
                 or (auth[7:] if auth.startswith("Bearer ") else auth)
                 or None)
        return tokens.matches(given, self.server.token)

    def _unauthorized(self):
        self._json(401, {"error": "unauthorized"})

    def _json(self, code, obj):
        data = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()
        self.wfile.write(data)

    def _text(self, code, body, ctype="text/html; charset=utf-8"):
        data = body.encode() if isinstance(body, str) else body
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _body(self):
        try:
            n = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            n = 0
        if n <= 0:
            return {}
        if n > BODY_MAX:
            return None
        raw = self.rfile.read(n)
        try:
            obj = json.loads(raw or b"{}")
        except ValueError:
            return {}
        return obj if isinstance(obj, dict) else {}

    def _page(self):
        if not self._authorized():
            return self._text(401, "401 - Token noetig (?token=...)")
        self._text(200, self.server.page)

    def _status(self):
        if not self._authorized():
            return self._unauthorized()
        s = self.services
        st = s.wake.status()
        st["rtsp"] = s.rtsp.info()
        st["snapshot_age"] = s.snapshots.age()
        st.update(s.ring.status())
        self._json(200, st)

    def _events(self):
        if not self._authorized():
            return self._unauthorized()
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Connection", "close")
        self.end_headers()
        sub = self.services.ring.subscribe()
        queue, event = sub
        try:
            self._sse(b": ok\n\n")
            while True:
                if event.wait(SSE_PING_SEC):
                    event.clear()
                    while queue:
                        self._sse(("data: %s\n\n" % queue.pop(0)).encode())
                else:
                    self._sse(b": ping\n\n")
        except Exception:
            pass
        finally:
            self.services.ring.unsubscribe(sub)

    def _sse(self, data):
        self.wfile.write(data)
        self.wfile.flush()

    def _snapshot(self):
        if not self._authorized():
            return self._unauthorized()
        img, ts = self.services.snapshots.latest
        if not img:
            return self._json(503, {"error": "kein Standbild (kein aktiver Stream)"})
        self.send_response(200)
        self.send_header("Content-Type", "image/jpeg")
        self.send_header("Content-Length", str(len(img)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Last-Modified", formatdate(ts, usegmt=True))
        self.send_header("X-Snapshot-Age", str(self.services.snapshots.age()))
        self.end_headers()
        self.wfile.write(img)

    def _talk(self):
        self.close_connection = True
        if not self._authorized():
            return self._text(401, "401")
        key = self.headers.get("Sec-WebSocket-Key")
        if not key or self.headers.get("Upgrade", "").lower() != "websocket":
            return self._text(400, "400 - WebSocket erwartet")
        self.send_response(101)
        self.send_header("Upgrade", "websocket")
        self.send_header("Connection", "Upgrade")
        self.send_header("Sec-WebSocket-Accept", accept_key(key))
        self.end_headers()
        talk.serve(self.connection, self.services.wake, self.services.ring)

    def _door(self, body):
        field = door_field(body)
        if not 0 <= field <= 0xFFFF:
            return self._json(400, {"ok": False, "error": "field ungueltig", "field": field})
        ok = self.services.door.open(field)
        self._json(200 if ok else 502, {"ok": ok, "field": field})

    def _wake(self, body):
        secs = wake_seconds(body)
        self.services.wake.wake_for(secs)
        self._json(200, {"ok": True, "wake_seconds": secs})
