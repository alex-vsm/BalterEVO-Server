import socket, struct, time, hashlib, re, os

HOST = os.environ.get("EVO_HOST", "192.168.1.10")
PORT = int(os.environ.get("EVO_PORT", "5801"))
USER = os.environ.get("EVO_USER", "admin")
PIN  = os.environ.get("EVO_PIN", "")
SESSION_SEC = int(os.environ.get("EVO_SESSION_SEC", "18"))
LOGFILE = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "logs", "evo_waker.log")

STATE = {"woke": False}

CONSULT   = bytes.fromhex("eeeeffff700000000101000000000000000000000101020103010102000000000000000000000000000000000400000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000")
LOGIN_TPL = bytearray.fromhex("eeeeffff3102000005010000000000000000000061646d696e0000000000000000000000000000000000000000000000000000003037343830356435396230396465386166623165363139313863306335353462000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000001000000050000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000004730303238")
KEEPALIVE = bytes.fromhex("eeeeffff340000000100000000000000000000003030303030303030303030303030303030303030303030303030303030303030")
REALPLAY  = bytearray.fromhex("eeeeffff240000002102000000000000000000000300375800000100010097b200000000")
F2302     = bytearray.fromhex("eeeeffff240000002302000000007b580000000003003758040097190100000001000000")
F010A     = [bytes.fromhex(x) for x in [
    "eeeeffff1d000000010a00000100129700000000fa0700000100000000",
    "eeeeffff3c000000010a00000000296300000000a0070000200000000000000000000000000000000000000000000000000000000000000000000000",
    "eeeeffff1d000000010a000000008a5e00000000000800000100000000",
    "eeeeffff1d000000010a00000000a0e100000000f80700000100000000"]]


def md5h(s): return hashlib.md5(s.encode() if isinstance(s, str) else s).hexdigest()
def md5r(s): return hashlib.md5(s.encode() if isinstance(s, str) else s).digest()

def sofia(pw):
    m = md5r(pw); o = ""
    for i in range(0, 16, 2):
        n = (m[i] + m[i + 1]) % 62
        o += chr(48 + n) if n < 10 else chr(55 + n) if n < 36 else chr(61 + n)
    return o

def log(msg):
    line = "%s %s" % (time.strftime("%Y-%m-%d %H:%M:%S"), msg)
    print(line, flush=True)
    try:
        os.makedirs(os.path.dirname(LOGFILE), exist_ok=True)
        open(LOGFILE, "a", encoding="utf-8").write(line + "\n")
    except Exception: pass

def recv_frame(sock):
    hdr = b""
    while len(hdr) < 8:
        c = sock.recv(8 - len(hdr))
        if not c: return None
        hdr += c
    if hdr[:4] != b"\xee\xee\xff\xff": return None
    tl = struct.unpack("<I", hdr[4:8])[0]
    body = b""
    while len(body) < tl - 8:
        c = sock.recv(min(65535, tl - 8 - len(body)))
        if not c: return None
        body += c
    return hdr + body

def extract_sid(login_resp):
    mk = b"\x01\x00\x00\x00\x05\x00\x00\x00\x03\x00"
    i = login_resp.find(mk)
    if i >= 0 and i + 12 <= len(login_resp):
        return login_resp[i + 10:i + 12]
    return login_resp[318:320]

def send_wake_seq(c1, sid):
    c1.sendall(KEEPALIVE)
    f = bytearray(F2302); f[22:24] = sid; c1.sendall(bytes(f))
    for fr in F010A: c1.sendall(fr)

def open_session():
    c1 = socket.create_connection((HOST, PORT), timeout=6)
    c1.sendall(CONSULT)
    r = recv_frame(c1)
    if not r: raise IOError("keine Consult-Antwort")
    m = re.search(rb'LTE[A-Za-z0-9+/]+=*', r)
    if not m: raise IOError("kein Token in Consult-Antwort")
    h = md5h(m.group().decode() + ":" + sofia(PIN))
    login = bytearray(LOGIN_TPL); login[52:84] = h.encode()
    c1.sendall(bytes(login))
    lr = recv_frame(c1)
    if not lr or lr[52:84] != h.encode():
        raise IOError("Login abgelehnt (falsche PIN?)")
    sid = extract_sid(lr)
    send_wake_seq(c1, sid)
    c1.settimeout(0.5)
    try:
        for _ in range(8): recv_frame(c1)
    except Exception: pass
    c2 = socket.create_connection((HOST, PORT), timeout=6)
    rp = bytearray(REALPLAY); rp[22:24] = sid
    c2.sendall(bytes(rp))
    c1.settimeout(0.05); c2.settimeout(0.05)
    return {"c1": c1, "c2": c2, "sid": sid, "born": time.time()}

def _close(s):
    for c in (s["c1"], s["c2"]):
        try: c.close()
        except Exception: pass

def _drain(s):
    for c in (s["c1"], s["c2"]):
        try:
            if c.recv(65535) == b"": raise IOError("Gegenstelle hat geschlossen")
        except socket.timeout: pass

def one_session(deadline, on_event=None):
    s = open_session()
    if not STATE["woke"]:
        log("Sensor geweckt"); STATE["woke"] = True
    c1, c2 = s["c1"], s["c2"]
    buf = b""
    try:
        last_ka = 0
        while time.time() < deadline:
            try:
                if c2.recv(65535) == b"": raise IOError("Gegenstelle hat geschlossen")
            except socket.timeout:
                pass
            try:
                d = c1.recv(65535)
                if d == b"": raise IOError("Gegenstelle hat geschlossen")
                buf += d
            except socket.timeout:
                pass
            if on_event:
                while len(buf) >= 8:
                    if buf[:4] != b"\xee\xee\xff\xff":
                        i = buf.find(b"\xee\xee\xff\xff")
                        buf = buf[i:] if i >= 0 else b""
                        if len(buf) < 8: break
                    tl = struct.unpack("<I", buf[4:8])[0]
                    if tl < 10 or tl > 4_000_000:
                        buf = buf[1:]; continue
                    if len(buf) < tl: break
                    on_event(buf[:tl]); buf = buf[tl:]
            else:
                buf = b""
            now = time.time()
            if now - last_ka >= 5:
                last_ka = now
                c1.sendall(KEEPALIVE); c2.sendall(KEEPALIVE)
            time.sleep(0.05)
    finally:
        _close(s)


if __name__ == "__main__":
    if not PIN:
        raise SystemExit("EVO_PIN (und EVO_HOST) zuerst setzen, z.B. in evo.env")
    log("Standalone-Dauerwecken  %s:%d  user=%s" % (HOST, PORT, USER))
    while True:
        try:
            one_session(time.time() + SESSION_SEC)
        except KeyboardInterrupt:
            break
        except Exception as e:
            STATE["woke"] = False
            log("Fehler: %s" % e); time.sleep(3)
