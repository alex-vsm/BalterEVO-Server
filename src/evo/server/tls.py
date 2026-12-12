import os
import ssl
import subprocess
from http.server import ThreadingHTTPServer

from ..config import CERT, KEY
from ..logger import log

HANDSHAKE_TIMEOUT = 10


def ensure_cert():
    if os.path.exists(CERT) and os.path.exists(KEY):
        return True
    log("Erzeuge self-signed TLS-Zertifikat via openssl")
    try:
        subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes",
                        "-keyout", KEY, "-out", CERT, "-days", "3650", "-subj", "/CN=balter-evo"],
                       check=True, capture_output=True)
        return True
    except Exception as e:
        log("openssl fehlgeschlagen (%s); cert.pem/key.pem bereitstellen oder EVO_CERT/EVO_KEY setzen" % e)
        return False


def server_context():
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.load_cert_chain(CERT, KEY)
    return ctx


class TLSServer(ThreadingHTTPServer):
    allow_reuse_address = True
    daemon_threads = True

    def __init__(self, addr, handler, ssl_ctx):
        self.ssl_ctx = ssl_ctx
        super().__init__(addr, handler)

    def finish_request(self, request, client_address):
        request.settimeout(HANDSHAKE_TIMEOUT)
        try:
            conn = self.ssl_ctx.wrap_socket(request, server_side=True)
        except Exception:
            return
        try:
            conn.settimeout(None)
            self.RequestHandlerClass(conn, client_address, self)
        finally:
            self.shutdown_request(conn)
