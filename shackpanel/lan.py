"""Icom's network connection (UDP 50001 control, 50002 CI-V, 50003 audio), made to look like a serial port.

RECEIVE ONLY: transmit audio is not requested and none is ever sent.
Packet layouts were learned from icom-lan by Sergey Morozik KN4KYD (MIT licence, github.com/morozsm/icom-lan),
which in turn credits wfview.
"""
import logging
import secrets
import select
import socket
import struct
import threading
import time

import numpy as np

from .radio import Lost, Refused

log = logging.getLogger("lan")
WHO = "ShackPanel"                       # the name given to the radio when no callsign has been set
PCM_MONO, PCM_STEREO = 0x04, 0x10
CODE = bytes.fromhex(        # Icom's letter swap for names and passwords: hides them from a glance, no more
    "475d4c42662023464e57453d6776604162395 92d687e7c657d49297273782 16e5a5e4a3e712c2a543c3a634f43752779"
    "5b3570486b566f34326c30616d7b2f4b64382b2e50403f5533372577242674 6a28534d69225c443136583b7a515f52".replace(" ", ""))


def disguise(text):
    out = bytearray()
    for i, ch in enumerate(text[:16]):
        p = ord(ch) + i
        if p > 126:
            p = 32 + p % 127
        out.append(CODE[p - 32])
    return bytes(out)


class Stream:
    """One UDP connection: numbering, resending what was lost, and keeping the link alive."""

    def __init__(self, host, port):
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.sock.bind(("0.0.0.0", 0))
        self.sock.connect((host, port))
        self.sock.setblocking(False)
        self.local = self.sock.getsockname()[1]
        self.me, self.radio = secrets.randbelow(0xFFFF) << 16 | self.local, 0
        self.seq, self.ping_no, self.sent = 1, 0, {}
        self.last_rx = self.last_tx = self.next_ping = self.next_ask = time.monotonic()
        self.top, self.missing, self.ready = None, {}, False
        self.lock = threading.Lock()        # commands and upkeep come from different threads

    def raw(self, data):
        try:
            self.sock.send(data)
        except OSError:
            pass                            # a lost packet: the resend and timeout rules deal with it

    def packet(self, size, kind=0, seq=0):
        p = bytearray(size)
        struct.pack_into("<IHHII", p, 0, size, kind, seq, self.me, self.radio)
        return p

    def tracked(self, p):
        with self.lock:
            struct.pack_into("<H", p, 6, self.seq)
            self.sent[self.seq] = bytes(p)
            self.sent.pop((self.seq - 500) & 0xFFFF, None)
            self.seq = (self.seq + 1) & 0xFFFF
            self.last_tx = time.monotonic()
            self.raw(p)

    def receive(self):
        """Packets that carry data, as (sequence number, bytes)."""
        out = []
        for _ in range(100):
            try:
                d = self.sock.recv(4096)
            except BlockingIOError:
                break
            except OSError:
                break                       # Windows reports the far port being closed this way
            if len(d) < 16:
                continue
            size, kind, seq, sender, _ = struct.unpack_from("<IHHII", d)
            self.last_rx = time.monotonic()
            if kind == 4:
                self.radio = sender
                self.raw(self.packet(16, 6, 1))
            elif kind == 6:
                self.ready = True
            elif kind == 7 and len(d) == 21:
                if d[16] == 0:
                    p = self.packet(21, 7, seq)
                    p[16] = 1
                    p[17:] = d[17:]
                    self.raw(p)
            elif kind == 1:
                again = [seq] if len(d) == 16 else [struct.unpack_from("<H", d, i)[0] for i in range(16, len(d) - 1, 2)]
                for n in again:
                    self.raw(self.sent.get(n) or self.packet(16, 0, n))
            elif kind == 5:
                raise OSError("the radio closed the connection")
            elif kind == 0:
                self._note(seq)
                out.append((seq, d))
        return out

    def _note(self, seq):
        self.missing.pop(seq, None)
        ahead = (seq - self.top) & 0xFFFF if self.top is not None else 1
        if not 0 < ahead < 0x8000:
            return
        if self.top is not None and ahead <= 50:
            for i in range(1, ahead):
                self.missing[(self.top + i) & 0xFFFF] = 0
        elif ahead > 50:
            self.missing.clear()
        self.top = seq

    def upkeep(self, now):
        if now >= self.next_ping:
            self.next_ping = now + 0.5
            p = self.packet(21, 7, self.ping_no)
            struct.pack_into("<I", p, 17, int(now * 1000) & 0xFFFFFFFF)
            self.ping_no = (self.ping_no + 1) & 0xFFFF
            self.raw(p)
        if self.ready and now - self.last_tx > 0.1:
            self.tracked(self.packet(16))
        if self.missing and now >= self.next_ask:
            self.next_ask = now + 0.1
            for n, tries in list(self.missing.items()):
                if tries >= 4:
                    del self.missing[n]
                else:
                    self.missing[n] = tries + 1
                    self.raw(self.packet(16, 1, n))

    def close(self):
        self.raw(self.packet(16, 5))
        self.sock.close()


