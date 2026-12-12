import hmac
import os
import secrets

from ..config import SECRETS, TOKEN
from ..logger import log

TOKEN_FILE = os.path.join(SECRETS, "evo_token.txt")


def source():
    return "EVO_TOKEN-Env" if TOKEN else TOKEN_FILE


def load():
    if TOKEN:
        return TOKEN
    if os.path.exists(TOKEN_FILE):
        with open(TOKEN_FILE) as f:
            token = f.read().strip()
        if token:
            return token
    token = secrets.token_urlsafe(24)
    os.makedirs(SECRETS, exist_ok=True)
    with open(TOKEN_FILE, "w") as f:
        f.write(token + "\n")
    log("API-Token erzeugt -> " + TOKEN_FILE)
    return token


def matches(given, expected):
    return given is not None and hmac.compare_digest(given.encode("utf-8", "replace"), expected.encode())
