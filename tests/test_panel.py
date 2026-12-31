import asyncio, json, time, unittest, unittest.mock
import numpy as np
from aiohttp.test_utils import TestClient, TestServer
from shackpanel import civ
from shackpanel.audio import Decimator
from shackpanel.cable import Store, Stretch, TARGET
from shackpanel.demo import FakePort
from shackpanel.members import Members, may_transmit
from shackpanel.memory import Memories
from shackpanel.radio import CONTROLS, Radio
from shackpanel.lan import LanPort
from shackpanel.ports import Share, allowed
from shackpanel.radio import Refused
from tests.fake_lan import FakeLan
from shackpanel.server import DEFAULTS, Hub, hash_password


def wait(fn, t=4):
    end = time.time() + t
    while time.time() < end:
        if fn(): return True
        time.sleep(.01)
    return False


class Civ(unittest.TestCase):
    def test_numbers(self):
        self.assertEqual(civ.freq_bytes(14_236_000).hex(" "), "00 60 23 14 00")
        self.assertEqual(civ.freq_value(bytes.fromhex("0060231400")), 14_236_000)
        self.assertEqual(civ.bcd(255, 2), b"\x02\x55")

    def test_split_and_noise(self):
        b = bytearray(b"\x11\x22\xfe\xfe\xe0\x98\x03"); self.assertEqual(civ.take_frames(b), [])
        b += b"\x00\xfd\xfe"; self.assertEqual(civ.take_frames(b), [(0xE0, 0x98, b"\x03\x00")])
        self.assertEqual(b, b"\xfe")

    def test_real_scope_header(self):
        s = civ.ScopeAssembler()
        self.assertIsNone(s.add(bytes.fromhex("27 00 00 01 02 00 00 75 23 14 00 00 00 05 00 00 00")))
        self.assertEqual(s.add(b"\x27\x00\x00\x02\x02abc"), (0, 14_187_500, 14_287_500, 0, b"abc"))

    def test_scope_missing_piece(self):
        s = civ.ScopeAssembler()
        s.add(bytes.fromhex("27 00 00 01 03 00 00 75 23 14 00 00 00 05 00 00 00"))
        self.assertIsNone(s.add(b"\x27\x00\x00\x03\x03abc"))


class Sound(unittest.TestCase):
    def test_seamless_and_filtered(self):
        t = np.arange(48000) / 48000
        x = np.column_stack([10000 * np.sin(2 * np.pi * 1000 * t), 10000 * np.sin(2 * np.pi * 10000 * t)]).astype(np.int16)
        d = Decimator(); parts = np.vstack([d(x[i:i + 960]) for i in range(0, 48000, 960)])
        self.assertEqual(len(parts), 16000)
        self.assertTrue(np.array_equal(parts, Decimator()(x)))
        self.assertAlmostEqual(np.abs(parts[200:, 0]).max(), 10000, delta=100)
        self.assertLess(np.abs(parts[200:, 1]).max(), 50)      # would alias to 6 kHz


