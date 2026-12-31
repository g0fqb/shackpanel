"""Receive audio from the radio's USB sound card: 48 kHz stereo in, 16 kHz stereo out.
On a two-receiver radio left is MAIN and right is SUB."""
import logging
import sys
import threading
import time

import numpy as np

log = logging.getLogger("audio")
RATE_IN, RATE = 48000, 16000
_n = np.arange(96) - 47.5
TAPS = np.sinc(2 * 7000 / RATE_IN * _n) * np.blackman(96)
TAPS = (TAPS / TAPS.sum()).astype(np.float32)


class Decimator:
    """Low-pass then keep every third sample, seamless across blocks (block length must divide by 3)."""

    def __init__(self):
        self.tail = np.zeros((len(TAPS) - 1, 2), np.float32)

    def __call__(self, x):
        x = np.vstack([self.tail, x.astype(np.float32)])
        self.tail = x[-(len(TAPS) - 1):]
        y = np.column_stack([np.convolve(x[:, c], TAPS, "valid")[::3] for c in (0, 1)])
        return np.clip(np.round(y), -32768, 32767).astype("<i2")


_lock, _open = threading.Lock(), set()


class Audio(threading.Thread):
    def __init__(self, device, wanted, on_audio, on_status):
        super().__init__(daemon=True, name="audio")
        self.wanted = wanted
        self.device, self.on_audio, self.on_status = device, on_audio, on_status
        self.heard = 0.0
        self.last, self.stopping, self.glitches = 0.0, False, 0

    def _find(self, sd):
        for i, d in enumerate(sd.query_devices()):
            name = d["name"]
            if sys.platform != "win32":
                if d["max_input_channels"] and self.device.split("- ")[-1].upper() in name.upper():
                    return i
                continue
            if d["max_input_channels"] >= 2 and sd.query_hostapis(d["hostapi"])["name"] == "Windows WASAPI" \
                    and f"({self.device}" in name:
                return i
        raise RuntimeError(f"sound device '{self.device}' not found")

    def _start(self, sd, block):
        """Look for sound devices again, as they come and go with the radios, then start ours. Looking again
        would stop another radio's sound, so that part only happens when nothing is playing."""
        with _lock:
            if not _open:
                sd._terminate()
                sd._initialize()
            i = self._find(sd)
            stream = sd.InputStream(device=i, samplerate=RATE_IN, dtype="int16",
                                    channels=min(2, sd.query_devices(i)["max_input_channels"]),
                                    blocksize=960, latency="low", callback=block)
            try:
                stream.start()
            except Exception:
                stream.close()
                raise
            _open.add(self)
            return stream

    def _stop(self, stream):
        with _lock:
            _open.discard(self)
            stream.close()

    def run(self):
        import sounddevice as sd
        if sys.platform == "win32":
            import ctypes
            ctypes.windll.ole32.CoInitializeEx(None, 0)     # without this only the first radio's sound starts
        said = None
        while not self.stopping:
            if not self.wanted():
                time.sleep(0.3)
                continue
            try:
                dec = Decimator()

                def block(data, frames, when, status):
                    if status:
                        self.glitches += 1
                    self.last = time.monotonic()
                    if data.any():
                        self.heard = self.last
                    self.on_audio(dec(data if data.shape[1] == 2 else np.repeat(data, 2, 1)).tobytes())

                stream = self._start(sd, block)
                try:
                    self.last = self.heard = time.monotonic()
                    said, hushed = None, False
                    log.info("audio running from %s", self.device)
                    self.on_status(True, "")
                    while not self.stopping and self.wanted() and time.monotonic() - self.last < 3:
                        time.sleep(0.25)
                        # a Mac that has not been given permission sends pure silence and no error
                        quiet = sys.platform == "darwin" and time.monotonic() - self.heard > 4
                        if quiet != hushed:
                            hushed = quiet
                            self.on_status(not quiet, "only silence. Open the squelch, or allow Terminal in System Settings, "
                                                      "Privacy & Security, Microphone" if quiet else "")
                finally:
                    self._stop(stream)
                if not self.stopping and self.wanted():
                    raise RuntimeError("sound stopped arriving")
            except Exception as e:
                if str(e) != said:
                    log.warning("audio from %s: %s", self.device, e)
                said = str(e)
                self.on_status(False, said)
                time.sleep(3)
