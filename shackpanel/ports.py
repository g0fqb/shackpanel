"""Virtual COM ports: lets WSJT-X, JTDX, loggers and so on use the radio while the panel has it.

Each uses one end of a com0com pair and believes it is talking to the radio. RECEIVE ONLY: a command is passed on
only if allowed() knows it. Keying, sending CW or voice, power and menu changes are answered "no" and never sent.
"""
import logging
import sys
import threading
import time

from . import civ

log = logging.getLogger("ports")
NO, YES = b"\xfa", b"\xfb"
QUIET = 30                          # seconds without a word before a program counts as gone

READ1 = {b"\x02", b"\x03", b"\x04", b"\x07", b"\x0f", b"\x10", b"\x11"}
SETS = {0x05: (6, 6), 0x06: (2, 3), 0x25: (7, 7), 0x26: (3, 5), 0x0F: (2, 2), 0x10: (2, 2), 0x11: (2, 2), 0x21: (3, 5)}
VFO = {0x00, 0x01, 0xA0, 0xB0, 0xC0, 0xC1, 0xC2, 0xD0, 0xD1, 0xD2}


def allowed(b):
    """None = never pass this on, "read" = changes nothing, "set" = changes receive settings."""
    if not b:
        return None
    if b in READ1 or (len(b) == 2 and b[0] in (0x14, 0x15, 0x16, 0x19, 0x1B, 0x21, 0x25, 0x26)) \
            or b in (b"\x1c\x00", b"\x1c\x01", b"\x1c\x02", b"\x1c\x03", b"\x1a\x03", b"\x1a\x04", b"\x1a\x06") \
            or (b[:2] == b"\x1a\x05" and len(b) == 4) or b in (b"\x07\xd2", b"\x07\xc2"):
        return "read"
    if b[0] == 0x07 and len(b) in (2, 3) and b[1] in VFO:
        return "set"
    if b[0] in SETS and SETS[b[0]][0] <= len(b) <= SETS[b[0]][1]:
        return "set"
    if (b[:2] == b"\x1a\x06" and len(b) in (3, 4)) or (b[:2] == b"\x1a\x03" and len(b) == 3):    # data mode, filter width
        return "set"
    if b[0] == 0x14 and b[1] in (0x01, 0x02, 0x03, 0x06, 0x07, 0x08, 0x09, 0x0D, 0x12, 0x13) and len(b) == 4:
        return "set"
    if b[0] == 0x16 and b[1] in (0x02, 0x12, 0x22, 0x40, 0x41, 0x48, 0x4E, 0x57, 0x65) and len(b) == 3:
        return "set"
    return None


def pairs():
    """com0com pairs on this PC, as {port for the other program: our end}."""
    if sys.platform != "win32":
        return {}
    import winreg
    names, base = {}, r"SYSTEM\CurrentControlSet\Services\com0com\Parameters"
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, base) as root:
            for i in range(winreg.QueryInfoKey(root)[0]):
                end = winreg.EnumKey(root, i)
                try:
                    with winreg.OpenKey(root, end) as k:
                        name = winreg.QueryValueEx(k, "PortName")[0]
                        if name == "COM#":
                            name = winreg.QueryValueEx(k, "RealPortName")[0]
                        names[end] = name
                except OSError:
                    pass
    except OSError:
        return {}
    found = {name: names["CNCA" + end[4:]] for end, name in names.items() if end.startswith("CNCB") and "CNCA" + end[4:] in names}
    return dict(sorted(found.items(), key=lambda p: (len(p[0]), p[0])))


def open_pair(theirs):
    import serial
    ours = pairs().get(theirs)
    if not ours:
        raise OSError(f"{theirs} is not a virtual port on this PC")
    try:
        return serial.Serial(ours, 19200, timeout=0.05, write_timeout=0.5)
    except serial.SerialException as e:
        raise OSError(f"{ours} is in use by another program" if "PermissionError" in str(e) else f"could not open {ours}") from None


class Share(threading.Thread):
    """Answers one program on one virtual port, on behalf of the radio."""

    def __init__(self, theirs, radio, open_port=open_pair):
        super().__init__(daemon=True, name=f"share-{theirs}")
        self.theirs, self.radio, self.open_port = theirs, radio, open_port
        self.stopping, self.active, self.heard, self.problem, self.refused = False, False, -1e9, "", set()

    def status(self):
        return self.problem or ("in use" if self.active else "ready")

    def run(self):
        while not self.stopping:
            try:
                port = self.open_port(self.theirs)
            except Exception as e:
                if str(e) != self.problem:
                    log.warning("%s: %s", self.theirs, e)
                self.problem = str(e)
                self._nap(3)
                continue
            self.problem = ""
            log.info("%s ready for other programs to use %s", self.theirs, self.radio.model)
            try:
                self._serve(port)
            except Exception as e:
                log.warning("%s: %s", self.theirs, e)
                self._nap(1)
            finally:
                self._active(False)
                port.close()

    def _nap(self, seconds):
        end = time.monotonic() + seconds
        while not self.stopping and time.monotonic() < end:
            time.sleep(0.1)

    def _active(self, now):
        if now != self.active:
            self.active = now
            self.radio.use(1 if now else -1)
            log.info("%s: a program %s", self.theirs, "connected" if now else "left")

    def _serve(self, port):
        buf = bytearray()
        while not self.stopping:
            buf += port.read(port.in_waiting or 1)
            frames = [f for f in civ.take_frames(buf) if f[0] in (self.radio.addr, 0)]
            if frames:
                self.heard = time.monotonic()
            self._active(bool(port.dsr) or time.monotonic() - self.heard < QUIET)
            if frames and not self.radio.state["online"]:       # just opened: give the radio a moment
                end = time.monotonic() + 8
                while not self.stopping and not self.radio.state["online"] and time.monotonic() < end:
                    time.sleep(0.05)
                buf += port.read(port.in_waiting or 1)          # programs ask again: answer only the last
                frames = [f for f in frames + civ.take_frames(buf) if f[0] in (self.radio.addr, 0)][-1:]
            for _, frm, body in frames:
                reply = self.answer(body)
                if reply:
                    port.write(bytes([0xFE, 0xFE, frm, self.radio.addr]) + reply + b"\xfd")

    def answer(self, body):
        if body == b"\x1c\x00\x00":         # "stop transmitting": already so
            return YES
        kind = allowed(body)
        if not kind:
            if body[:2] not in self.refused:
                self.refused.add(body[:2])
                log.info("%s: refused %s", self.theirs, body[:8].hex(" "))
            return NO
        return self.radio.request(body, kind == "set")

    def stop(self):
        self.stopping = True