class Engine(unittest.TestCase):
    model = "IC-7610"

    def setUp(self):
        self.ports, self.sweeps = [], []
        def opener(): self.ports.append(FakePort(self.model)); return self.ports[-1]
        self.r = Radio(self.model, opener, lambda d: None, lambda *a: self.sweeps.append(a))
        self.r.use(1); self.r.start(); self.assertTrue(wait(lambda: self.r.state["online"]))

    def tearDown(self): self.r.stop(); self.r.join(3)

    def test_state_and_scope(self):
        self.assertEqual(self.r.state["freq"], 14_236_000)
        self.assertEqual(self.r.state["mode"], {"mode": "USB", "data": 1, "filter": 2})
        self.assertTrue(wait(lambda: self.sweeps)); self.assertGreaterEqual(len(self.sweeps[0][4]), 689)

    def test_tuning_coalesces(self):
        for hz in range(14_000_000, 14_001_000): self.r.command("freq", hz)
        self.assertTrue(wait(lambda: self.r.state["freq"] == 14_000_999))
        self.assertLess(sum(1 for b in self.ports[0].sent if b[0] == 0x25 and len(b) == 7), 100)

    def test_all_controls(self):
        for n, v in dict(rfgain=100, squelch=5, nrlevel=9, att=12, preamp=2, agc=3, nb=1, nr=1, notch=1, span=10000, mnotch=1, notchpos=90, notchwidth=2,
                         pbtin=100, pbtout=200, width=20, ipplus=1, digisel=1, digilevel=50, rit=1, ritfreq=-1230, speaker=0, nblevel=77,
                         cwpitch=10, scopemode=1, edge=3, speed=2, ref=-1050).items():
            self.r.command(n, v); self.assertTrue(wait(lambda: self.r.state[n] == v), n)
        self.r.command("band", 3); self.assertTrue(wait(lambda: self.r.state["freq"] == 7_133_840))
        self.assertTrue(wait(lambda: self.r.state["mode"]["mode"] == "LSB"))
        self.r.command("swap", None); self.assertTrue(wait(lambda: self.r.state["freq"] == 50_312_500))

    def test_bad_values_refused(self):
        for n, v in (("freq", 1), ("freq", 145_000_000), ("mode", {"mode": "XX", "data": 0, "filter": 1}), ("att", 7), ("ref", 25), ("ritfreq", 10000), ("agc", 0),
                     ("rfgain", 300), ("ptt", 1), ("tx", 1), ("span", 3), ("band", 99)):
            with self.assertRaises(ValueError, msg=n): self.r.command(n, v)

    def test_real_formats(self):
        self.assertEqual(self.r._build("ritfreq", -1230).hex(" "), "21 00 30 12 01")
        self.assertEqual(self.r._build("ref", 1050).hex(" "), "27 19 00 10 50 00")

    def test_only_what_it_has(self):
        self.assertIsNone(self.r.state.get("afc")); self.assertEqual(self.r.state["width"], 28)
        self.r.command("mode", {"mode": "FM", "data": 0, "filter": 1}); self.assertTrue(wait(lambda: self.r.state["width"] is None, 8))
        self.r.command("mode", {"mode": "USB", "data": 0, "filter": 1}); self.assertTrue(wait(lambda: self.r.state["width"] == 28, 8))

    def test_never_keys(self):
        self.test_all_controls()
        for b in self.ports[0].sent:
            self.assertFalse(b[0] == 0x1C and len(b) > 2, b.hex())
            self.assertNotIn(b[0], (0x17, 0x18))               # CW message, power

    def test_no_changes_while_transmitting(self):
        self.ports[0].tx = 1; self.r.command("freq", 7_000_000); time.sleep(.5)
        self.assertEqual(self.ports[0].freq[0], 14_236_000)

    def test_reconnects(self):
        self.ports[0].dead = True
        self.assertTrue(wait(lambda: not self.r.state["online"]))
        self.assertTrue(wait(lambda: self.r.state["online"], 6)); self.assertEqual(len(self.ports), 2)

    def test_leaves_scope_as_found(self):
        self.r.stop(); self.r.join(3); self.assertFalse(self.ports[0].scope)


class Vhf(Engine):
    model = "IC-9700"
    test_state_and_scope = test_tuning_coalesces = test_all_controls = test_real_formats = test_only_what_it_has = test_bad_values_refused = None
    test_never_keys = test_no_changes_while_transmitting = test_reconnects = test_leaves_scope_as_found = None

    def test_bands_and_limits(self):
        self.assertEqual(self.r.state["freq"], 144_174_000)
        self.r.command("band", 3); self.assertTrue(wait(lambda: self.r.state["freq"] == 1_296_200_000))
        self.r.command("band", 2)           # SUB is on 70 cm, so the radio first says no
        self.assertTrue(wait(lambda: self.r.state["freq"] == 432_222_000))
        for n, v in (("freq", 14_000_000), ("att", 6), ("mode", {"mode": "FM", "data": 2, "filter": 1})):
            with self.assertRaises(ValueError): self.r.command(n, v)

    def test_port_released_when_unused(self):
        with unittest.mock.patch("shackpanel.radio.LINGER", .3):
            self.r.use(-1); self.assertTrue(wait(lambda: self.r.port is None)); self.assertFalse(self.r.state["online"])
            time.sleep(.5); self.assertEqual(len(self.ports), 1)
            self.r.use(1); self.assertTrue(wait(lambda: self.r.state["online"])); self.assertEqual(len(self.ports), 2)


class Mk2(Engine):
    model = "IC-7300MK2"
    test_state_and_scope = test_tuning_coalesces = test_all_controls = test_bad_values_refused = test_real_formats = None
    test_only_what_it_has = test_no_changes_while_transmitting = test_reconnects = test_leaves_scope_as_found = test_never_keys = None

    def test_address_and_controls(self):
        for n, v in dict(att=20, preamp=2, freq=70_200_000).items():
            self.r.command(n, v); self.assertTrue(wait(lambda: self.r.state[n] == v), n)
        self.r.command("swap", None); self.assertTrue(wait(lambda: self.r.state["freq"] == 50_312_500))