class LanPort:
    """Looks like a serial port to radio.py. Sound arrives through on_audio as 16 kHz stereo."""
    patience = 0.8                          # seconds to wait for an answer: the radio may be a long way off
    baudrate = 0

    def __init__(self, host, port, user, password, stereo, on_audio, on_status, who=""):
        self.host, self.port, self.user, self.password = host, port, user, password
        self.where, self.name = "over the network", ""
        self.who = who.encode("ascii", "ignore").decode()[:16] or WHO      # the radio tells others this is who has it
        self.codec = PCM_STEREO if stereo else PCM_MONO
        self.on_audio, self.on_status = on_audio, on_status
        self.inbox, self.cond, self.error = bytearray(), threading.Condition(), None
        self.streams, self.thread, self.stopping = [], None, False
        self.login = self.info = self.status = None
        self.token = 0
        self.request, self.auth_seq, self.civ_seq = secrets.randbelow(0xFFFF), 0, 0
        self.civ = self.audio = None
        self.want, self.held, self.block, self.waiting_since = None, {}, 0, 0

    # ---- connecting
    def open(self):
        try:
            self._connect()
        except BaseException:
            self.close()
            raise
        self.thread = threading.Thread(target=self._run, daemon=True, name="lan")
        self.thread.start()
        return self

    def _stream(self, port, what):
        s = Stream(self.host, port)
        self.streams.append(s)
        for _ in range(8):
            s.raw(s.packet(16, 3))
            if self._until(lambda: s.ready, 0.6):
                return s
        raise Lost(f"no answer from {self.host} ({what})")

    def _until(self, test, seconds):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            self._step()
            if test():
                return True
        return False

    def _connect(self):
        try:
            self.host = socket.gethostbyname(self.host)
        except OSError:
            raise Lost(f"cannot find {self.host}") from None
        c = self.control = self._stream(self.port, "network control port")
        p = c.packet(0x80)
        self._auth(p, 0x00)
        for at, raw in ((0x40, disguise(self.user)), (0x50, disguise(self.password)), (0x60, self.who.encode())):
            p[at:at + len(raw)] = raw
        c.tracked(p)
        if not self._until(lambda: self.login, 3):
            raise Lost("the radio did not answer the login")
        if struct.unpack_from("<I", self.login, 0x30)[0] in (0xFEFFFFFF, 0xFFFFFFFF):
            raise Refused("the radio did not accept the username or password")
        self.token = struct.unpack_from("<I", self.login, 0x1C)[0]
        self._token(0x02)
        if not self._until(lambda: self.info, 3):
            raise Lost("the radio did not describe itself")
        self.name = self.info[0x40:0x60].split(b"\0")[0].decode("ascii", "replace").strip()
        busy = struct.unpack_from("<I", self.info, 0x60)[0]
        who = self.info[0x64:0x74].split(b"\0")[0].decode("ascii", "replace").strip()
        if busy and who != self.who:
            raise Refused("in use by another ShackPanel, which has no callsign set" if who == WHO else f"in use by {who or 'another computer, which gave no name'}")
        time.sleep(0.05)
        # Reserve both local ports first, because the radio is told them here
        self.civ_sock, self.audio_sock = Stream(self.host, self.port + 1), Stream(self.host, self.port + 2)
        self.streams += [self.civ_sock, self.audio_sock]
        for codec in dict.fromkeys((self.codec, PCM_MONO)):
            self.codec, self.status = codec, None
            self._ask_for_streams()
            self._until(lambda: self.status, 4)
            if self.status and struct.unpack_from("<I", self.status, 0x30)[0] != 0xFFFFFFFF and any(self.status[0x42:0x44]):
                break
        else:
            if busy:                        # under our own name
                raise Refused("in use by another ShackPanel, or your own last connection has not cleared yet, which takes about a minute" if who == WHO
                              else f"still in use by {who}: ShackPanel on another of your computers, or your last connection, which clears in about a minute")
            raise Refused("the radio would not start a connection. Someone may still be connected; it frees itself in a minute")
        ports = struct.unpack_from(">H", self.status, 0x42)[0], struct.unpack_from(">H", self.status, 0x46)[0]
        for s, port, what in zip((self.civ_sock, self.audio_sock), ports, ("control stream", "sound stream")):
            if port:
                s.sock.connect((self.host, port))
            for _ in range(8):
                s.raw(s.packet(16, 3))
                if self._until(lambda: s.ready, 0.6):
                    break
            else:
                raise Lost(f"no answer from the radio's {what}")
        self.civ, self.audio = self.civ_sock, self.audio_sock
        self._gate(True)
        log.info("network link to %s up, %s sound", self.host, "stereo" if self.codec == PCM_STEREO else "mono")

    def _auth(self, p, what):
        struct.pack_into(">I", p, 0x10, len(p) - 16)
        p[0x14], p[0x15] = 1, what
        struct.pack_into(">H", p, 0x16, self.auth_seq)
        struct.pack_into("<HI", p, 0x1A, self.request, self.token)
        self.auth_seq = (self.auth_seq + 1) & 0xFFFF

    def _token(self, what):
        """02 confirms the login, 05 renews it, 01 gives it up."""
        p = self.control.packet(0x40)
        self._auth(p, what)
        struct.pack_into(">H", p, 0x24, 0x0798)
        self.control.tracked(p)
        self.renew = time.monotonic() + 60

    def _ask_for_streams(self):
        p = self.control.packet(0x90)
        self._auth(p, 0x03)
        p[0x20:0x30] = self.info[0x20:0x30]     # which radio, and its name, exactly as it gave them
        p[0x40:0x60] = self.info[0x40:0x60]
        p[0x60:0x60 + len(self.user[:16])] = disguise(self.user)
        p[0x70:0x74] = bytes([1, 0, self.codec, PCM_MONO])      # receive sound on, transmit sound off
        struct.pack_into(">IIIII", p, 0x74, 16000, 16000, self.civ_sock.local, self.audio_sock.local, 150)
        p[0x88] = 1
        self.control.tracked(p)

    def _gate(self, on):
        p = self.civ.packet(0x16)
        struct.pack_into("<H", p, 0x10, 0x01C0)
        struct.pack_into(">H", p, 0x13, self.civ_seq)
        p[0x15] = 4 if on else 0
        self.civ_seq = (self.civ_seq + 1) & 0xFFFF
        self.civ.tracked(p)

    # ---- running
    def _step(self):
        socks = {s.sock: s for s in self.streams}
        for r in select.select(list(socks), [], [], 0.01)[0]:
            s = socks[r]
            for seq, d in s.receive():
                if s is self.streams[0]:
                    self._on_control(d)
                elif s is self.civ and len(d) > 0x15 and d[0x10] in (0xC1, 0x00):
                    with self.cond:
                        self.inbox += d[0x15:]
                        self.cond.notify()
                elif s is self.audio and len(d) != 0x15:
                    self._on_sound(seq, d[0x18:])
        now = time.monotonic()
        for s in self.streams:
            if s.radio:
                s.upkeep(now)
        if self.held and now - self.waiting_since > 0.12:       # a sound packet is not coming: leave a gap
            self._release(skip=True)

    def _on_control(self, d):
        if len(d) == 0x60:
            self.login = d
        elif len(d) == 0x90:
            self.info = d
            log.debug("radio describes itself: %s", d[0x20:].hex())
        elif len(d) == 0x50:
            self.status = d
            if self.civ and d[0x40] == 1:
                raise OSError("the radio ended the connection")
        elif len(d) == 0x40 and d[0x14] == 2 and d[0x15] == 5 and struct.unpack_from("<I", d, 0x30)[0] == 0xFFFFFFFF:
            raise OSError("the radio did not renew the login")

    def _on_sound(self, seq, pcm):
        """Puts packets back in order before passing them on."""
        if self.want is None:
            self.want = seq
        ahead = (seq - self.want) & 0xFFFF
        if ahead >= 0x8000:
            return                          # too late, its place has gone
        if ahead > 200:
            self.held.clear()
            self.want = seq
        if not self.held:
            self.waiting_since = time.monotonic()
        self.held[seq] = pcm
        self._release()

    def _release(self, skip=False):
        out = bytearray()
        while self.held:
            if self.want in self.held:
                pcm = self.held.pop(self.want)
                self.block = len(pcm) or self.block
                out += pcm
            elif skip:
                out += bytes(self.block)
            else:
                break
            self.want = (self.want + 1) & 0xFFFF
        self.waiting_since = time.monotonic()
        if out:
            if self.codec == PCM_MONO:
                out = np.repeat(np.frombuffer(bytes(out[:len(out) & ~1]), "<i2"), 2).tobytes()
            self.on_audio(bytes(out[:len(out) & ~3]))

    def _run(self):
        self.on_status(True, "")
        try:
            while not self.stopping:
                self._step()
                now = time.monotonic()
                if now > self.renew:
                    self._token(0x05)
                if now - self.control.last_rx > 6 or now - self.civ.last_rx > 6:
                    raise OSError("lost contact with the radio")
        except Exception as e:
            self.error = str(e) or type(e).__name__
        with self.cond:
            self.cond.notify()

    # ---- the parts of a serial port that radio.py uses
    @property
    def in_waiting(self):
        if self.error:
            raise Lost(self.error)
        return len(self.inbox)

    def read(self, n):
        with self.cond:
            if not self.inbox and not self.error:
                self.cond.wait(0.01)
            if self.error:
                raise Lost(self.error)
            out = bytes(self.inbox[:n])
            del self.inbox[:n]
            return out

    def write(self, frame):
        if self.error:
            raise Lost(self.error)
        p = self.civ.packet(0x15 + len(frame))
        p[0x10] = 0xC1
        struct.pack_into("<H", p, 0x11, len(frame))
        struct.pack_into(">H", p, 0x13, self.civ_seq)
        p[0x15:] = frame
        self.civ_seq = (self.civ_seq + 1) & 0xFFFF
        self.civ.tracked(p)

    def close(self):
        self.stopping = True
        if self.thread:
            self.thread.join(2)
            self.on_status(False, "")
        if not self.streams:
            return
        if self.civ:
            self._gate(False)
        for s in self.streams[1:]:
            s.close()
        if self.token:
            self._token(0x01)
            time.sleep(0.05)
        self.streams[0].close()
        self.streams = []
