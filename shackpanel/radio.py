"""Owns the CI-V port. RECEIVE ONLY: nothing here can key the transmitter.

Every command a panel can cause is built in this file, from CONTROLS or _build(). Programs on a virtual port
(ports.py) may only pass commands on its list. The PTT command (1C 00) is only ever read.
"""
import logging
import sys
import threading
import time
from collections import deque

from concurrent.futures import Future
from concurrent.futures import TimeoutError as TooSlow

from . import civ
from .models import MODELS

log = logging.getLogger("radio")
BAUDS = (115200, 19200)            # the waterfall needs the first; control alone works on the second
LINGER = 15                         # seconds to keep the port after the last panel closes
SPANS = [2500, 5000, 10000, 25000, 50000, 100000, 250000, 500000]

# name: (command, kind, allowed values). None = taken from the model.
# level = 2 byte BCD; small = 1 byte BCD; rit = Hz, low byte first, then sign; ref = hundredths of a dB, then sign
ONOFF, LEVEL = range(2), range(256)
CONTROLS = {
    "rfgain": (b"\x14\x02", "level", LEVEL), "squelch": (b"\x14\x03", "level", LEVEL),
    "speaker": (b"\x14\x01", "level", LEVEL),
    "nr": (b"\x16\x40", "small", ONOFF), "nrlevel": (b"\x14\x06", "level", LEVEL),
    "nb": (b"\x16\x22", "small", ONOFF), "nblevel": (b"\x14\x12", "level", LEVEL),
    "notch": (b"\x16\x41", "small", ONOFF), "mnotch": (b"\x16\x48", "small", ONOFF),
    "notchpos": (b"\x14\x0d", "level", LEVEL), "notchwidth": (b"\x16\x57", "small", range(3)),
    "pbtin": (b"\x14\x07", "level", LEVEL), "pbtout": (b"\x14\x08", "level", LEVEL),
    "width": (b"\x1a\x03", "small", range(50)),
    "att": (b"\x11", "small", None), "preamp": (b"\x16\x02", "small", None),
    "agc": (b"\x16\x12", "small", range(1, 4)), "ipplus": (b"\x16\x65", "small", ONOFF),
    "digisel": (b"\x16\x4e", "small", ONOFF), "digilevel": (b"\x14\x13", "level", LEVEL),
    "afc": (b"\x16\x4a", "small", ONOFF),
    "rit": (b"\x21\x01", "small", ONOFF), "ritfreq": (b"\x21\x00", "rit", range(-9999, 10000)),
    "cwpitch": (b"\x14\x09", "level", LEVEL),
    "scopemode": (b"\x27\x14\x00", "small", ONOFF), "edge": (b"\x27\x16\x00", "small", range(1, 5)),
    "speed": (b"\x27\x1a\x00", "small", range(3)), "ref": (b"\x27\x19\x00", "ref", range(-2000, 2001, 50)),
}


def encode(kind, v):
    if kind == "level":
        return civ.bcd(v, 2)
    if kind == "small":
        return civ.bcd(v, 1)
    size = civ.bcd(abs(v), 2)
    return (size[::-1] if kind == "rit" else size) + bytes([v < 0])


def decode(kind, data):
    if kind in ("level", "small"):
        return civ.unbcd(data)
    size = civ.unbcd(data[:2][::-1] if kind == "rit" else data[:2])
    return -size if data[2] else size


class Lost(Exception):
    """The port went away or the radio stopped answering."""


class Refused(Lost):
    """The radio answered and said no, so trying again quickly will not help."""


