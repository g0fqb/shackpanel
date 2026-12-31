"""Sound for other programs: plays a network radio's MAIN receiver into a virtual audio cable, which WSJT-X, JTDX and
so on then use as their sound input. The cable is VB-CABLE on Windows or BlackHole on a Mac.

Sound comes in 16 kHz blocks at the radio's pace, with network jitter, and leaves at 48 kHz at this computer's pace.
A short store covers the jitter, and the speed is trimmed very slightly to keep that store level.
"""
import logging
import sys
import threading
import time

import numpy as np

from .audio import TAPS, _lock, _open, refresh

log = logging.getLogger("cable")
RATE = 48000
TARGET, MOST = 0.25, 1.0            # seconds of sound to hold: normally, and before throwing some away
TRIM = 0.0005                       # largest speed change, 1 Hz in 2000
VIRTUAL = ("cable", "blackhole", "loopback", "virtual", "voicemeeter")


def cables(sd):
    """Virtual cables that sound can be played into, as {our end: (device number, what the other program picks)}."""
    found = {}
    for i, d in enumerate(sd.query_devices()):
        name = d["name"]
        if d["max_output_channels"] < 1 or not any(v in name.lower() for v in VIRTUAL) or "16ch" in name:
            continue
        if sys.platform == "win32" and sd.query_hostapis(d["hostapi"])["name"] != "Windows WASAPI":
            continue
        found[name] = (i, name.replace(" Input", " Output"))
    return found


def list_cables():
    """For the Radios page: [{ours, theirs}]."""
    try:
        import sounddevice as sd
        with _lock:
            refresh(sd)
            return [{"ours": k, "theirs": v[1]} for k, v in cables(sd).items()]
    except Exception as e:
        log.warning("could not list sound devices: %s", e)
        return []


class Stretch:
    """16 kHz to 48 kHz with a finely adjustable speed, seamless across blocks."""

    def __init__(self):
        self.tail = np.zeros(len(TAPS) - 1, np.float32)
        self.hist, self.pos = np.zeros(3), 1.0

    def __call__(self, x, speed=1.0):
        up = np.zeros(len(x) * 3, np.float32)
        up[::3] = x
        up = np.concatenate([self.tail, up])
        self.tail = up[-(len(TAPS) - 1):]
        y = np.concatenate([self.hist, np.convolve(up, TAPS * 3, "valid")])
        # four-point curve through the samples each side of every wanted moment
        n = max(0, int(np.ceil((len(y) - 2 - self.pos) / speed)))
        at = self.pos + np.arange(n) * speed
        i = at.astype(int)
        f = at - i
        a, b, c, d = y[i - 1], y[i], y[i + 1], y[i + 2]
        out = -f * (f - 1) * (f - 2) / 6 * a + (f + 1) * (f - 1) * (f - 2) / 2 * b \
            - (f + 1) * f * (f - 2) / 2 * c + (f + 1) * f * (f - 1) / 6 * d
        self.pos += n * speed - (len(y) - 3)
        self.hist = y[-3:]
        return np.clip(np.round(out), -32768, 32767).astype("<i2")


class Store:
    """Between the radio's pace (put) and this computer's (take)."""

    def __init__(self):
        self.lock, self.stretch = threading.Lock(), Stretch()
        self.buf, self.filling, self.level, self.speed = np.zeros(0, "<i2"), True, TARGET, 1.0
        self.gaps = self.dropped = 0

    def put(self, stereo):
        """16 kHz stereo bytes. MAIN is on the left."""
        x = np.frombuffer(stereo, "<i2")[::2]
        y = self.stretch(x, self.speed)
        with self.lock:
            self.buf = np.concatenate([self.buf, y])
            held = len(self.buf) / RATE
            if held > MOST:
                self.buf = self.buf[-int(TARGET * RATE):]
                self.dropped += 1
                self.level = held = TARGET
            if not self.filling:        # follow the average level, not each block
                self.level += (held - self.level) * min(1, len(y) / RATE / 5)
                self.speed = 1 + max(-TRIM, min(TRIM, (self.level - TARGET) * 0.01))

    def take(self, n):
        out = np.zeros(n, "<i2")
        with self.lock:
            if self.filling and len(self.buf) < TARGET * RATE:
                return out
            self.filling = False
            got = self.buf[:n]
            self.buf = self.buf[n:]
            out[:len(got)] = got
            if len(got) < n:            # ran dry: build the store up again
                self.filling, self.level = True, TARGET
                self.gaps += 1
        return out


class Cable(threading.Thread):
    """Holds the cable open while sound is arriving."""

    def __init__(self, device):
        super().__init__(daemon=True, name="cable")
        self.device, self.stopping, self.problem = device, False, ""
        self.store, self.fed, self.playing = None, -1e9, False

    def status(self):
        return self.problem or ("playing" if self.playing else "ready")

    def feed(self, stereo):
        self.fed = time.monotonic()
        store = self.store
        if store:
            store.put(stereo)

    def _flowing(self):
        return not self.stopping and time.monotonic() - self.fed < 3

    def _start(self, sd, store):
        def block(out, frames, when, status):
            self.pulled = time.monotonic()
            out[:] = store.take(frames)[:, None]
        with _lock:
            refresh(sd)
            found = cables(sd).get(self.device)
            if not found:
                raise RuntimeError("not found on this computer")
            extra = sd.WasapiSettings(auto_convert=True) if sys.platform == "win32" else None
            stream = sd.OutputStream(device=found[0], samplerate=RATE, channels=2, dtype="int16", blocksize=480,
                                     latency="high", callback=block, extra_settings=extra)
            try:
                stream.start()
            except Exception:
                stream.close()
                raise
            _open.add(self)
            return stream

    def run(self):
        import sounddevice as sd
        if sys.platform == "win32":
            import ctypes
            ctypes.windll.ole32.CoInitializeEx(None, 0)
        while not self.stopping:
            if not self._flowing():
                time.sleep(0.1)
                continue
            try:
                self.pulled, store = time.monotonic(), Store()
                stream = self._start(sd, store)
                self.store, self.playing, self.problem = store, True, ""
                log.info("sound running into %s", self.device)
                try:
                    while self._flowing() and time.monotonic() - self.pulled < 3:
                        time.sleep(0.1)
                finally:
                    self.store, self.playing = None, False
                    with _lock:
                        _open.discard(self)
                        stream.close()
                    log.info("sound into %s stopped, %d gaps, %d skips", self.device, store.gaps, store.dropped)
                if self._flowing():
                    raise RuntimeError("stopped taking sound")
            except Exception as e:
                if str(e) != self.problem:
                    log.warning("%s: %s", self.device, e)
                self.problem = str(e) or type(e).__name__
                end = time.monotonic() + 3
                while not self.stopping and time.monotonic() < end:
                    time.sleep(0.1)

    def stop(self):
        self.stopping = True
