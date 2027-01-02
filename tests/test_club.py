"""The club website and the app's side of it, with a pretend radio. Nothing leaves this computer."""
import asyncio, json, pathlib, tempfile, threading, time, unittest, unittest.mock
from aiohttp.test_utils import TestClient, TestServer
from club.calendar import Calendar
from club.members import Members, rights, tuning
from club.site import Site
from shackpanel import civ, club
from shackpanel.demo import FakePort
from shackpanel.radio import Radio
from shackpanel.ports import Share
from shackpanel.server import DEFAULTS, Hub
from tests.fake_lan import FakeLan
from tests.test_panel import Ports, wait

BOSS, PW = "an admin password", "my own password"
RADIO = dict(name="Club", model="IC-7610", host="127.0.0.1", user="me", password="secret", bands=["14", "21", "28"], idle=60)


class Rules(unittest.TestCase):
    def test_licence_limits(self):
        def w(lic, khz, rule="own", bands=None):
            tx, _ = rights(dict(licence=lic, role="member", bands=bands), rule); return max([x for a, b, x in tx if a <= khz * 1000 <= b], default=0)
        for khz, want in {14074: (25, 100, 1000), 1900: (25, 32, 32), 5354: (0, 0, 100), 5360: (0, 0, 0), 7201: (0, 0, 0), 10110: (25, 100, 400), 51500: (25, 100, 100), 70200: (25, 100, 160), 146001: (0, 0, 0),
                          430500: (25, 40, 40), 431500: (0, 0, 0), 433000: (25, 100, 400), 1296200: (0, 100, 400), 27555: (0, 0, 0)}.items(): self.assertEqual(tuple(w(x, khz) for x in ("Foundation", "Intermediate", "Full")), want, khz)
        self.assertEqual([w(x, 14074, "club") for x in ("Foundation", "Intermediate", "Full", "")], [0, 0, 1000, 0]); self.assertEqual((w("Full", 14074, bands=["7"]), w("Full", 7074, bands=["7"])), (0, 1000))
        self.assertEqual(tuning(["14", "21", "28", "50"]), [(14_000_000, 14_350_000), (21_000_000, 21_450_000), (28_000_000, 29_700_000), (50_000_000, 52_000_000)])

    def test_band_limits_hold(self):
        fake = FakePort(); r = Radio("IC-7610", lambda: fake, lambda d: None, lambda *a: None); r.limits = tuning(["14", "21", "28"]); r.use(1); r.start(); pipe = Ports.Pipe()
        s = Share("COM14", r, lambda n: pipe); s.start()
        try:
            self.assertTrue(wait(lambda: r.state["online"])); B = lambda hz: civ.freq_bytes(hz)
            for n, v in (("freq", 7_074_000), ("freq", 14_350_001), ("band", 3), ("band", 2), ("band", 10), ("recall", {"freq": 3_700_000, "mode": {"mode": "LSB", "data": 0, "filter": 1}})):
                with self.assertRaisesRegex(ValueError, "not be used on that band"): r.command(n, v)
            def say(b): pipe.out.clear(); pipe.inb.extend(civ.frame(0x98, b)); self.assertTrue(wait(lambda: pipe.out.endswith(b"\xfd"), 5)); return civ.take_frames(pipe.out)[0][2]
            for b in (b"\x05" + B(7_074_000), b"\x25\x00" + B(7_074_000), b"\x25\x01" + B(3_573_000), b"\x07\xb0", b"\x05" + B(7_074_000)[:4]): self.assertEqual(say(b), b"\xfa", b.hex())
            self.assertEqual(fake.freq, [14_236_000, 50_312_500]); self.assertEqual(say(b"\x25\x00" + B(21_074_000)), b"\xfb"); self.assertEqual(fake.freq[0], 21_074_000)
            r.command("swap", None); time.sleep(.6); self.assertEqual(fake.freq[0], 21_074_000)                    # the other VFO is on 6 m
            r.command("band", 5); self.assertTrue(wait(lambda: fake.freq[0] == 14_000_000))                         # the pretend band memory says 7 MHz
        finally: s.stop(); s.join(3); r.stop(); r.join(3)