class Lan(unittest.TestCase):
    def fake(self, **k): f = FakeLan(**k); f.start(); self.addCleanup(f.close); return f

    def link(self, f, password="secret"):
        self.sound, self.status = [], []
        p = LanPort("127.0.0.1", f.base, "me", password, True, self.sound.append, lambda ok, why: self.status.append(ok)); self.addCleanup(p.close); return p

    def run_radio(self, loss, seconds):
        f, sweeps = self.fake(loss=loss), []
        r = Radio("IC-7610", lambda: self.link(f).open(), lambda d: None, lambda *a: sweeps.append(a)); r.use(1); r.start()
        try:
            self.assertTrue(wait(lambda: r.state["online"], 20)); t = time.time(); r.command("freq", 14_100_000)
            self.assertTrue(wait(lambda: r.state.get("freq") == 14_100_000)); time.sleep(seconds); took = time.time() - t
        finally: r.stop(); r.join(5)
        return f, sweeps, np.frombuffer(b"".join(self.sound), "<i2").reshape(-1, 2), took

    def test_control_scope_sound_and_goodbye(self):
        f, sweeps, pcm, took = self.run_radio(0, 2)
        self.assertGreater(len(sweeps), 8); self.assertEqual(len(sweeps[0][4]), 689)
        self.assertGreater(len(pcm), 16000 * took * .9); step = np.diff(pcm[:, 0].astype(int)); self.assertTrue(set(step) <= {1, -30079})
        self.assertEqual([x[0] for x in f.log if x[0] in ("login", 1, 2, 3)], ["login", 2, 3, 1]); self.assertTrue(wait(lambda: {x for x in f.log if x[0] == "bye"} == {("bye", 1), ("bye", 2), ("bye", 0)}))
        self.assertIn(("gate", 0), f.log); self.assertEqual(self.status[-1], False)

    def test_transmit_sound_never_requested(self):
        f = self.fake(); p = self.link(f).open(); p.close(); ask = [d for w, d in f.log if w == 3][0]
        self.assertEqual((ask[0x70], ask[0x71]), (1, 0))

    def test_lossy_link(self):
        f, sweeps, pcm, took = self.run_radio(.05, 3)
        self.assertGreater(len(sweeps), 8); self.assertGreater(len(pcm), 16000 * took * .85)
        step = np.diff(pcm[:, 0].astype(int)); self.assertLess(sum(s not in (1, -30079) for s in step), 12)

    def test_wrong_password(self):
        with self.assertRaisesRegex(Refused, "username or password"): self.link(self.fake(), "wrong").open()

    def test_in_use(self):
        with self.assertRaisesRegex(Refused, "in use by another computer .SHACK-PC"): self.link(self.fake(busy=b"SHACK-PC")).open()

    def test_back_again_after_leaving(self):
        f = self.fake()
        for _ in range(3): p = self.link(f).open(); self.assertTrue(wait(lambda: self.sound)); p.close()

    def test_mono_only_radio(self):
        f = self.fake(stereo=False); p = self.link(f).open(); self.assertTrue(wait(lambda: self.sound)); p.close()
        a = np.frombuffer(self.sound[0], "<i2").reshape(-1, 2); self.assertTrue((a[:, 0] == a[:, 1]).all())

    def test_radio_vanishes(self):
        f = self.fake(); p = self.link(f).open(); f.stop = True; self.assertTrue(wait(lambda: p.error, 9)); self.assertRaises(Exception, p.read, 1)


class CableSound(unittest.TestCase):
    """Sound from a network radio on its way to another program."""
    def test_pure_and_seamless(self):
        t = np.arange(32000) / 16000; x = (10000 * np.sin(2 * np.pi * 1500 * t)).astype("<i2")
        for speed in (1.0, 1.0003):
            s = Stretch(); y = np.concatenate([s(x[i:i + 320], speed) for i in range(0, 32000, 320)])[1000:-1000]; self.assertAlmostEqual(len(y) + 2000, 96000 / speed, delta=5)
            n = np.arange(len(y)); w = 2 * np.pi * 1500 * speed / 48000; m = np.column_stack([np.sin(w * n), np.cos(w * n)]); fit, *_ = np.linalg.lstsq(m, y, rcond=None)
            self.assertAlmostEqual(np.hypot(*fit), 10000, delta=100); self.assertLess(np.std(y - m @ fit), 30)

    def test_clocks_that_differ(self):
        for ppm in (-150, 150):
            s, due = Store(), 0.0
            for i in range(30000):                  # ten minutes
                s.put(bytes(1280)); due += 960 * (1 + ppm / 1e6); n = int(due); due -= n; s.take(n)
            self.assertEqual((s.gaps, s.dropped), (0, 0)); self.assertAlmostEqual(s.level, TARGET, delta=.05)

    def test_main_only_and_recovers(self):
        s = Store(); b = np.column_stack([np.full(320, 1000), np.full(320, -9000)]).astype("<i2").tobytes()
        self.assertFalse(s.take(480).any()); [s.put(b) for _ in range(15)]; s.take(4800); self.assertTrue((s.take(480) == 1000).all())
        s.take(48000); self.assertEqual(s.gaps, 1); self.assertFalse(s.take(480).any()); [s.put(b) for _ in range(15)]; self.assertTrue(s.take(480).any())
        [s.put(b) for _ in range(60)]; self.assertEqual(s.dropped, 1)


