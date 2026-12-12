import ssl
import time
import urllib.error
import urllib.request

from ..config import WEBHOOK_CA, WEBHOOK_CERT, WEBHOOK_INSECURE, WEBHOOK_KEY, WEBHOOK_URL
from ..logger import log

RETRY_DELAYS = (0, 2, 5)
TIMEOUT = 6


def _context():
    if not WEBHOOK_URL.lower().startswith("https"):
        return None
    ctx = ssl.create_default_context()
    if WEBHOOK_CA:
        ctx.load_verify_locations(WEBHOOK_CA)
    if WEBHOOK_INSECURE:
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
    if WEBHOOK_CERT:
        ctx.load_cert_chain(WEBHOOK_CERT, WEBHOOK_KEY or None)
    return ctx


def post(payload):
    try:
        ctx = _context()
    except Exception as e:
        log("Ring-Webhook-Fehler: %s" % e)
        return
    tries = len(RETRY_DELAYS)
    for n, delay in enumerate(RETRY_DELAYS, 1):
        if delay:
            time.sleep(delay)
        req = urllib.request.Request(WEBHOOK_URL, data=payload.encode(),
                                     headers={"Content-Type": "application/json"}, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=TIMEOUT, context=ctx) as r:
                r.read()
            if n > 1:
                log("Ring-Webhook zugestellt (Versuch %d/%d)" % (n, tries))
            return
        except urllib.error.HTTPError as e:
            e.close()
            if e.code < 500:
                log("Ring-Webhook-Fehler: %s" % e)
                return
            log("Ring-Webhook-Fehler: %s (Versuch %d/%d)" % (e, n, tries))
        except Exception as e:
            log("Ring-Webhook-Fehler: %s (Versuch %d/%d)" % (e, n, tries))