class Diary(unittest.TestCase):
    """The booking rules, on a pretend clock."""
    def setUp(self):
        self.now = 1_800_000_000 // 3600 * 3600 + 600; p = unittest.mock.patch("club.calendar.time.time", lambda: self.now); p.start(); self.addCleanup(p.stop)
        self.h, self.log = self.now - 600, []; self.path = pathlib.Path(tempfile.mkdtemp()) / "bookings.json"; self.c = Calendar(self.path, lambda *a: self.log.append(a))

    def test_booking(self):
        c, h = self.c, self.h; c.book("A", h + 7200, 3600); self.assertEqual(Calendar(self.path, None).all, c.all)
        for who, at, n, why in (("A", h + 7200, 1800, "already booked that"), ("B", h + 7200, 1800, "A has just"), ("B", h + 9000, 1800, "A has just"), ("B", h + 5400, 3600, "part of that hour"), ("B", h - 1800, 1800, "has gone"), ("B", h + 100, 1800, "half hour"),
                                ("B", h + 3600, 5400, "half hour"), ("B", h + 3600, 0, "half hour"), ("B", float(h + 3600), 1800, "half hour"), ("B", True, 1800, "half hour"), ("B", h + 400 * 86400, 1800, "year")):
            with self.assertRaisesRegex(ValueError, why): c.book(who, at, n)
        c.book("B", h + 5400, 1800); c.book("B", h + 10800, 1800); self.assertEqual([b["call"] for b in c.all], ["B", "A", "B"])            # end to end is fine
        with self.assertRaisesRegex(ValueError, "two bookings"): c.book("B", h + 90000, 1800)
        with self.assertRaisesRegex(ValueError, "C is on the radio"): c.book("A", h, 1800, "C")
        c.book("A", h, 1800, "A"); self.assertEqual(c.active()["call"], "A")                                                                 # part way through a half hour
        with self.assertRaisesRegex(ValueError, "only the person"): c.cancel("B", c.all[0]["id"])
        c.cancel("X", c.all[0]["id"], admin=True); self.assertRaises(ValueError, c.cancel, "B", "nothing"); c.rename("B", "Z"); c.rename("A"); self.assertEqual([b["call"] for b in c.all], ["Z", "Z"]); self.assertEqual(Calendar(self.path, None).all, c.all)

    def test_no_show(self):
        c, h = self.c, self.h; c.book("A", h + 3600, 3600); self.now = h + 3600 + 600; c.tidy(); self.assertTrue(c.all); self.now += 1; c.tidy(); self.assertFalse(c.all); self.assertIn("released", self.log[-1][1])
        h += 7200; c.book("A", h, 3600); self.now = h + 500; c.tidy("A", self.now); self.now = h + 1090; c.tidy(); self.assertTrue(c.all); c.tidy("B", self.now); self.now += 20; c.tidy(); self.assertFalse(c.all)     # left after 500 s
        self.now = h + 3600 + 1500; c.book("A", h + 3600, 3600); self.now += 590; c.tidy(); self.assertTrue(c.all); self.now = h + 7200 + 1; c.tidy("A", self.now); self.assertFalse(c.all)                   # booked late: ten minutes from then