class Ports(unittest.TestCase):
    """A program on a virtual port, with both ends pretend."""
    class Pipe:
        def __init__(self): self.inb, self.out, self.dsr = bytearray(), bytearray(), False
        in_waiting = property(lambda s: len(s.inb))
        def read(self, n):
            if not self.inb: time.sleep(.005)
            d = bytes(self.inb[:n]); del self.inb[:n]; return d
        def write(self, d): self.out += d
        def close(self): pass

    def setUp(self):
        self.fake, self.pipe = FakePort(), self.Pipe()
        self.r = Radio("IC-7610", lambda: self.fake, lambda d: None, lambda *a: None); self.r.start()
        self.s = Share("COM14", self.r, lambda name: self.pipe); self.s.start(); self.addCleanup(self.r.join, 3); self.addCleanup(self.r.stop); self.addCleanup(self.s.join, 3); self.addCleanup(self.s.stop)

    def say(self, body):
        self.pipe.out.clear(); self.pipe.inb += civ.frame(0x98, body)
        self.assertTrue(wait(lambda: self.pipe.out.endswith(b"\xfd"), 9)); return civ.take_frames(self.pipe.out)[0]

    def test_wakes_radio_reads_and_sets(self):
        self.assertFalse(self.r.state["online"])
        self.assertEqual(self.say(b"\x03"), (0xE0, 0x98, b"\x03" + civ.freq_bytes(14_236_000)))
        self.assertEqual(self.say(b"\x25\x00" + civ.freq_bytes(7_074_000))[2], b"\xfb"); self.assertTrue(wait(lambda: self.r.state["freq"] == 7_074_000))
        t = time.time(); [self.say(b"\x03") for _ in range(20)]; self.assertLess(time.time() - t, 3)

    def test_nothing_that_transmits_gets_through(self):
        self.say(b"\x03")
        for b in (b"\x1c\x00\x01", b"\x1c\x01\x02", b"\x17CQ", b"\x18\x00", b"\x18\x01", b"\x28\x00\x01", b"\x1a\x05\x00\x01\x01", b"\x14\x0a\x02\x55", b"\x16\x46\x01", b"\x1c\x02\x01"):
            self.assertEqual(self.say(b)[2], b"\xfa", b.hex()); self.assertNotIn(b, self.fake.sent)
        self.assertEqual(self.say(b"\x1c\x00\x00")[2], b"\xfb"); self.assertNotIn(b"\x1c\x00\x00", self.fake.sent)
        two = {bytes([a, b]) + x for a in range(256) for b in range(256) for x in (b"", b"\x01", b"\x00\x01", b"\x01\x01\x01")}
        ok = {b for b in two if allowed(b)}; self.assertFalse([b for b in ok if b[0] in (0x17, 0x18, 0x28, 0x08, 0x09, 0x0A, 0x0B, 0x0E, 0x13, 0x27)]); self.assertEqual({b for b in ok if b[0] == 0x1C}, {bytes([0x1C, n]) for n in range(4)})

    def test_no_changes_while_transmitting(self):
        self.say(b"\x03"); self.fake.tx = 1; self.assertEqual(self.say(b"\x05" + civ.freq_bytes(7_000_000))[2], b"\xfa"); self.assertEqual(self.fake.freq[0], 14_236_000)


