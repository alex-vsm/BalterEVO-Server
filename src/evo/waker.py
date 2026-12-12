import os
import time

from .config import HOST, LOGS, PIN, PORT, SESSION_SEC, USER
from .device.session import open_session
from .logger import RotatingLog

log = RotatingLog(os.path.join(LOGS, "evo_waker.log"))


def main():
    if not PIN:
        raise SystemExit("EVO_PIN (und EVO_HOST) zuerst setzen, z.B. in evo.env")
    log("Standalone-Dauerwecken  %s:%d  user=%s" % (HOST, PORT, USER))
    woke = False
    try:
        while True:
            deadline = time.time() + SESSION_SEC
            try:
                session = open_session()
                if not woke:
                    log("Sensor geweckt")
                    woke = True
                session.run(deadline)
            except Exception as e:
                woke = False
                log("Fehler: %s" % e)
                time.sleep(3)
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
