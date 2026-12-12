import os
import subprocess
import threading
import time

from ..config import (CACHE, CAMERA_RTSP_PORT, FFMPEG, HOST, PIN, SNAP_FPS, SNAP_KEYONLY,
                      SNAP_MIN, SNAP_PERSIST, USER)
from ..logger import log

SNAP_FILE = os.path.join(CACHE, "snapshot.jpg")
SAVE_INTERVAL = 60
BUFFER_MAX = 2_000_000
BUFFER_KEEP = 500_000
JPEG_START = b"\xff\xd8"
JPEG_END = b"\xff\xd9"


def split_jpegs(buf):
    frames = []
    start = buf.find(JPEG_START)
    while start >= 0:
        end = buf.find(JPEG_END, start + 2)
        if end < 0:
            break
        frames.append(buf[start:end + 2])
        start = buf.find(JPEG_START, end + 2)
    return frames, (buf[start:] if start >= 0 else b"")


def _ffmpeg_cmd():
    src = "rtsp://%s:%s@%s:%d/mode=real&idc=1&ids=1" % (USER, PIN, HOST, CAMERA_RTSP_PORT)
    cmd = [FFMPEG, "-nostdin", "-loglevel", "error",
           "-rtsp_transport", "tcp", "-fflags", "nobuffer", "-flags", "low_delay"]
    if SNAP_KEYONLY:
        cmd += ["-skip_frame", "nokey"]
    return cmd + ["-i", src, "-an", "-vf", "fps=%s" % SNAP_FPS, "-q:v", "4",
                  "-f", "image2pipe", "-vcodec", "mjpeg", "-"]


def _stop_proc(proc):
    try:
        proc.terminate()
    except Exception:
        pass
    try:
        proc.wait(timeout=3)
    except Exception:
        try:
            proc.kill()
            proc.wait(timeout=3)
        except Exception:
            pass
    try:
        proc.stdout.close()
    except Exception:
        pass


class Snapshotter:
    def __init__(self):
        self.lock = threading.Lock()
        self.gen = 0
        self.active = False
        self.proc = None
        self.latest = (None, 0.0)
        self.saved_ts = 0.0

    def age(self):
        img, ts = self.latest
        return int(max(0, time.time() - ts)) if img else None

    def load(self):
        if not SNAP_PERSIST:
            return
        try:
            with open(SNAP_FILE, "rb") as f:
                data = f.read()
            if data[:2] == JPEG_START:
                ts = os.path.getmtime(SNAP_FILE)
                self.latest = (data, ts)
                self.saved_ts = ts
        except OSError:
            pass

    def start(self):
        with self.lock:
            if self.active:
                return
            self.active = True
            self.gen += 1
            gen = self.gen
        threading.Thread(target=self._run, args=(gen,), daemon=True).start()

    def stop(self):
        with self.lock:
            self.active = False
            self.gen += 1
            proc, self.proc = self.proc, None
        if proc:
            try:
                proc.terminate()
            except Exception:
                pass

    def _current(self, gen):
        return self.active and self.gen == gen

    def _run(self, gen):
        delay = 2
        while self._current(gen):
            started = time.time()
            if not self._capture(gen) or not self._current(gen):
                break
            delay = 2 if time.time() - started > 30 else min(delay * 2, 30)
            log("Snapshotter: ffmpeg beendet, neuer Versuch in %ds" % delay)
            time.sleep(delay)

    def _capture(self, gen):
        try:
            proc = subprocess.Popen(_ffmpeg_cmd(), stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        except Exception as e:
            log("Snapshotter-Start fehlgeschlagen: %s" % e)
            return False
        with self.lock:
            current = self._current(gen)
            if current:
                self.proc = proc
        if not current:
            _stop_proc(proc)
            return True
        buf = b""
        try:
            while self._current(gen):
                chunk = proc.stdout.read1(65536)
                if not chunk:
                    break
                buf += chunk
                frames, buf = split_jpegs(buf)
                for frame in frames:
                    if SNAP_MIN and len(frame) < SNAP_MIN:
                        continue
                    self.latest = (frame, time.time())
                if len(buf) > BUFFER_MAX:
                    buf = buf[-BUFFER_KEEP:]
                self._save(False)
        except Exception:
            pass
        finally:
            with self.lock:
                if self.proc is proc:
                    self.proc = None
            _stop_proc(proc)
            self._save(True)
        return True

    def _save(self, force):
        if not SNAP_PERSIST:
            return
        img, ts = self.latest
        if not img or ts <= self.saved_ts:
            return
        if not force and ts - self.saved_ts < SAVE_INTERVAL:
            return
        tmp = SNAP_FILE + ".tmp"
        try:
            os.makedirs(CACHE, exist_ok=True)
            with open(tmp, "wb") as f:
                f.write(img)
            os.replace(tmp, SNAP_FILE)
            os.utime(SNAP_FILE, (ts, ts))
            self.saved_ts = ts
        except OSError as e:
            log("Standbild speichern fehlgeschlagen: %s" % e)
