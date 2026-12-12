import os
import re

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def load_env(path):
    try:
        with open(path, encoding="utf-8-sig", errors="replace") as f:
            lines = f.read().splitlines()
    except OSError:
        return
    for raw in lines:
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[7:].lstrip()
        key, sep, val = line.partition("=")
        key = key.strip()
        if not sep or not key:
            continue
        val = val.strip()
        q = val[:1]
        if q in ("'", '"') and q in val[1:]:
            val = val[1:val.index(q, 1)]
        else:
            val = re.split(r"\s+#", val, maxsplit=1)[0].rstrip()
        os.environ.setdefault(key, val)


def _str(name, default=""):
    return os.environ.get(name, default).strip()


def _int(name, default):
    return int(os.environ.get(name, str(default)))


def _float(name, default):
    return float(os.environ.get(name, str(default)))


def _flag(name, default):
    return os.environ.get(name, default) != "0"


load_env(os.path.join(ROOT, "evo.env"))

WEB = os.path.join(ROOT, "web")
SECRETS = os.path.join(ROOT, "secrets")
LOGS = os.path.join(ROOT, "logs")
CACHE = os.path.join(ROOT, "cache")
MEDIA = os.path.join(ROOT, "media")

HOST = _str("EVO_HOST", "192.168.1.10")
PORT = _int("EVO_PORT", 5801)
USER = _str("EVO_USER", "admin")
PIN = _str("EVO_PIN")
CAMERA_RTSP_PORT = 554

MODE = _str("EVO_MODE", "ondemand").lower()
BINDS = [b.strip() for b in _str("EVO_BIND", "0.0.0.0").split(",") if b.strip()] or ["0.0.0.0"]
HTTPS_PORT = _int("EVO_HTTPS_PORT", 8443)
RTSP_PORT = _int("EVO_RTSP_PORT", 8554)
MEDIA_PORT = _int("EVO_MEDIA_PORT", 0)
TOKEN = _str("EVO_TOKEN")
CERT = _str("EVO_CERT") or os.path.join(SECRETS, "cert.pem")
KEY = _str("EVO_KEY") or os.path.join(SECRETS, "key.pem")

SESSION_SEC = _int("EVO_SESSION_SEC", 18)
GRACE = _int("EVO_GRACE", 8)
RTSP_IDLE = _int("EVO_RTSP_IDLE", 20)
TALK_MAX = _int("EVO_TALK_MAX", 300)

DOOR_FIELD = _int("EVO_DOOR_FIELD", 1)
DOOR_SETTLE = _float("EVO_DOOR_WAKE_SETTLE", 1.2)
GONG_REPEAT = _int("EVO_GONG_REPEAT", 3)

RING_ENABLE = _flag("EVO_RING", "1")
RING_DEDUP = _float("EVO_RING_DEDUP", 8)
RING_HOLD = _int("EVO_RING_HOLD", 0)
WEBHOOK_URL = _str("EVO_RING_WEBHOOK")
WEBHOOK_CERT = _str("EVO_RING_WEBHOOK_CERT")
WEBHOOK_KEY = _str("EVO_RING_WEBHOOK_KEY")
WEBHOOK_CA = _str("EVO_RING_WEBHOOK_CA")
WEBHOOK_INSECURE = _flag("EVO_RING_WEBHOOK_INSECURE", "0")

FFMPEG = _str("EVO_FFMPEG", "ffmpeg")
SNAP_FPS = _str("EVO_SNAP_FPS", "1")
SNAP_MIN = _int("EVO_SNAP_MIN_BYTES", 8000)
SNAP_KEYONLY = _flag("EVO_SNAP_KEYONLY", "0")
SNAP_PERSIST = _flag("EVO_SNAP_PERSIST", "1")

LOG_MAX = _int("EVO_LOG_MAX_KB", 1024) * 1024
LOG_KEEP = _int("EVO_LOG_KEEP", 3)
