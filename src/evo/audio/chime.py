import io
import math
import struct
import wave
from functools import lru_cache

from ..config import GONG_REPEAT

RATE = 22050
LEAD = 0.4
PERIOD = 2.2
LENGTH = 3.2
TONES = ((659.25, 0.0), (523.25, 0.6))
PEAK = 29000
MAX_REPEAT = 10


@lru_cache(maxsize=1)
def _dingdong():
    n = int(RATE * LENGTH)
    mix = [0.0] * n
    for freq, start in TONES:
        s0 = int(start * RATE)
        for i in range(s0, n):
            t = (i - s0) / RATE
            attack = min(1.0, t / 0.005)
            mix[i] += attack * (math.exp(-1.6 * t) * math.sin(2 * math.pi * freq * t)
                                + 0.35 * math.exp(-3.0 * t) * math.sin(4 * math.pi * freq * t)
                                + 0.12 * math.exp(-5.0 * t) * math.sin(6 * math.pi * freq * t))
    return tuple(mix)


@lru_cache(maxsize=None)
def _render(repeat):
    dd = _dingdong()
    lead, period = int(RATE * LEAD), int(RATE * PERIOD)
    mix = [0.0] * (lead + (repeat - 1) * period + len(dd))
    for k in range(repeat):
        offset = lead + k * period
        for i, v in enumerate(dd):
            mix[offset + i] += v
    peak = max(abs(v) for v in mix) or 1.0
    pcm = struct.pack("<%dh" % len(mix), *(int(v / peak * PEAK) for v in mix))
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(RATE)
        w.writeframes(pcm)
    return buf.getvalue()


def chime_wav(repeat=None):
    try:
        repeat = int(GONG_REPEAT if repeat is None else repeat)
    except (TypeError, ValueError):
        repeat = GONG_REPEAT
    return _render(max(1, min(repeat, MAX_REPEAT)))
