import hashlib
import re

CHALLENGE_RE = re.compile(rb"LTE[A-Za-z0-9+/]+=*")


def _md5(data):
    return hashlib.md5(data.encode() if isinstance(data, str) else data)


def sofia(pw):
    m = _md5(pw).digest()
    out = ""
    for i in range(0, 16, 2):
        n = (m[i] + m[i + 1]) % 62
        out += chr(48 + n) if n < 10 else chr(55 + n) if n < 36 else chr(61 + n)
    return out


def challenge(reply):
    m = CHALLENGE_RE.search(reply)
    return m.group().decode() if m else None


def digest(challenge_token, pin):
    return _md5(challenge_token + ":" + sofia(pin)).hexdigest().encode()
