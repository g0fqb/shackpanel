"""Owns the CI-V port. RECEIVE ONLY: nothing here can key the transmitter.

Every command a panel can cause is built in this file, from CONTROLS or _build(). Programs on a virtual port
(ports.py) may only pass commands on its list. The PTT command (1C 00) is only ever read.
Power: on is 18 01; off is 18 00, and only when the radio says it will go to standby, so that it can be woken again.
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
WAKE_FOR = 75                       # seconds to go on trying to switch a radio on
SETTLE = 6                          # seconds a radio may still answer after being told to switch off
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


class Asleep(Lost):
    """Connected, but the radio itself does not answer: in standby, or switched off."""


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
        self.vfos = {}                      # which of A and B is in use on each band, once known: radios cannot be asked
        self.waking, self.next_wake, self.off = 0, 0, None      # switching on until then; a Future when asked to switch off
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

    def power_on(self):
        """Wake the radio. The radio thread keeps at it, as it may take half a minute and drop the connection on the way."""
        if self.state["online"]:
            raise ValueError("the radio is already on")
        self.used = time.monotonic()
        self.waking, self.next_wake = time.monotonic() + WAKE_FOR, 0
        self._update(waking=True)
        self.wake.set()

    def power_off(self, timeout=6):
        """To standby. Waits for the answer, and raises ValueError with the reason if it was not done."""
        if not self.state["online"]:
            raise ValueError("the radio is not connected")
        self.off = f = Future()
        self.wake.set()
        try:
            return f.result(timeout)
        except TooSlow:
            f.cancel()
            raise ValueError("the radio did not answer") from None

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
                self._look({b"\x07\x00": "A", b"\x07\x01": "B"}.get(body) if f.result() == b"\xfb" else None)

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
        if name in ("vfo", "equal"):
            if name == "equal":
                return bytes([0x07, self.m["equal"]])
            if not self.m["ab"] or value not in ("A", "B"):
                raise ValueError("this radio has no VFO A and B")
            return bytes([0x07, value == "B"])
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
                self.pieces, self.last_piece = self.pieces + 1, body
                sweep = self.scope.add(body)
                if sweep:
                    self.swept = time.monotonic()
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
                    old, new = self.state.get("freq"), civ.freq_value(r[2:])
                    self._update(**{what: new})
                    if what == "freq" and new != old:
                        if new == self.state.get("subfreq"):        # A/B may have been pressed on the radio itself
                            self._read("subfreq")
                            if self.state.get("subfreq") == old and self._band() in self.vfos:
                                self.vfos[self._band()] = "B" if self.vfos[self._band()] == "A" else "A"
                        self._update(vfo=self.vfos.get(self._band()))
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

    def _band(self):
        hz = self.state.get("freq") or 0
        return next((i for i, (lo, hi) in enumerate(self.m["ranges"]) if lo <= hz <= hi), None)

    def _look(self, vfo=None):
        """After a change of our own: read both VFOs. vfo = the one just chosen, if that was the change."""
        known = dict(self.vfos)
        for what in ("freq", "mode", "subfreq", "submode"):
            self._read(what)
        self.vfos = known
        if vfo:
            self.vfos[self._band()] = vfo
        self._update(vfo=self.vfos.get(self._band()))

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
            self._look()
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
        elif name == "vfo" and self.limits is not None:
            self._read("freq")
            if self.allows(before) and not self.allows(self.state.get("freq", 0)):
                log.info("the other VFO is on a band the club does not allow: put back")
                value = "A" if value == "B" else "B"
                self.ask(self._build("vfo", value))
        elif name == "swap" and self.limits is not None:
            self._read("freq")
            if self.allows(before) and not self.allows(self.state.get("freq", 0)):
                log.info("the other VFO is on a band the club does not allow: put back")
                self.ask(self._build("swap", None))
        if name in ("band", "swap", "vfo", "equal"):
            self._look(value if name == "vfo" and r == b"\xfb" else None)
        else:
            self._read(name)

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
                why = str(e) or ("" if isinstance(e, Asleep) else type(e).__name__)
                waking = time.monotonic() < self.waking
                if why != last:
                    log.warning("%s not connected: %s", self.model, why or "in standby")
                last = why
                pause = 20 if isinstance(e, Refused) and not waking else 2
                self._update(online=False, asleep=isinstance(e, Asleep), waking=waking, problem=why)
            else:
                last = None
                self._update(asleep=False, waking=False)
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
        self.pieces, self.last_piece, self.swept, self.scope_was_off = 0, b"", 0, False
        self.port = self.open_port()
        time.sleep(0.1)
        while baud := self._greet():
            self._work(baud)                # returns when nobody is looking, or the radio has been switched off

    def _greet(self):
        """Wait for the radio itself to answer, waking it if asked to. Returns the speed, or None if no longer wanted."""
        net = hasattr(self.port, "patience")

        def says(tries=3):
            """Its frequency when on. In standby a real radio says FA to everything; fully off, nothing at all."""
            self.misses = 0
            return next((r for r in (self.ask(b"\x03") for _ in range(tries)) if r), b"")
        while self.wanted():
            standby = False
            for baud in BAUDS[:1] if net else BAUDS:
                self.port.baudrate = baud
                r = says()
                if r == b"\xfa":
                    standby = True
                    break
                if r:
                    if self.state.get("asleep"):
                        self._idle(2)       # just woken: let it finish starting
                        if baud != BAUDS[0] and not net:    # a radio on Auto may have settled on the slow speed
                            self.port.baudrate = BAUDS[0]
                            if says(6):
                                baud = BAUDS[0]
                            else:
                                self.port.baudrate, self.misses = baud, 0
                    self.waking = 0
                    self._update(asleep=False, waking=False)
                    return baud
            now = time.monotonic()
            waking = now < self.waking
            self._update(asleep=True, waking=waking, problem="")
            if waking and now >= self.next_wake:
                self.next_wake = now + 10
                log.info("switching the %s on", self.model)
                for baud in [baud] if net or standby else BAUDS:
                    self.port.baudrate = baud           # a sleeping serial port needs a run of FEs first, longer at high speed
                    self.port.write((b"" if net else b"\xfe" * (baud // 768)) + civ.frame(self.addr, b"\x18\x01"))
                    if not net:
                        self._idle(0.3)
            elif not waking and not net:
                raise Asleep("" if standby else "no answer from the radio (is it switched on?)")
            self.wake.wait(1)
            self.wake.clear()

    def _switch_off(self, f, scope_was):
        """True if the radio has gone to standby. Anything in doubt leaves it on."""
        if not f.set_running_or_notify_cancel():
            return False
        why = "the radio did not answer"
        try:
            tx, q = self.ask(b"\x1c\x00"), b"\x1a\x05" + self.m["sleep"]
            setting = self.ask(q)
            if tx == b"\x1c\x00\x01":
                why = "the radio is transmitting"
            elif setting == q + b"\x00":
                why = "it is set to shut down completely, and could not be switched on again from here. In the radio's own Network menu, " \
                      "change Power OFF Setting (for Remote Control) to Standby/Shutdown"
            elif tx == b"\x1c\x00\x00" and setting == q + b"\x01":
                if scope_was != b"\x27\x11\x01":
                    self.ask(b"\x27\x11\x00")
                if self.scope_was_off:
                    self.ask(b"\x27\x10\x00")
                r = self.ask(b"\x18\x00")
                if r != b"\xfa":
                    log.info("%s switched to standby", self.model)
                    self._update(online=False, asleep=True, waking=False, problem="")
                    f.set_result(True)
                    return True
                why = "the radio refused"
        except BaseException:
            f.set_exception(ValueError(why))
            raise
        f.set_exception(ValueError(why))
        return False

    def _work(self, baud):
        self.vfos, self.swept, self.pieces = {}, 0, 0
        self._update(vfo=None, sweeping=None)
        with self.lock:
            self.pending.clear()            # nothing stale gets applied after a gap
        before = self.ask(b"\x27\x11")
        # Two switches: the scope itself (27 10), and sending its data to us (27 11). With the first off the second does nothing
        self.scope_was_off = self.ask(b"\x27\x10") == b"\x27\x10\x00" and self.ask(b"\x27\x10\x01") == b"\xfb"
        scope_ok = self.ask(b"\x27\x11\x01") == b"\xfb"
        log.info("connected to %s %s, waterfall %s", self.model, getattr(self.port, "where", f"at {baud}"), "asked for" if scope_ok else "not available")
        if self.scope_was_off:
            log.info("the radio's scope was off: switched on while we are connected")
        others = ["subfreq", "submode", "span", *CONTROLS]
        slow = []
        for i in range(0, len(others), 4):      # look at the mode and transmit state more often than the rest
            slow += ["mode", "tx", *others[i:i + 4]]
        for what in ["freq", "mode", "tx", *others]:
            self._read(what)
        log.info("%s does not have: %s", self.model, ", ".join(sorted(self.absent)) or "(it has everything)")
        self._update(online=True, problem="", scope=scope_ok)
        n, slept, started, told = 0, False, time.monotonic(), None
        try:
            while self.wanted():
                if self.off:
                    f, self.off = self.off, None
                    if self._switch_off(f, before):
                        slept = True
                        break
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
                now = time.monotonic()
                if scope_ok and now - max(started, self.swept) > 5:
                    flowing = False
                else:
                    flowing = True if self.swept else None      # None: too soon to say
                if flowing != told and flowing is not None:
                    told = flowing
                    self._update(sweeping=flowing)
                    if flowing:
                        log.info("waterfall data arriving")
                    else:
                        log.warning("no waterfall data from the %s: %d pieces so far, last %s", self.model, self.pieces, self.last_piece[:20].hex(" ") or "none")
        finally:
            while self.requests:
                self.requests.popleft()[2].cancel()
            if scope_ok and before != b"\x27\x11\x01" and not slept:
                try:
                    self.ask(b"\x27\x11\x00")   # leave the radio as we found it
                except Exception:
                    pass
            if self.scope_was_off and not slept:
                try:
                    self.ask(b"\x27\x10\x00")
                except Exception:
                    pass
            log.info("%s %s", self.model, "asleep" if slept else "port released")
            self._update(online=False, problem="")
        if slept:
            self._idle(SETTLE)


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
