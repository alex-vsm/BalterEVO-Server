import errno
import os
import threading
import time

from .audio.chime import chime_wav
from .config import (BINDS, HOST, HTTPS_PORT, MEDIA_PORT, MODE, PIN, PORT, RING_ENABLE, RTSP_PORT,
                     SECRETS, USER)
from .device.door import Door
from .logger import log
from .server import tls, tokens
from .server.api import ApiServer, load_page
from .server.media import MediaServer
from .server.rtsp import RtspRegistry, RtspServer
from .services.ring import RingListener
from .services.snapshots import Snapshotter
from .services.wake import Wake

BIND_RETRY = 2


class Services:
    def __init__(self):
        self.snapshots = Snapshotter()
        self.wake = Wake(self.snapshots)
        self.rtsp = RtspRegistry(self.wake)
        self.ring = RingListener(self.wake, self.rtsp)
        self.door = Door(self.wake, self.ring)

    def start(self):
        self.snapshots.load()
        _spawn(self.wake.loop, self.ring)
        if RING_ENABLE:
            _spawn(self.ring.loop)


def _spawn(target, *args):
    threading.Thread(target=target, args=args, daemon=True).start()


def _serve(label, addr, port, server, suffix):
    _spawn(server.serve_forever)
    log("%-11s %s:%d%s" % (label, addr, port, suffix))


def _serve_later(label, addr, port, factory, suffix):
    while True:
        time.sleep(BIND_RETRY)
        try:
            server = factory((addr, port))
        except Exception as e:
            if getattr(e, "errno", None) == errno.EADDRNOTAVAIL:
                continue
            log("%s %s:%d fehlgeschlagen: %s" % (label, addr, port, e))
            return
        _serve(label, addr, port, server, suffix)
        return


def _listen(label, port, factory, suffix=""):
    usable = 0
    for addr in BINDS:
        try:
            server = factory((addr, port))
        except Exception as e:
            # Beim Booten fehlen LAN-, VPN- oder Docker-Adressen oft noch.
            if getattr(e, "errno", None) == errno.EADDRNOTAVAIL:
                log("%s %s:%d wartet, Adresse noch nicht vorhanden" % (label, addr, port))
                _spawn(_serve_later, label, addr, port, factory, suffix)
                usable += 1
            else:
                log("%s %s:%d fehlgeschlagen: %s" % (label, addr, port, e))
            continue
        _serve(label, addr, port, server, suffix)
        usable += 1
    return usable


def _start_api(services):
    if not tls.ensure_cert():
        log("Kein TLS-Zertifikat -> HTTPS-API deaktiviert (RTSP + Wake laufen weiter)")
        return True
    ctx = tls.server_context()
    token = tokens.load()
    page = load_page()
    if not _listen("HTTPS-API", HTTPS_PORT, lambda addr: ApiServer(addr, ctx, services, token, page)):
        log("Keine HTTPS-Bindung moeglich - Abbruch")
        return False
    log("Intercom https://<host>:%d/?token=<TOKEN>" % HTTPS_PORT)
    return True


def main():
    os.makedirs(SECRETS, exist_ok=True)
    if not PIN:
        log("WARNUNG: EVO_PIN nicht gesetzt - Login/Tuer/Talk schlagen fehl. evo.env anlegen.")
    log("Balter EVO Server  Ziel=%s:%d user=%s mode=%s" % (HOST, PORT, USER, MODE))
    log("API-Token in " + tokens.source())

    services = Services()
    services.start()
    _listen("RTSP-Proxy", RTSP_PORT, lambda addr: RtspServer(addr, services.rtsp))
    if MEDIA_PORT > 0:
        chime_wav()
        _listen("Medien-HTTP", MEDIA_PORT, MediaServer, " (Gong: /gong.wav)")
    if not _start_api(services):
        return
    try:
        while True:
            time.sleep(3600)
    except KeyboardInterrupt:
        log("gestoppt")
