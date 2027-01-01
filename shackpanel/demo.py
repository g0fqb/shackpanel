"""A pretend IC-7610 for tests and for trying the panel with no radio."""
import random
import time

from . import civ
from .models import MODELS


class FakePort:
    def __init__(self, model="IC-7610"):
        self.vhf, addr = model == "IC-9700", MODELS[model]["addr"]
        self.addr, self.rx, self.out, self.sent = addr, bytearray(), bytearray(), []
        self.freq, self.mode = [14_236_000, 50_312_500], [[1, 1, 2], [1, 0, 2]]
        if self.vhf:
            self.freq, self.other = [144_174_000, 144_300_000], [432_200_000, 433_000_000]
        self.ab, self.sel = MODELS[model]["ab"], 0
        self.baudrate = 115200
        self.vals = {b"\x14\x02": 255, b"\x14\x03": 0, b"\x14\x06": 88, **{bytes([0x14, c]): 128 for c in (1, 7, 8, 9, 0x0D, 0x12)}}
        self.small = {b"\x11": 0, b"\x16\x02": 1, b"\x16\x12": 2, b"\x16\x22": 0, b"\x16\x40": 0, b"\x16\x41": 0,
                      b"\x16\x48": 0, b"\x16\x57": 1, b"\x16\x65": 0, b"\x21\x01": 0, b"\x1a\x03": 28,
                      b"\x27\x14\x00": 0, b"\x27\x16\x00": 1, b"\x27\x1a\x00": 0}
        if self.vhf: self.small[b"\x16\x4a"] = 0
        else: self.small[b"\x16\x4e"] = 0; self.vals[b"\x14\x13"] = 128
        self.raw = {b"\x21\x00": bytes(3), b"\x27\x19\x00": bytes(3)}
        self.asleep, self.cold, self.boots, self.standby, self.sleep = False, False, 0, 1, b"\x1a\x05" + MODELS[model]["sleep"]
        self.scope_on = True
        self.span, self.scope, self.tx, self.dead, self.next = 50_000, False, 0, False, 0

    def write(self, data):
        if self.dead:
            raise OSError("unplugged")
        self.rx += data
        for to, frm, body in civ.take_frames(self.rx):
            self.sent.append(body)
            if self.asleep:
                if body == b"\x18\x01":
                    self.asleep, self.cold, self.boots = False, False, time.monotonic() + 3
                elif not self.cold:
                    self._reply(b"\xfa")         # as a real IC-7610 and IC-9700 do in standby
                continue
            if time.monotonic() < self.boots:
                continue
            self._reply(self._handle(body))
            if body == b"\x18\x00":
                self.asleep = True

    def _reply(self, body, to=0xE0):
        self.out += bytes([0xFE, 0xFE, to, self.addr]) + body + b"\xfd"

    def _handle(self, b):
        ok, k = b"\xfb", b[:2]
        if b == self.sleep: return b + bytes([self.standby])
        if b == b"\x18\x00": self.scope = False; return ok
        if b == b"\x03": return b + civ.freq_bytes(self.freq[0])
        if b[0] == 0x25:
            if len(b) == 2: return b + civ.freq_bytes(self.freq[b[1]])
            hz = civ.freq_value(b[2:])
            if self.vhf and hz // 10**8 == self.other[0] // 10**8: return b"\xfa"
            self.freq[b[1]] = hz; return ok
        if b[0] == 0x26:
            if len(b) == 2: return b + bytes(self.mode[b[1]])
            self.mode[b[1]] = list(b[2:]); return ok
        if b in (b"\x07\x00", b"\x07\x01") and self.ab:
            if b[1] != self.sel: self.freq.reverse(); self.mode.reverse(); self.sel = b[1]
            return ok
        if b == bytes([7, 0xA0 if self.ab else 0xB1]): self.freq[1] = self.freq[0]; self.mode[1] = list(self.mode[0]); return ok
        if b == b"\x07\xb0" and self.vhf: self.freq, self.other = self.other, self.freq; return ok
        if b == b"\x07\xb0": self.freq.reverse(); self.mode.reverse(); return ok
        if b == b"\x15\x02": return b + civ.bcd(random.randint(60, 110), 2)
        if b == b"\x1c\x00": return b + bytes([self.tx])
        if k == b"\x1a\x01" and self.vhf:
            return b + civ.freq_bytes({1: 144_195_180, 2: 432_222_000, 3: 1_296_200_000}[b[2]]) + bytes([1, 2, 0]) + bytes(6)
        if k == b"\x1a\x01": return b + civ.freq_bytes(7_133_840) + bytes([0, 2, 0]) + bytes(6)
        if k == b"\x27\x10":
            if len(b) == 2: return b + bytes([self.scope_on])
            self.scope_on = bool(b[2]); return ok
        if k == b"\x27\x11":
            if len(b) == 2: return b + bytes([self.scope])
            self.scope = bool(b[2]); return ok
        if k == b"\x27\x15":
            if len(b) == 3: return b + civ.freq_bytes(self.span)
            self.span = civ.freq_value(b[3:]); return ok
        if k == b"\x1a\x03" and self.mode[0][0] == 5: return b"\xfa"
        for c in self.raw:
            if b.startswith(c):
                if b == c: return b + self.raw[c]
                self.raw[c] = b[len(c):]; return ok
        if k in self.vals:
            if len(b) == 2: return b + civ.bcd(self.vals[k], 2)
            self.vals[k] = civ.unbcd(b[2:]); return ok
        for c in self.small:
            if b.startswith(c):
                if b == c: return b + civ.bcd(self.small[c], 1)
                self.small[c] = civ.unbcd(b[len(c):]); return ok
        return b"\xfa"

    def _sweep(self):
        c, pts = self.freq[0], []
        for i in range(689):
            hz = c - self.span + i * 2 * self.span / 688
            v = random.randint(8, 28)
            for s, h in ((14_230_000, 120), (14_236_000, 90), (14_262_000, 60), (7_133_000, 110), (7_150_000, 70), (144_174_000, 100), (432_230_000, 90)):
                if 0 < hz - s < 2600: v = max(v, int(h * random.uniform(.4, 1)))
            pts.append(v)
        self._reply(b"\x27\x00\x00\x01\x15\x00" + civ.freq_bytes(c) + civ.freq_bytes(self.span) + b"\x00")
        for n in range(14):
            self._reply(b"\x27\x00\x00" + civ.bcd(n + 2, 1) + b"\x15" + bytes(pts[n * 50:n * 50 + 50]))

    @property
    def in_waiting(self):
        if self.dead: raise OSError("unplugged")
        if self.scope and self.scope_on and time.monotonic() > self.next:
            self.next = time.monotonic() + .12
            self._sweep()
        return len(self.out)

    def read(self, n):
        if self.dead: raise OSError("unplugged")
        if not self.out: time.sleep(.002)
        d = bytes(self.out[:n]); del self.out[:n]; return d

    def close(self): pass