class Web(unittest.IsolatedAsyncioTestCase):
    async def test_radios_page(self):
        import tempfile, pathlib
        f = pathlib.Path(tempfile.mkdtemp()) / "config.json"; f.write_text('{"web_port": 8610, "password_hash": "", "radios": []}')
        c = TestClient(TestServer(Hub({**DEFAULTS, "radios": []}, FakePort, audio=False, path=f).app())); await c.start_server(); self.addAsyncCleanup(c.close); o = f"http://{c.server.host}:{c.server.port}"
        self.assertTrue(str((await c.get("/")).url).endswith("/setup")); self.assertEqual((await c.get("/ws", headers={"Origin": o})).status, 404)
        async def do(op, old=None, **radio): return await (await c.post("/api/radios", json={"op": op, "old": old, "radio": radio}, headers={"Origin": o})).json()
        net = dict(model="IC-7610", name="Shack", host="192.168.1.5", user="me", password="topsecret")
        saved = lambda: json.loads(f.read_text())
        for bad in ({"host": "192.168.1"}, {"host": "192.168.1.500"}, {"host": "a b"}, {"host": ""}, {"password": ""}, {"model": "X"}, {"host": "10.0.0.1:x"}): self.assertIn("error", await do("save", **{**net, **bad}), bad)
        self.assertEqual(saved()["radios"], [])
        d = await do("save", **net); self.assertNotIn("topsecret", json.dumps(d)); self.assertEqual((d["radios"][0]["name"], saved()["web_port"]), ("Shack", 8610))
        with unittest.mock.patch("shackpanel.server.list_cables", lambda: [{"ours": "Pretend Cable", "theirs": "x"}]):
            self.assertIn("error", await do("save", "Shack", **net, cable="Speakers")); d = await do("save", "Shack", **net, cable="Pretend Cable"); self.assertEqual((d["radios"][0]["cable"], saved()["radios"][0]["cable"]), ("Pretend Cable",) * 2)
            self.assertIn("error", await do("save", **{**net, "name": "Other"}, cable="Pretend Cable"))
        d = await do("save", "Shack", **net, cable=""); self.assertNotIn("cable", saved()["radios"][0])
        self.assertIn("error", await do("save", **net)); await do("save", model="IC-9700", name="Two")
        ws = await c.ws_connect("/ws?radio=Shack", headers={"Origin": o}); self.assertEqual(json.loads((await ws.receive()).data)["model"], "Shack")
        d = await do("save", "Shack", **{**net, "name": "Home", "host": "192.168.1.6:50011", "password": ""}); self.assertEqual([r["name"] for r in d["radios"]], ["Home", "Two"])
        self.assertEqual({k: saved()["radios"][0][k] for k in ("host", "password", "control_port")}, {"host": "192.168.1.6", "password": "topsecret", "control_port": 50011}); self.assertEqual(d["radios"][0]["host"], "192.168.1.6:50011")
        async with asyncio.timeout(3):
            while not (await ws.receive()).type.name.startswith("CLOS"): pass
        self.assertIn("error", await do("remove", "Shack")); await do("remove", "Home"); d = await do("remove", "Two"); self.assertEqual((d["radios"], saved()["radios"]), ([], []))
        for h in ({}, {"Origin": "http://evil.example"}): self.assertEqual((await c.post("/api/radios", json={"op": "remove", "old": "x"}, headers=h)).status, 403)
        with unittest.mock.patch("aiohttp.web.BaseRequest.remote", "192.168.1.77"):
            self.assertEqual((await c.post("/api/radios", json={}, headers={"Origin": o})).status, 403); self.assertFalse((await (await c.get("/api/radios")).json())["local"])

    async def test_test_button_over_network(self):
        fake = FakeLan(); fake.start(); self.addCleanup(fake.close); r = dict(name="A", model="IC-7610", host="127.0.0.1", user="me", password="secret", control_port=fake.base)
        c = TestClient(TestServer(Hub({**DEFAULTS, "radios": [r]}, audio=False).app())); await c.start_server(); self.addAsyncCleanup(c.close); o = f"http://{c.server.host}:{c.server.port}"
        ws = await c.ws_connect("/ws", headers={"Origin": o})
        async def online():
            async with asyncio.timeout(15):
                while not (isinstance((m := await ws.receive()).data, str) and json.loads(m.data).get("online")): pass
        await online()
        async def test(**k): return await (await c.post("/api/radios", json={"op": "test", "old": "A", "radio": {**r, "host": f"127.0.0.1:{fake.base}", "password": "", **k}}, headers={"Origin": o})).json()
        self.assertIn("calls itself IC-7610", (await test())["result"]); self.assertIn("username or password", (await test(password="nope"))["error"]); await online()

    async def test_same_model_twice(self):
        c, o = await self.client(radios=[{"model": "IC-7610", "name": "Home", "host": "x", "user": "u", "password": "topsecret"}, {"model": "IC-7610"}])
        h = (await (await c.ws_connect("/ws", headers={"Origin": o})).receive()).data; self.assertEqual((json.loads(h)["model"], list(json.loads(h)["radios"])), ("Home", ["Home", "IC-7610"])); self.assertNotIn("topsecret", h)

    async def client(self, **cfg):
        c = TestClient(TestServer(Hub({**DEFAULTS, **cfg}, FakePort, audio=False).app())); await c.start_server()
        self.addAsyncCleanup(c.close); return c, f"http://{c.server.host}:{c.server.port}"

    async def test_panel_talks(self):
        c, o = await self.client()
        ws = await c.ws_connect("/ws", headers={"Origin": o})
        self.assertEqual(json.loads((await ws.receive()).data)["t"], "hello")
        tuned = refused = scope = False
        async with asyncio.timeout(5):
            while not (tuned and refused and scope):
                m = await ws.receive()
                if isinstance(m.data, bytes): scope = True; continue
                d = json.loads(m.data)
                if d.get("online"):
                    await ws.send_json({"c": "freq", "v": 14_100_000}); await ws.send_json({"c": "ptt", "v": 1})
                refused |= d["t"] == "refused"; tuned |= d.get("freq") == 14_100_000

    async def test_two_radios_apart(self):
        c, o = await self.client(); a, b = [await c.ws_connect("/ws?radio=" + m, headers={"Origin": o}) for m in ("IC-7610", "IC-9700")]
        async def freq(ws, want=None):
            async with asyncio.timeout(5):
                while True:
                    m = await ws.receive()
                    if isinstance(m.data, str) and (f := json.loads(m.data).get("freq")) and want in (None, f): return f
        self.assertEqual((await freq(a), await freq(b)), (14_236_000, 144_174_000))
        for ws in (a, b):
            async with asyncio.timeout(5):
                while not (isinstance((m := await ws.receive()).data, str) and json.loads(m.data).get("online")): pass
        await b.send_json({"c": "freq", "v": 144_300_000}); await freq(b, 144_300_000)
        await a.send_json({"c": "freq", "v": 14_100_000}); await freq(a, 14_100_000)

    async def test_memories(self):
        import tempfile, pathlib
        f = pathlib.Path(tempfile.mkdtemp()) / "memories.json"
        c = TestClient(TestServer(Hub(dict(DEFAULTS), FakePort, audio=False, memories=f).app())); await c.start_server(); self.addAsyncCleanup(c.close)
        o = f"http://{c.server.host}:{c.server.port}"; a = await c.ws_connect("/ws", headers={"Origin": o})
        async def until(test):
            async with asyncio.timeout(5):
                while True:
                    m = await a.receive()
                    if isinstance(m.data, str) and test(d := json.loads(m.data)): return d
        async def mem(**v): await a.send_json({"c": "mem", "v": v})
        await until(lambda d: d.get("online"))
        await mem(op="addbank", name="  Nets "); b = (await until(lambda d: d["t"] == "memories"))["banks"][1]; self.assertEqual(b["name"], "Nets")
        await mem(op="add", bank=b["id"], name="Sunday net"); m = (await until(lambda d: d["t"] == "memories"))["banks"][1]["items"][0]
        self.assertEqual((m["freq"], m["mode"]["mode"]), (14_236_000, "USB"))
        await a.send_json({"c": "band", "v": 3}); await until(lambda d: d.get("freq") == 7_133_840)
        await mem(op="recall", id=m["id"]); await until(lambda d: d.get("freq") == 14_236_000)
        await mem(op="delbank", bank=b["id"]); await until(lambda d: d["t"] == "refused")
        await mem(op="edit", id=m["id"], name="Net", bank="general"); d = await until(lambda d: d["t"] == "memories"); self.assertEqual(d["banks"][0]["items"][0]["name"], "Net")
        self.assertEqual(Memories(f).banks, d["banks"])
        await mem(op="del", id=m["id"]); d = await until(lambda d: d["t"] == "memories"); self.assertEqual(d["banks"][0]["items"], [])
        f.write_text("{broken"); self.assertEqual(len(Memories(f).banks), 1); self.assertEqual(len(list(f.parent.glob("memories-unreadable*"))), 1)

    async def test_mac_download(self):
        import io, zipfile
        c, _ = await self.client(password_hash=hash_password("correct horse")); self.assertEqual((await c.get("/mac")).status, 401)
        await c.post("/login", data={"password": "correct horse"}); z = zipfile.ZipFile(io.BytesIO(await (await c.get("/mac")).read()))
        n = z.namelist(); self.assertIn("ShackPanel-Mac/install.sh", n); self.assertIn("ShackPanel-Mac/shackpanel/web/app.js", n)
        self.assertNotIn(b"password_hash", z.read("ShackPanel-Mac/config.json")); self.assertFalse(b"\r" in z.read("ShackPanel-Mac/install.sh"))

    async def test_stop_needs_key(self):
        c, _ = await self.client(); self.assertEqual((await c.post("/stop")).status, 403)

    async def test_other_sites_blocked(self):
        c, _ = await self.client()
        self.assertEqual((await c.get("/ws", headers={"Origin": "http://evil.example"})).status, 403)
        self.assertEqual((await c.get("/", headers={"Host": "evil.example"})).status, 403)

    async def test_password(self):
        c, o = await self.client(password_hash=hash_password("correct horse"))
        self.assertEqual((await c.get("/ws", headers={"Origin": o})).status, 401)
        self.assertEqual((await c.get("/app.js")).status, 401)
        self.assertEqual((await c.get("/app.js", headers={"Cookie": "shackpanel=guess"})).status, 401)
        self.assertIn("Password", await (await c.get("/")).text())
        r = await c.post("/login", data={"password": "nope"}, allow_redirects=False); self.assertNotIn("shackpanel", r.cookies)
        r = await c.post("/login", data={"password": "correct horse"}, allow_redirects=False); self.assertIn("shackpanel", r.cookies)
        ws = await c.ws_connect("/ws", headers={"Origin": o})      # the test browser keeps the cookie
        self.assertEqual(json.loads((await ws.receive()).data)["t"], "hello")


