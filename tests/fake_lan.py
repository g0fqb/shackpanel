"""A pretend radio with a network socket, on this PC only, for tests. Can lose packets on purpose."""
import random, socket, struct, threading, time
from shackpanel.demo import FakePort
from shackpanel.lan import disguise


class FakeLan(threading.Thread):
    def __init__(self, model="IC-7610", user="me", password="secret", loss=0.0, busy=b"", stereo=True, stuck=False):
        super().__init__(daemon=True)
        self.port, self.user, self.password, self.loss, self.busy, self.stereo = FakePort(model), user, password, loss, busy, stereo
        self.stuck = stuck
        self.rng = random.Random(1)
        while True:                 # three ports in a row
            self.socks = [socket.socket(socket.AF_INET, socket.SOCK_DGRAM) for _ in range(3)]
            try:
                self.socks[0].bind(("127.0.0.1", 0)); self.base = self.socks[0].getsockname()[1]
                for i in (1, 2): self.socks[i].bind(("127.0.0.1", self.base + i))
                break
            except (OSError, OverflowError): [s.close() for s in self.socks]
        for s in self.socks: s.setblocking(False)
        self.peer, self.them, self.seq, self.sent = [None] * 3, [0] * 3, [1] * 3, [{}, {}, {}]
        self.log, self.request, self.gate, self.stop, self.n, self.got = [], None, False, False, 0, [set(), set(), set()]
        self.civ_seq, self.idle = 0, 0

    def send(self, i, p, kind=0, seq=0, tracked=False):
        p = bytearray(p); struct.pack_into("<IHHII", p, 0, len(p), kind, self.seq[i] if tracked else seq, 0x7000 + i, self.them[i])
        if tracked: self.sent[i][self.seq[i]] = bytes(p); self.seq[i] = (self.seq[i] + 1) & 0xFFFF
        if self.rng.random() >= self.loss: self.socks[i].sendto(p, self.peer[i])

    def run(self):
        next_audio = time.monotonic()
        while not self.stop:
            time.sleep(.001)
            for i, s in enumerate(self.socks):
                try: d, a = s.recvfrom(4096)
                except OSError: continue
                if self.rng.random() < self.loss: continue
                _, kind, seq, me, _ = struct.unpack_from("<IHHII", d)
                if me != self.them[i]: self.got[i], self.sent[i], self.seq[i] = set(), {}, 1       # someone new
                self.peer[i], self.them[i] = a, me
                if kind == 3: self.send(i, bytes(16), 4)
                elif kind == 6: self.send(i, bytes(16), 6, 1)
                elif kind == 7 and d[16] == 0: self.send(i, bytes(16) + b"\x01" + d[17:], 7, seq)
                elif kind == 5: self.log.append(("bye", i)); self.gate &= i != 1
                elif kind == 1:
                    for n in ([seq] if len(d) == 16 else [x[0] for x in struct.iter_unpack("<H", d[16:])]):
                        if n in self.sent[i]: s.sendto(self.sent[i][n], a)
                elif kind == 0 and seq not in self.got[i]:
                    if seq > 1:
                        for n in range(max(1, seq - 20), seq):
                            if n not in self.got[i]: self.send(i, bytes(16), 1, n)
                    self.got[i].add(seq)
                    self.data(i, d)
            if time.monotonic() > self.idle:        # as real ones do, which is how a lost reply gets noticed
                self.idle = time.monotonic() + .1
                for i in range(3):
                    if self.peer[i] and self.got[i]: self.send(i, bytes(16), tracked=True)
            if self.gate and self.port.in_waiting:
                buf = self.port.read(99999)
                for f in buf.split(b"\xfd")[:-1]:
                    f += b"\xfd"; self.send(1, bytes(16) + b"\xc1" + struct.pack("<H", len(f)) + struct.pack(">H", self.civ_seq) + f, tracked=True); self.civ_seq += 1
            if self.request and self.peer[2] and time.monotonic() >= next_audio:
                next_audio = max(next_audio + .02, time.monotonic() - .1); ch = 2 if self.request[0x72] == 0x10 else 1
                pcm = b"".join(struct.pack("<h", self.n + k + 1) * ch for k in range(320)); self.n = (self.n + 320) % 30080
                self.send(2, bytes(24) + pcm, tracked=True)

    def data(self, i, d):
        if i == 1:
            if len(d) == 0x16: self.gate = d[0x15] == 4; self.log.append(("gate", d[0x15]))
            elif len(d) > 0x15: self.port.write(d[0x15:])
        if i or len(d) < 0x40: return
        what = d[0x15] if len(d) != 0x80 else "login"
        self.log.append((what, d))
        if what == "login":
            r = bytearray(0x60); r[0x1A:0x1C] = d[0x1A:0x1C]; struct.pack_into("<I", r, 0x1C, 0xABCD1234)
            ok = d[0x40:0x50].rstrip(b"\0") == disguise(self.user) and d[0x50:0x60].rstrip(b"\0") == disguise(self.password)
            if not ok: struct.pack_into("<I", r, 0x30, 0xFEFFFFFF)
            self.send(0, r, tracked=True)
        elif what == 2:
            r = bytearray(0x90); r[0x20:0x30] = bytes(range(16)); r[0x40:0x47] = b"IC-7610"
            if self.busy: r[0x60] = 1; r[0x64:0x64 + len(self.busy)] = self.busy
            self.send(0, r, tracked=True)
        elif what == 3:
            r = bytearray(0x50)
            if self.stuck or d[0x72] == 0x10 and not self.stereo: struct.pack_into("<I", r, 0x30, 0xFFFFFFFF)
            else: self.request = d; struct.pack_into(">H", r, 0x42, self.base + 1); struct.pack_into(">H", r, 0x46, self.base + 2)
            self.send(0, r, tracked=True)
        elif what == 1: self.request = None

    def close(self): self.stop = True; self.join(2); [s.close() for s in self.socks]