class Website(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.dir = pathlib.Path(tempfile.mkdtemp()); self.site = Site(BOSS, self.dir); self.s = TestServer(self.site.app()); await self.s.start_server(); self.addAsyncCleanup(self.s.close)
        import aiohttp
        self.new = lambda: TestClient(self.s, cookie_jar=aiohttp.CookieJar(unsafe=True)); self.boss = self.new(); self.addAsyncCleanup(self.boss.session.close); self.c = self.new(); self.addAsyncCleanup(self.c.session.close)
        await self.boss.post("/login", data={"call": "", "password": BOSS}); d = await self.do(op="radio", radio=RADIO); self.assertEqual(d["radio"]["bands"], ["14", "21", "28"]); self.assertNotIn("secret", json.dumps(d))

    async def do(self, c=None, **d):
        r = await (c or self.boss).post("/api/admin", json=d); return await r.json() if r.status == 200 else r.status

    async def app(self, path, session="", **d):
        r = await self.c.post("/api/" + path, json=d, headers={"Authorization": "Bearer " + session}); t = await r.text()
        return r.status, json.loads(t) if t.startswith("{") else t

    async def member(self, call, licence="Full", role="member", bands=None):
        d = await self.do(op="save", old=None, member=dict(call=call, licence=licence, role=role, bands=bands)); _, me = await self.app("login", call=call.lower(), password=d["password"]); self.assertTrue(me["must_change"])
        self.assertEqual((await self.app("start", me["session"]))[0], 403); return (await self.app("password", me["session"], old=d["password"], new=PW))[1]["session"]

    async def test_one_at_a_time(self):
        a, b = await self.member("G4AAA"), await self.member("M7BBB", "Foundation"); st, x = await self.app("start", a)
        self.assertEqual((st, x["password"], x["ranges"], x["tx"][0]), (200, "secret", [[14_000_000, 14_350_000], [21_000_000, 21_450_000], [28_000_000, 29_700_000]], [14_000_000, 14_350_000, 1000]))
        st, y = await self.app("start", b); self.assertEqual((st, y["error"]), (409, "in use by G4AAA")); self.assertNotIn("secret", json.dumps(y))
        self.assertEqual((await self.app("start", a, lease=x["lease"]))[1]["lease"], x["lease"]); self.assertEqual((await self.app("beat", a, lease=x["lease"]))[0], 200); self.assertEqual((await self.app("beat", b, lease=x["lease"]))[0], 410)
        z = (await self.app("start", a))[1]; self.assertNotEqual(z["lease"], x["lease"]); self.assertEqual((await self.app("beat", a, lease=x["lease"]))[0], 410)    # another computer takes over
        self.assertEqual(Site(BOSS, self.dir).current()["call"], "G4AAA")                                          # a restart does not lose track
        self.site.lent["seen"] -= 121; st, y = await self.app("start", b); self.assertEqual((st, y["tx"]), (200, [])); self.assertIn("only a Full", y["txwhy"])
        await self.app("beat", b, lease=y["lease"], done=True); self.assertIsNone(self.site.lent); y = (await self.app("start", b))[1]
        await self.do(op="rule", rule="own"); self.assertEqual((await self.app("beat", b, lease=y["lease"]))[1]["tx"][0][2], 25); await self.do(op="end"); self.assertEqual((await self.app("beat", b, lease=y["lease"]))[0], 410)
        w = [e["what"] for e in self.site.members.log]; [self.assertTrue(any(t in x for x in w), t) for t in ("connected", "in use by G4AAA", "lost touch", "ended M7BBB")]

    async def test_listen_only(self):
        add = lambda old=None, **m: self.do(op="save", old=old, member={**dict(licence="Listen only", role="member", bands=None), **m})
        for bad in ("", "AB", "SAM SMITH", "12345", "SAM.S", "-SAM", "A" * 17, "SAM<B>"): self.assertIn("username is", (await add(call=bad)).get("error", ""), bad)
        self.assertIn("callsign", (await add(call="SAM-S", licence="Foundation"))["error"])
        d = await add(call="Sam-S", under18=True); self.assertEqual([(m["call"], m["under18"]) for m in d["members"]], [("SAM-S", True)])
        st, me = await self.app("login", call="sam-s", password=d["password"]); self.assertEqual((st, me["call"], me["licence"]), (200, "SAM-S", "Listen only")); self.assertNotIn("under18", me)
        s = (await self.app("password", me["session"], old=d["password"], new=PW))[1]["session"]
        for rule in ("club", "own"):
            await self.do(op="rule", rule=rule); st, x = await self.app("start", s); self.assertEqual((st, x["tx"], x["txwhy"]), (200, [], "this is a listen only account")); self.assertTrue(x["ranges"])
        b = await self.member("G4BBB"); st, y = await self.app("start", b); self.assertEqual((st, y["error"]), (409, "in use by SAM-S")); self.assertNotIn("18", json.dumps(self.site.members.log[-3:][0]["what"]))
        d = await add(old="SAM-S", call="M7SAM", licence="Foundation"); m = next(m for m in d["members"] if m["call"] == "M7SAM"); self.assertTrue(m["under18"]); self.assertIsNone(d["password"] if "password" in d else None); self.assertIsNone(self.site.lent)
        self.assertEqual((await self.app("start", s))[0], 401); st, me = await self.app("login", call="M7SAM", password=PW); self.assertEqual((st, me["must_change"]), (200, False)); st, x = await self.app("start", me["session"]); self.assertEqual(x["tx"][0][2], 25)
        self.assertEqual((await add(old="M7SAM", call="M7SAM", under18=False))["members"][1]["under18"], False); self.assertEqual((await self.app("beat", me["session"], lease=x["lease"]))[1]["tx"], [])    # back to listening, at once
        del self.site.members.people["G4BBB"]["under18"]; self.assertEqual((await self.do(op="save", old="G4BBB", member=dict(call="G4BBB", licence="Full", role="member", bands=None)))["members"][0]["under18"], False)    # saved by an older version

    async def test_calendar(self):
        a, b = await self.member("G4AAA"), await self.member("SAM", "Listen only"); cal = self.site.calendar; web = {}; t = time.time; off = [0]
        for p in ("club.site.time.time", "club.calendar.time.time"): q = unittest.mock.patch(p, lambda: t() + off[0]); q.start(); self.addCleanup(q.stop)
        for who in ("G4AAA", "SAM"): web[who] = self.new(); self.addAsyncCleanup(web[who].session.close); await web[who].post("/login", data={"call": who, "password": PW})
        async def do(who, **d): r = await (web.get(who) or who).post("/api/calendar", json=d); return await r.json() if r.status == 200 else r.status
        h = (int(t()) // 1800 + 2) * 1800; self.assertEqual(await do(self.c, op="book", start=h, length=1800), 401); self.assertEqual((await self.c.get("/api/calendar")).status, 401)
        d = await do("G4AAA", op="book", start=h, length=1800); self.assertEqual([x["call"] for x in d["bookings"]], ["G4AAA"]); self.assertIn("just booked", (await do("SAM", op="book", start=h, length=3600))["error"]); ident = d["bookings"][0]["id"]
        self.assertIn("only the person", (await do("SAM", op="cancel", id=ident))["error"]); self.assertEqual((await web["SAM"].post("/api/calendar", json=dict(op="cancel", id=ident), headers={"Origin": "http://evil.example"})).status, 403)
        for bad in ({}, {"op": "x"}, {"op": "book"}, {"op": "book", "start": "1", "length": 1800}): self.assertIn("error", await do("SAM", **bad))
        self.assertIn("error", await do(self.boss, op="book", start=h + 7200, length=1800))                         # the site password is nobody
        for who, there, gone in (("SAM", "calendar.js", "/manage"), ("G4AAA", "calendar.js", "admin.js")): x = await (await web[who].get("/")).text(); self.assertIn(there, x); self.assertNotIn(gone, x); self.assertNotIn("admin.js", await (await web[who].get("/manage")).text())
        self.assertIn("admin.js", await (await self.boss.get("/")).text()); self.assertIn("New password", await (await web["SAM"].get("/password")).text())
        st, x = await self.app("start", b); self.assertEqual((st, x["next"]["call"]), (200, "G4AAA")); self.assertAlmostEqual(x["next"]["in"], h - t(), delta=3); off[0] = h - t() - 20; self.site.lent["seen"] = t() + off[0]; self.assertEqual((await self.app("beat", b, lease=x["lease"]))[0], 200)
        off[0] += 21; st, y = await self.app("beat", b, lease=x["lease"]); self.assertEqual(st, 410); self.assertIn("G4AAA has booked", y); st, y = await self.app("start", b); self.assertEqual((st, y["error"]), (409, "booked by G4AAA")); self.assertAlmostEqual(y["left"], 1800, delta=5); self.assertNotIn("secret", json.dumps(y))
        st, x = await self.app("start", a); self.assertEqual((st, x["next"]), (200, None)); off[0] += 1000
        self.assertEqual(Site(BOSS, self.dir).calendar.active()["call"], "G4AAA"); self.site.lent["seen"] = t() + off[0]; self.assertEqual((await self.app("beat", a, lease=x["lease"]))[0], 200); await self.app("beat", a, lease=x["lease"], done=True)
        self.assertEqual((await self.app("start", b))[0], 409); off[0] += 601; self.assertEqual((await self.app("start", b))[0], 200)                # released ten minutes after they left
        d = await do("SAM", op="book", start=h + 86400, length=1800); await self.do(op="save", old="SAM", member=dict(call="M7SAM", licence="Foundation", role="member", bands=None)); self.assertEqual([x["call"] for x in cal.all], ["M7SAM"])
        await self.do(op="remove", old="M7SAM"); self.assertEqual(cal.all, [])

    async def test_shut_out(self):
        a = await self.member("G4AAA"); x = (await self.app("start", a))[1]; await self.do(op="save", old="G4AAA", member=dict(call="G4AAA", licence="Full", role="member", bands=None, active=False)); self.assertIsNone(self.site.lent)
        self.assertEqual([(await self.app(p, a, lease=x["lease"]))[0] for p in ("start", "beat")], [401, 401]); self.assertEqual((await self.app("login", call="G4AAA", password=PW))[0], 403)
        for s in ("", "admin.x", self.site.admin_token, "G4AAA.9999999999.x", a[:-1] + "0", "\u00e9"): self.assertEqual((await self.app("start", s))[0] if s.isascii() else 401, 401, s)
        self.assertEqual((await self.c.get("/api/admin")).status, 401); self.assertEqual(await self.do(self.c, op="end"), 401)
        b = await self.member("G4BBB"); await self.c.post("/login", data={"call": "G4BBB", "password": PW}); self.assertEqual(await self.do(self.c, op="end"), 401); self.assertNotIn("admin.js", await (await self.c.get("/")).text())
        self.assertEqual((await self.boss.post("/api/admin", json={"op": "end"}, headers={"Origin": "http://evil.example"})).status, 403); self.assertNotIn("secret", await (await self.boss.get("/api/admin")).text())
        self.assertNotIn(PW, "".join(f.read_text() for f in self.dir.iterdir())); self.assertNotIn("secret", (self.dir / "members-log.jsonl").read_text())

    async def test_keys_and_expiry(self):
        import time; a = await self.member("G4AAA"); until = int(a.split(".")[1]); self.assertAlmostEqual(until, time.time() + 90 * 86400, delta=60); m = self.site.members
        self.assertTrue(m.from_session(a, "app")); self.assertIsNone(m.from_session(a, "web")); self.assertEqual((await self.app("start", m.session("G4AAA", "web")))[0], 401)
        with unittest.mock.patch("club.members.time.time", lambda: until + 1): self.assertIsNone(m.from_session(a, "app"))
        d = await self.do(op="password", old="G4AAA"); self.assertEqual((await self.app("start", a))[0], 401); self.assertEqual((await self.app("login", call="G4AAA", password=PW))[0], 403)
        m.people["G4AAA"]["expires"] -= 8 * 86400; st, t = await self.app("login", call="G4AAA", password=d["password"]); self.assertEqual(st, 403); self.assertIn("expired", t)
        d = await self.do(op="password", old="G4AAA"); self.assertEqual((await self.app("login", call="G4AAA", password=d["password"]))[0], 200)

    async def test_guessing(self):
        await self.member("G4AAA")
        r = await asyncio.gather(*(self.app("login", call="G4AAA", password=f"guess {i}") for i in range(12))); self.assertEqual(sum("too many" in t for _, t in r), 6); self.assertEqual((await self.app("login", call="G4AAA", password=PW))[0], 403)
        self.site.wrong = {k: (9, v[1] - 301) for k, v in self.site.wrong.items()}; self.assertEqual((await self.app("login", call="G4AAA", password=PW))[0], 200)

    async def test_listen_anywhere(self):
        a = await self.member("M7AAA", "Foundation"); await self.do(op="rule", rule="own"); x = (await self.app("start", a))[1]; self.assertEqual(len(x["ranges"]), 3); tx = x["tx"]
        d = await self.do(op="radio", radio={**RADIO, "anywhere": True}); self.assertTrue(d["radio"]["anywhere"]); y = (await self.app("beat", a, lease=x["lease"]))[1]      # at once, without ending the turn
        self.assertEqual((y["ranges"], y["tx"]), ([[30_000, 60_000_000]], tx)); del self.site.radio["anywhere"]; self.assertEqual(len((await self.app("beat", a, lease=x["lease"]))[1]["ranges"]), 3)

    async def test_radio_settings(self):
        for bad in ({"host": ""}, {"host": "a b"}, {"bands": []}, {"model": "X"}, {"user": ""}, {"port": "x"}, {"idle": 9999}): self.assertIn("error", await self.do(op="radio", radio={**RADIO, **bad}), bad)
        await self.do(op="radio", radio={**RADIO, "password": "", "bands": ["14"]}); self.assertEqual((self.site.radio["password"], self.site.radio["bands"]), ("secret", ["14"]))


class App(unittest.IsolatedAsyncioTestCase):
    """The whole chain: panel, app, website and pretend network radio."""
    async def asyncSetUp(self):
        self.fake = FakeLan(); self.fake.start(); self.addCleanup(self.fake.close); self.dir = pathlib.Path(tempfile.mkdtemp()); self.site = Site(BOSS)
        self.site.radio = {**RADIO, "port": self.fake.base}; self.pw = {c: self.site.members.save(None, dict(call=c, licence="Full", role="member", bands=None))[1] for c in ("G4AAA", "G4BBB")}
        self.s = TestServer(self.site.app()); await self.s.start_server(); self.addAsyncCleanup(self.s.close); self.url = f"http://127.0.0.1:{self.s.port}"

    async def panel(self, n):
        d = self.dir / n; d.mkdir(); (d / "config.json").write_text('{"radios": []}'); hub = Hub({**DEFAULTS, "radios": []}, audio=False, path=d / "config.json"); c = TestClient(TestServer(hub.app())); await c.start_server(); self.addAsyncCleanup(c.close); o = f"http://{c.server.host}:{c.server.port}"
        r = await (await c.post("/api/radios", json=dict(op="save", old=None, radio=dict(name="", club=self.url)), headers={"Origin": o})).json(); self.assertEqual([x["name"] for x in r["radios"]], ["Club"], r)
        ws = await c.ws_connect("/ws", headers={"Origin": o}); ws.hub, ws.dir = hub, d; return ws

    async def until(self, ws, test, t=20):
        async with asyncio.timeout(t):
            while True:
                m = await ws.receive(); self.assertFalse(m.type.name.startswith("CLOS")); self.assertNotIn("secret", str(m.data))
                if isinstance(m.data, str) and test(d := json.loads(m.data)): return d

    async def login(self, ws, call):
        stage = lambda s: lambda d: d.get("club", {}).get("stage") == s
        await self.until(ws, stage("login")); await ws.send_json({"c": "club", "v": {"op": "login", "call": call, "password": "wrong"}}); self.assertIn("not right", (await self.until(ws, lambda d: d["t"] == "refused"))["why"])
        await ws.send_json({"c": "club", "v": {"op": "login", "call": call, "password": self.pw[call]}}); await self.until(ws, stage("password")); await ws.send_json({"c": "club", "v": {"op": "password", "old": self.pw[call], "new": PW}}); await self.until(ws, stage("ready"))
    async def connect(self, ws): await ws.send_json({"c": "club", "v": {"op": "connect"}})

    async def test_everything(self):
        a, b = await self.panel("a"), await self.panel("b"); online = lambda d: d.get("online"); offline = lambda d: d.get("online") is False; note = lambda t: lambda d: t in d.get("club", {}).get("note", "")
        await self.login(a, "G4AAA"); await self.login(b, "G4BBB"); await asyncio.sleep(.5); self.assertFalse([x for x in self.fake.log if x[0] == "login"])      # nothing until CONNECT
        await self.connect(a); await self.until(a, online); await a.send_json({"c": "freq", "v": 7_074_000}); self.assertIn("that band", (await self.until(a, lambda d: d["t"] == "refused"))["why"])
        await a.send_json({"c": "freq", "v": 21_074_000}); await self.until(a, lambda d: d.get("freq") == 21_074_000)
        await self.connect(b); await self.until(b, note("in use by G4AAA")); n = len([x for x in self.fake.log if x[0] == "login"]); self.assertEqual(n, 1)
        for f in a.dir.rglob("*"): self.assertNotIn("secret", f.read_text()); self.assertNotIn(PW, f.read_text())
        self.site.members.note("", "x"); self.site.end("by an administrator"); link = next(iter(a.hub.rigs.values())).club; link.every = 1; await self.until(a, note("your turn")); self.assertTrue(await asyncio.to_thread(wait, lambda: ("bye", 0) in self.fake.log))
        await self.connect(b); await self.until(b, online); await b.send_json({"c": "club", "v": {"op": "disconnect"}}); await self.until(b, lambda d: d.get("club", {}).get("stage") == "ready"); self.assertIsNone(self.site.lent)
        with unittest.mock.patch("shackpanel.radio.LINGER", .3):                    # closing the panel gives the radio back
            await self.connect(a); await self.until(a, online); self.assertTrue(self.site.lent); await a.close(); self.assertTrue(await asyncio.to_thread(wait, lambda: self.site.lent is None, 8))

    async def test_booked(self):
        a = await self.panel("a"); await self.login(a, "G4AAA"); link = next(iter(a.hub.rigs.values())).club; cal = self.site.calendar; now = int(time.time())
        def put(start): cal.all = [dict(id="x", call="G4BBB", start=start, end=start + 1800, made=now)]
        put(now - 5); await self.connect(a); c = (await self.until(a, lambda d: "booked by G4BBB" in d.get("club", {}).get("note", "")))["club"]; self.assertEqual(c["stage"], "ready"); self.assertAlmostEqual(c["until"], now + 1795, delta=5)
        put(int(time.time()) + 6); await self.connect(a); c = (await self.until(a, lambda d: (d.get("club") or {}).get("next")))["club"]; self.assertEqual((c["next"]["call"], c["until"]), ("G4BBB", 0))
        c = (await self.until(a, lambda d: "G4BBB has booked" in d.get("club", {}).get("note", "")))["club"]; self.assertTrue(await asyncio.to_thread(wait, lambda: link.port is None and self.site.lent is None))

    async def test_website_goes_away_and_idle(self):
        a = await self.panel("a"); await self.login(a, "G4AAA"); link = next(iter(a.hub.rigs.values())).club; note = lambda t: lambda d: t in d.get("club", {}).get("note", "")
        await self.connect(a); await self.until(a, lambda d: d.get("online")); link.radio.used -= 3601; await self.until(a, note("nothing was touched")); self.assertTrue(await asyncio.to_thread(wait, lambda: self.site.lent is None))
        with unittest.mock.patch("shackpanel.club.SILENT", 3):
            await self.connect(a); await self.until(a, lambda d: d.get("online")); link.every = 1; await self.s.close(); await self.until(a, note("lost touch")); self.assertTrue(await asyncio.to_thread(wait, lambda: link.port is None))
        await self.connect(a); await self.until(a, note("cannot be reached"))


if __name__ == "__main__": unittest.main()