class Club(unittest.IsolatedAsyncioTestCase):
    """Members, control of the radio, and licence limits."""
    P = "correct horse"

    async def asyncSetUp(self):
        import tempfile, pathlib
        self.f = pathlib.Path(tempfile.mkdtemp()) / "members.json"
        self.hub = Hub({**DEFAULTS, "password_hash": hash_password(self.P)}, FakePort, audio=False, members=self.f)
        self.s = TestServer(self.hub.app()); await self.s.start_server(); self.addAsyncCleanup(self.s.close); self.o = f"http://{self.s.host}:{self.s.port}"
        self.boss = await self.login("", self.P)

    async def login(self, call, password):
        import aiohttp
        c = TestClient(self.s, cookie_jar=aiohttp.CookieJar(unsafe=True)); self.addAsyncCleanup(c.session.close)
        c.r = await c.post("/login", data={"call": call, "password": password}, allow_redirects=False); return c

    async def do(self, c, **d):
        r = await c.post("/api/members", json=d, headers={"Origin": self.o}); return await r.json() if r.status == 200 else r.status

    async def member(self, call, licence="Full", role="operate", bands=None):
        d = await self.do(self.boss, op="save", old=None, member=dict(call=call, name="x", licence=licence, role=role, bands=bands)); c = await self.login(call.lower(), d["password"])
        self.assertTrue(str((await c.get("/")).url).endswith("/password")); self.assertEqual((await c.get("/ws", headers={"Origin": self.o})).status, 403)
        r = await c.post("/password", data=dict(old=d["password"], new="my own password", again="my own password"), headers={"Origin": self.o}, allow_redirects=False); self.assertEqual(r.status, 302); return c

    async def ws(self, c): return await c.ws_connect("/ws", headers={"Origin": self.o})

    async def until(self, ws, test, t=6):
        async with asyncio.timeout(t):
            while True:
                m = await ws.receive(); self.assertFalse(m.type.name.startswith("CLOS"))
                if isinstance(m.data, str) and test(d := json.loads(m.data)): return d

    async def test_control(self):
        a, b, l = await self.member("G4AAA"), await self.member("M7BBB", "Foundation"), await self.member("2E0CCC", "Intermediate", "listen")
        A, B, L = await self.ws(a), await self.ws(b), await self.ws(l); await self.until(A, lambda d: d.get("online")); refused = lambda d: d["t"] == "refused"
        rig = self.hub.rigs["IC-7610"]; f0 = rig.radio.state["freq"]
        for c in ("freq", "swap", "band", "rfgain"): await A.send_json({"c": c, "v": 14_100_000}); self.assertIn("take control", (await self.until(A, refused))["why"])
        await A.send_json({"c": "control", "v": 1}); await self.until(A, lambda d: d["t"] == "control" and d["mine"]); d = await self.until(B, lambda d: d["t"] == "control" and d["holder"]); self.assertEqual((d["holder"], d["mine"]), ("G4AAA", False))
        await B.send_json({"c": "control", "v": 1}); self.assertIn("G4AAA has control", (await self.until(B, refused))["why"]); await B.send_json({"c": "freq", "v": 7_000_000}); await self.until(B, refused)
        for m in ({"c": "control", "v": 1}, {"c": "freq", "v": 7_000_000}, {"c": "mem", "v": {"op": "add", "bank": "general", "name": "x"}}): await L.send_json(m); self.assertIn("listening only", (await self.until(L, refused))["why"])
        for m in ({"op": "delbank", "bank": "general"}, {"op": "addbank", "name": "x"}): await A.send_json({"c": "mem", "v": m}); self.assertIn("administrator", (await self.until(A, refused))["why"])
        self.assertEqual(rig.radio.state["freq"], f0); await A.send_json({"c": "freq", "v": 14_100_000}); await self.until(L, lambda d: d.get("freq") == 14_100_000)
        rig.control["last"] -= 16 * 60; await B.send_json({"c": "control", "v": 1}); await self.until(B, lambda d: d["t"] == "control" and d["mine"]); await A.send_json({"c": "freq", "v": 14_200_000}); await self.until(A, refused)
        await B.close(); await asyncio.sleep(.1); await A.send_json({"c": "control", "v": 1}); await self.until(A, refused); rig.control["seen"] -= 61; await A.send_json({"c": "control", "v": 1}); await self.until(A, lambda d: d["t"] == "control" and d["mine"])
        O = await self.ws(self.boss); await O.send_json({"c": "control", "v": 1}); await self.until(O, lambda d: d["t"] == "control" and d["mine"]); self.assertTrue(any("from G4AAA" in e["what"] for e in self.hub.members.log))

    async def test_keeping_people_out(self):
        self.assertIn("error", await self.do(self.boss, op="save", old=None, member=dict(call="FRED", licence="Full", role="admin")))
        a = await self.member("G4AAA"); W = await self.ws(a)
        for p in ("/api/members", "/api/radios", "/api/cables", "/mac"): self.assertEqual((await a.get(p)).status, 403, p)
        for p in ("/members", "/setup"): self.assertEqual((await a.get(p, allow_redirects=False)).status, 302, p)
        self.assertEqual(await self.do(a, op="save", old="G4AAA", member=dict(call="G4AAA", licence="Full", role="admin")), 403); self.assertEqual((await a.post("/api/radios", json={"op": "remove", "old": "IC-7610"}, headers={"Origin": self.o})).status, 403)
        self.assertEqual((await self.boss.post("/api/members", json={"op": "remove", "old": "G4AAA"}, headers={"Origin": "http://evil.example"})).status, 403)
        self.assertNotIn("hash", json.dumps((await self.do(self.boss, op="rule", rule="own"))["members"]))
        cookie = a.r.cookies["shackpanel"].value; now = self.hub.members.session("G4AAA"); call, until, sig = now.split(".")
        ok = self.hub.members.from_session; self.assertTrue(ok(now)); self.assertIsNone(ok(cookie))        # the temporary password's session has ended
        for bad in (f"G4AAA.{int(until) + 1}.{sig}", f"G4AAB.{until}.{sig}", f".{until}.{sig}", "G4AAA", "G4AAA..", f"G4AAA.{until}.\u00e9", "", f"G4AAA.1.{self.hub.members._sign('G4AAA', 1)}"): self.assertIsNone(ok(bad), bad)
        d = await self.do(self.boss, op="save", old="G4AAA", member=dict(call="G4AAA", licence="Full", role="operate", bands=None, active=False)); self.assertIsNone(d["password"])
        async with asyncio.timeout(4):
            while not (await W.receive()).type.name.startswith("CLOS"): pass
        self.assertEqual((await a.get("/ws", headers={"Origin": self.o})).status, 401); self.assertNotIn("shackpanel", (await self.login("G4AAA", "my own password")).r.cookies)

    async def test_changes_of_password_and_callsign(self):
        a = await self.member("M7AAA", "Foundation"); bad = lambda **d: a.post("/password", data=d, headers={"Origin": self.o})
        for old, new, again in (("wrong", "another long one", "another long one"), ("my own password", "short", "short"), ("my own password", "another long one", "different")): self.assertIn("<p>", await (await bad(old=old, new=new, again=again)).text())
        await self.do(self.boss, op="save", old="M7AAA", member=dict(call="g4zzz", licence="Full", role="admin", bands=None)); self.assertEqual(list(json.loads(self.f.read_text())["members"]), ["G4ZZZ"])
        z = await self.login("g4zzz ", "my own password"); self.assertEqual((await z.get("/api/members")).status, 200); self.assertIn("own access", (await self.do(z, op="remove", old="G4ZZZ"))["error"])
        self.assertTrue(Members(self.f).check("G4ZZZ", "my own password")); d = await self.do(self.boss, op="password", old="G4ZZZ"); self.assertEqual((await z.get("/api/members")).status, 401); self.assertIsNone(self.hub.members.check("G4ZZZ", "my own password")); self.assertNotIn(d["password"], self.f.read_text())
        self.assertNotIn(d["password"], self.f.with_name("members-log.jsonl").read_text())

    async def test_guessing_is_stopped(self):
        await self.member("G4AAA")
        with unittest.mock.patch("shackpanel.server.asyncio.sleep", unittest.mock.AsyncMock()):
            for _ in range(6): self.assertEqual((await self.login("G4AAA", "guess")).r.status, 200)
            self.assertEqual((await self.login("G4AAA", "my own password")).r.status, 429)
        for k in self.hub.wrong: self.hub.wrong[k] = (9, time.monotonic() - 301)
        self.assertEqual((await self.login("G4AAA", "my own password")).r.status, 302)

    async def test_no_members_without_a_password(self):
        c = TestClient(TestServer(Hub(dict(DEFAULTS), FakePort, audio=False).app())); await c.start_server(); self.addAsyncCleanup(c.close)
        r = await c.post("/api/members", json=dict(op="save", old=None, member=dict(call="G4AAA", licence="Full", role="admin")), headers={"Origin": f"http://{c.server.host}:{c.server.port}"}); self.assertIn("shack password first", (await r.json())["error"])

    def test_licence_limits(self):
        def w(lic, khz, rule="own", bands=None, role="operate", wide=3):
            try: return may_transmit(dict(licence=lic, role=role, bands=bands), rule, khz * 1000, (khz + wide) * 1000)
            except ValueError: return 0
        F, I, U = "Foundation", "Intermediate", "Full"
        for khz, want in {14074: (25, 100, 1000), 1900: (25, 32, 32), 1848: (25, 32, 32), 5354: (0, 0, 100), 5360: (0, 0, 0), 7197: (25, 100, 1000), 7198: (0, 0, 0), 6999: (0, 0, 0), 3798: (0, 0, 0), 10110: (25, 100, 400), 50500: (25, 100, 1000), 51500: (25, 100, 100),
                          70200: (25, 100, 160), 145000: (25, 100, 1000), 146000: (0, 0, 0), 430500: (25, 40, 40), 431500: (0, 0, 0), 433000: (25, 100, 400), 1296200: (0, 100, 400), 27555: (0, 0, 0)}.items(): self.assertEqual((w(F, khz), w(I, khz), w(U, khz)), want, khz)
        self.assertEqual((w(F, 14074, "club"), w(I, 14074, "club"), w(U, 14074, "club")), (0, 0, 1000)); self.assertEqual((w(U, 14074, bands=["7"]), w(U, 7074, bands=["7"]), w(U, 14074, bands=[]), w(U, 14074, role="listen"), w("", 14074, role="admin")), (0, 1000, 0, 0, 0))


if __name__ == "__main__": unittest.main()
