"""Icom CI-V framing and number formats. No I/O here."""
CONTROLLER = 0xE0
MODES = {0: "LSB", 1: "USB", 2: "AM", 3: "CW", 4: "RTTY", 5: "FM", 7: "CW-R", 8: "RTTY-R", 0x12: "PSK", 0x13: "PSK-R",
         0x17: "DV", 0x22: "DD"}
MODE_CODES = {v: k for k, v in MODES.items()}


def frame(addr, body):
    return bytes([0xFE, 0xFE, addr, CONTROLLER]) + bytes(body) + b"\xfd"


def take_frames(buf):
    """Remove complete frames from a bytearray; return (to, from, body) tuples."""
    out = []
    while True:
        s = buf.find(b"\xfe\xfe")
        if s < 0:
            del buf[:-1]            # keep a possible lone FE
            return out
        e = buf.find(b"\xfd", s)
        if e < 0:
            del buf[:s]
            if len(buf) > 4096:     # line noise, never a real frame
                buf.clear()
            return out
        raw = bytes(buf[s:e])
        del buf[:e + 1]
        raw = raw[raw.rfind(b"\xfe\xfe") + 2:]   # drop a frame cut short by a new one
        if len(raw) >= 3:
            out.append((raw[0], raw[1], raw[2:]))


def bcd(value, size):
    """Big-endian BCD, as used by levels."""
    return bytes.fromhex(str(int(value)).zfill(size * 2))


def unbcd(data):
    return int(data.hex())          # ValueError when not decimal


def freq_bytes(hz):
    return bcd(hz, 5)[::-1]


def freq_value(data):
    return unbcd(bytes(data)[::-1])


class ScopeAssembler:
    """Joins the numbered pieces of a sweep that arrive over USB."""

    def __init__(self):
        self.parts = {}

    def add(self, body):
        """body starts 27 00. Returns (receiver, lo_hz, hi_hz, out_of_range, points) or None."""
        rx, seq, total = body[2], unbcd(body[3:4]), unbcd(body[4:5])
        data = body[5:]
        if seq == 1:
            mode, a, b = data[0], freq_value(data[1:6]), freq_value(data[6:11])
            lo, hi = (max(0, a - b), a + b) if mode == 0 else (a, b)
            self.parts[rx] = [1, lo, hi, data[11], bytearray(data[12:])]
        else:
            cur = self.parts.get(rx)
            if not cur or seq != cur[0] + 1:   # a piece went missing: wait for the next sweep
                self.parts.pop(rx, None)
                return None
            cur[0] = seq
            cur[4] += data
        if seq == total:
            _, lo, hi, oor, pts = self.parts.pop(rx)
            return rx, lo, hi, oor, bytes(pts)
        return None
