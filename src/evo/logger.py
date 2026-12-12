import os
import threading
import time

from .config import LOG_KEEP, LOG_MAX, LOGS


class RotatingLog:
    def __init__(self, path, max_bytes=LOG_MAX, keep=LOG_KEEP):
        self.path = path
        self.max_bytes = max_bytes
        self.keep = keep
        self.lock = threading.Lock()

    def __call__(self, msg):
        line = "%s %s" % (time.strftime("%Y-%m-%d %H:%M:%S"), msg)
        try:
            print(line, flush=True)
        except Exception:
            pass
        with self.lock:
            try:
                os.makedirs(os.path.dirname(self.path), exist_ok=True)
                if self._full():
                    self._rotate()
                with open(self.path, "a", encoding="utf-8") as f:
                    f.write(line + "\n")
            except Exception:
                pass

    def _full(self):
        return (self.max_bytes > 0 and os.path.exists(self.path)
                and os.path.getsize(self.path) >= self.max_bytes)

    def _rotate(self):
        try:
            if self.keep < 1:
                os.remove(self.path)
                return
            for i in range(self.keep - 1, 0, -1):
                src = "%s.%d" % (self.path, i)
                if os.path.exists(src):
                    os.replace(src, "%s.%d" % (self.path, i + 1))
            os.replace(self.path, self.path + ".1")
        except OSError:
            pass


log = RotatingLog(os.path.join(LOGS, "evo_server.log"))