class Radio(threading.Thread):
    def __init__(self, model, open_port, on_state, on_scope):
        super().__init__(daemon=True, name="radio")
        self.model, self.m = model, MODELS[model]
        self.addr = self.m["addr"]
        self.open_port, self.on_state, self.on_scope = open_port, on_state, on_scope
        self.state = {"model": model, "online": False}
        self.pending, self.requests = {}, deque()
        self.lock = threading.Lock()
        self.wake = threading.Event()
        self.stopping = self.hold = False
        self.port = None
        self.users, self.idle_since = 0, -1e9
        self.limits, self.used = None, time.monotonic()     # club radios: [(from Hz, to Hz)] allowed, and when last worked

    # ---- called from other threads
    def command(self, name, value):
        """Queue a change. Only the newest value of each kind is kept, so fast tuning never backs up."""
        if name == "recall":                # a memory: frequency and mode together
            self._build("freq", value["freq"])
            self._build("mode", value["mode"])
        else:
            self._build(name, value)        # raises ValueError if not acceptable
        if not self.state["online"]:
            raise ValueError("radio is not connected")
        self.used = time.monotonic()
        with self.lock:
            self.pending.pop(name, None)
            self.pending[name] = value
        self.wake.set()

    def request(self, body, change, timeout=3):
        """For ports.py: passes on one command it has approved. Returns the radio's reply, or None."""
        if not self.state["online"]:
            return None
        if change:
            self.used = time.monotonic()
        f = Future()
        self.requests.append((body, change, f))
        try:
            return f.result(timeout)
        except TooSlow:
            f.cancel()
            return None

    def allows(self, hz):
        """Whether the club's rules let this frequency be used. No rules: always."""
        return self.limits is None or any(lo <= hz <= hi for lo, hi in self.limits)

    def _change(self, body):
        """A change asked for by another program, kept within the club's bands."""
        hz = civ.freq_value(body[1:6]) if body[0] == 0x05 else civ.freq_value(body[2:7]) if body[0] == 0x25 else None
        if hz is not None and not self.allows(hz):
            return b"\xfa"
        before = self.state.get("freq", 0)
        r = self.ask(body)
        if self.limits is not None and body[0] == 0x07:     # it may have moved to a VFO left on another band
            self._read("freq")
            if self.allows(before) and not self.allows(self.state.get("freq", 0)):
                back = {0x00: 0x01, 0x01: 0x00, 0xB0: 0xB0, 0xD0: 0xD1, 0xD1: 0xD0}.get(body[1])
                if back is not None:
                    self.ask(bytes([0x07, back]))
                else:
                    self.ask(self._build("freq", before))
                return b"\xfa"
        return r

    def _requests(self):
        while self.requests:
            body, change, f = self.requests.popleft()
            if not f.set_running_or_notify_cancel():
                continue
            try:
                if change:
                    self._read("tx")
                    if self.state.get("tx"):
                        f.set_result(b"\xfa")
                        continue
                f.set_result(self._change(body) if change else self.ask(body))
            except BaseException:
                f.set_result(None)
                raise
            if change:
                for what in ("freq", "mode", "subfreq", "submode"):
                    self._read(what)

    def use(self, n):
        """A panel opened (+1) or closed (-1). With none open the port is freed for other programs."""
        with self.lock:
            self.users += n
        self.idle_since = time.monotonic()
        self.wake.set()

    def wanted(self):
        return not self.stopping and not self.hold and (self.users > 0 or time.monotonic() - self.idle_since < LINGER)

    def stop(self):
        self.stopping = True
        self.wake.set()

    # ---- commands
    def _build(self, name, value):
        if name == "freq":
            hz = int(value)
            if not any(lo <= hz <= hi for lo, hi in self.m["ranges"]):
                raise ValueError("frequency out of range")
            if not self.allows(hz):
                raise ValueError("the club radio may not be used on that band")
            return b"\x25\x00" + civ.freq_bytes(hz)
        if name == "mode":
            mode, data, fil = value["mode"], int(value["data"]), int(value["filter"])
            if mode not in self.m["modes"] or not 0 <= data <= self.m["data"] or fil not in (1, 2, 3):
                raise ValueError("bad mode")
            return bytes([0x26, 0, civ.MODE_CODES[mode], data, fil])
        if name == "span":
            if value not in SPANS:
                raise ValueError("bad span")
            return b"\x27\x15\x00" + civ.freq_bytes(value)
        if name == "swap":
            return b"\x07\xb0"             # MAIN and SUB, or VFO A and B on a one-receiver radio
        if name == "band":
            if value not in [b[1] for b in self.m["bands"]]:
                raise ValueError("bad band")
            lo, hi = next(b[2:4] for b in self.m["bands"] if b[1] == value)
            if self.limits is not None and not any(a < hi * 1e6 and b > lo * 1e6 for a, b in self.limits):
                raise ValueError("the club radio may not be used on that band")
            return b"\x1a\x01" + civ.bcd(value, 1) + b"\x01"
        if name not in CONTROLS:
            raise ValueError("unknown control")
        cmd, kind, allowed = CONTROLS[name]
        value = int(value)
        if value not in (self.m[name] if allowed is None else allowed):
            raise ValueError("bad value")
        return cmd + encode(kind, value)

    # ---- the port
    def _fill(self):
        """Move whatever has arrived into the frame queue. Blocks for at most the port's short timeout."""
        data = self.port.read(self.port.in_waiting or 1)
        if data:
            self.buf += data
            self.frames.extend((to, body) for to, frm, body in civ.take_frames(self.buf)
                               if frm == self.addr and to in (civ.CONTROLLER, 0))

    def _idle(self, wait):
        end = time.monotonic() + wait
        while True:
            self._fill()
            while self.frames:
                self._unasked(self.frames.popleft()[1])
            if time.monotonic() >= end or (wait and self.requests):
                return

    def _unasked(self, body):
        """Scope sweeps, and changes made on the radio's own front panel."""
        try:
            if body[:2] == b"\x27\x00":
                sweep = self.scope.add(body)
                if sweep:
                    self.on_scope(*sweep)
        except (ValueError, IndexError):
            log.warning("odd frame %s", body[:20].hex(" "))

    def ask(self, cmd):
        """Send, and return the matching reply, or None for no answer."""
        self._idle(0)                       # a late answer to the last question must not match this one
        self.port.write(civ.frame(self.addr, cmd))
        end = time.monotonic() + getattr(self.port, "patience", 0.3)
        while time.monotonic() < end:
            self._fill()
            while self.frames:
                to, body = self.frames.popleft()
                if to == civ.CONTROLLER and body[:2] != b"\x27\x00" and \
                        (body in (b"\xfb", b"\xfa") or body.startswith(cmd)):
                    self.misses = 0
                    return body
                self._unasked(body)
        self.misses += 1
        if self.misses >= 8:
            raise Lost("radio stopped answering")
        return None

    def _update(self, **new):
        delta = {k: v for k, v in new.items() if self.state.get(k) != v}
        if delta:
            self.state = {**self.state, **delta}
            self.on_state(delta)

    # ---- reading
    def _read(self, what):
        try:
            if what in ("freq", "subfreq"):
                cmd = b"\x25" + bytes([what == "subfreq"])
                r = self.ask(cmd)
                if r and len(r) == 7:
                    self._update(**{what: civ.freq_value(r[2:])})
            elif what in ("mode", "submode"):
                cmd = b"\x26" + bytes([what == "submode"])
                r = self.ask(cmd)
                if r and len(r) == 5:
                    new = {"mode": civ.MODES.get(r[2], "?"), "data": r[3], "filter": r[4]}
                    if what == "mode" and self.state.get("mode") != new:
                        self.absent.clear()     # what is available can change with the mode
                    self._update(**{what: new})
            elif what == "smeter":
                r = self.ask(b"\x15\x02")
                if r and len(r) == 4:
                    self._update(smeter=civ.unbcd(r[2:]))
            elif what == "tx":
                r = self.ask(b"\x1c\x00")
                if r and len(r) == 3:
                    self._update(tx=bool(r[2]))
            elif what == "span":
                r = self.ask(b"\x27\x15\x00")
                if r and len(r) == 8:
                    self._update(span=civ.freq_value(r[3:]))
            else:
                cmd, kind, _ = CONTROLS[what]
                r = self.ask(cmd)
                if r == b"\xfa":            # this radio has no such control, or not in this mode
                    self.absent.add(what)
                    self._update(**{what: None})
                elif r and len(r) > len(cmd):
                    self._update(**{what: decode(kind, r[len(cmd):])})
        except (ValueError, IndexError):
            log.warning("odd reply while reading %s", what)

    def _tune(self, hz):
        if self.ask(self._build("freq", hz)) == b"\xfa" and self.m.get("exclusive"):
            self.ask(b"\x07\xb0")           # the other receiver has that band: bring it across
            self.ask(self._build("freq", hz))

    def _apply(self, name, value):
        self._read("tx")
        if self.state.get("tx"):
            log.info("ignored %s: radio is transmitting", name)
            return
        if name == "recall":
            self._tune(value["freq"])
            self.ask(self._build("mode", value["mode"]))
            for what in ("freq", "mode", "subfreq", "submode"):
                self._read(what)
            return
        before = self.state.get("freq", 0)
        r = self.ask(self._build(name, value))
        if name == "band":
            # reply: 1A 01 band reg, freq(5), mode, filter, data in the high half of the next byte
            if not r or len(r) < 12:
                return
            hz, mode = civ.freq_value(r[4:9]), civ.MODES.get(r[9])
            if not self.allows(hz):         # the radio last used this band outside the part allowed
                lo, hi = next(b[2:4] for b in self.m["bands"] if b[1] == value)
                hz = next(a for a, b in self.limits if a < hi * 1e6 and b > lo * 1e6)
            self._tune(hz)
            if mode in self.m["modes"]:
                self.ask(self._build("mode", {"mode": mode, "filter": r[10], "data": min(self.m["data"], r[11] >> 4 if self.m["data_high"] else r[11] & 15)}))
        elif r != b"\xfb":
            log.warning("radio refused %s=%s", name, value)
        elif name == "swap" and self.limits is not None:
            self._read("freq")
            if self.allows(before) and not self.allows(self.state.get("freq", 0)):
                log.info("the other VFO is on a band the club does not allow: put back")
                self.ask(self._build("swap", None))
        for what in {"band": ("freq", "mode", "subfreq", "submode"), "swap": ("freq", "mode", "subfreq", "submode")}.get(name, (name,)):
            self._read(what)

    # ---- life cycle
    def run(self):
        last = None
        while not self.stopping:
            pause = 2
            if not self.wanted():
                self.wake.wait(1)
                self.wake.clear()
                continue
            try:
                self._session()
            except Exception as e:          # keep going whatever the port does
                why = str(e) or type(e).__name__
                if why != last:
                    log.warning("%s not connected: %s", self.model, why)
                last = why
                pause = 20 if isinstance(e, Refused) else 2
                self._update(online=False, problem=why)
            else:
                last = None
            finally:
                if self.port:
                    try:
                        self.port.close()
                    except Exception:
                        pass
                    self.port = None
            if not self.stopping:
                self.wake.wait(pause)
                self.wake.clear()
        self._update(online=False)

    def _session(self):
        self.buf, self.frames = bytearray(), deque()
        self.scope, self.misses, self.absent = civ.ScopeAssembler(), 0, set()
        self.port = self.open_port()
        time.sleep(0.1)
        for baud in BAUDS:
            self.port.baudrate = baud
            self.misses = 0
            if any(self.ask(b"\x03") for _ in range(3)):
                break
        else:
            raise Lost("no answer from the radio (is it switched on?)")
        with self.lock:
            self.pending.clear()            # nothing stale gets applied after a gap
        before = self.ask(b"\x27\x11")
        scope_ok = self.ask(b"\x27\x11\x01") == b"\xfb"
        log.info("connected to %s %s, waterfall %s", self.model, getattr(self.port, "where", f"at {baud}"), "on" if scope_ok else "not available")
        others = ["subfreq", "submode", "span", *CONTROLS]
        slow = []
        for i in range(0, len(others), 4):      # look at the mode and transmit state more often than the rest
            slow += ["mode", "tx", *others[i:i + 4]]
        for what in ["freq", "mode", "tx", *others]:
            self._read(what)
        log.info("%s does not have: %s", self.model, ", ".join(sorted(self.absent)) or "(it has everything)")
        self._update(online=True, problem="", scope=scope_ok)
        n = 0
        try:
            while self.wanted():
                while True:
                    with self.lock:
                        if not self.pending:
                            break
                        name = next(iter(self.pending))
                        value = self.pending.pop(name)
                    try:
                        self._apply(name, value)
                    except ValueError as e:     # the club's rules changed since it was asked for
                        log.info("ignored %s: %s", name, e)
                self._requests()
                what = ("smeter", slow[(n // 2) % len(slow)], "freq", slow[(n // 2) % len(slow)])[n % 4]
                n += 1
                if what in self.absent:
                    continue
                self._read(what)
                self._idle(0.02)
        finally:
            while self.requests:
                self.requests.popleft()[2].cancel()
            if scope_ok and before != b"\x27\x11\x01":
                try:
                    self.ask(b"\x27\x11\x00")   # leave the radio as we found it
                except Exception:
                    pass
            log.info("%s port released", self.model)
            self._update(online=False, problem="")


def find_usb(prefix):
    """COM port whose USB serial number is like IC-7610_12345678_A. pyserial cannot read these, Windows' records can."""
    from serial.tools import list_ports
    if sys.platform != "win32":
        for p in list_ports.comports():
            n = (p.serial_number or "").upper()
            if n.startswith(prefix.upper() + "_") and n.endswith("A"):
                return p.device
        return None
    import winreg
    present = {p.device for p in list_ports.comports()}
    try:
        root = winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Enum\USB\VID_10C4&PID_EA60")
    except OSError:
        return None
    with root:
        for i in range(winreg.QueryInfoKey(root)[0]):
            serial_no = winreg.EnumKey(root, i)
            if serial_no.upper().startswith(prefix.upper() + "_") and serial_no.upper().endswith("_A"):
                try:
                    with winreg.OpenKey(root, serial_no + r"\Device Parameters") as k:
                        port = winreg.QueryValueEx(k, "PortName")[0]
                except OSError:
                    continue
                if port in present:         # Windows also remembers radios that are not plugged in
                    return port
    return None


def usb_port(model, name=None):
    """Returns a function that finds and opens the radio's CI-V port, wherever Windows put it."""
    import serial
    turn = 0

    def open_it():
        nonlocal turn
        want = name or find_usb(MODELS[model]["usb"])
        if not want and sys.platform != "win32":
            # not named as expected: try each radio-type USB port in turn, one per attempt
            from serial.tools import list_ports
            maybe = sorted(p.device for p in list_ports.comports() if p.vid == 0x10C4
                           and not (p.serial_number or "").upper().startswith(tuple(m["usb"] + "_" for m in MODELS.values())))
            if maybe:
                want = maybe[turn % len(maybe)]
                turn += 1
                log.info("trying %s", want)
        if not want:
            raise Lost(f"no USB lead to an {model}. To use its network socket instead, press RADIOS")
        s = serial.Serial()
        if sys.platform != "win32":
            s.exclusive = True
        s.port, s.baudrate, s.timeout, s.write_timeout = want, BAUDS[0], 0.01, 1
        s.dtr = s.rts = False               # these lines can key a radio set to USB SEND
        try:
            s.open()
        except serial.SerialException as e:
            if any(t in str(e) for t in ("PermissionError", "Access is denied", "Resource busy", "exclusively lock")):
                raise Lost(f"{want} is in use by another program") from None
            raise Lost(f"could not open {want}") from None
        return s
    return open_it
