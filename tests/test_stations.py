"""The broadcast station list: made-up lines, no internet."""
import datetime as dt, io, pathlib, tempfile, unittest, unittest.mock, urllib.error
from aiohttp.test_utils import TestClient, TestServer
from shackpanel import stations as s
from shackpanel.demo import FakePort
from shackpanel.server import DEFAULTS, Hub

HEAD = "kHz:75;Time(UTC):93;Days:59;ITU:49;Station:201;Lng:49;Target:62;Remarks:135;P:35;Start:60;Stop:60;\n"
AT = lambda *a: dt.datetime(*a, tzinfo=dt.timezone.utc)
def rows(*lines, code="b26", begins=dt.date(2026, 10, 25)): return s.read(HEAD + "\n".join(lines), code, begins)
def names(now, *lines, **k): return [e["name"] for e in s.on_air(rows(*lines, **k), now)]


class Rules(unittest.TestCase):
    def test_seasons(self):
        for d, want in {(2026, 10, 24): "a26", (2026, 10, 25): "b26", (2027, 1, 2): "b26", (2027, 3, 27): "b26", (2027, 3, 28): "a27", (2027, 10, 31): "b27"}.items(): self.assertEqual(s.season(dt.date(*d))[0], want, d)

    def test_days(self):
        sat, mon = dt.date(2027, 1, 2), dt.date(2027, 1, 4)
        for t, a, b in (("", 1, 1), ("Mo-Fr", 0, 1), ("SaSu", 1, 0), ("Fr-Mo", 1, 1), ("Su-Th", 0, 1), ("Tu,Sa", 1, 0), ("156", 1, 1), ("145", 0, 1), ("67", 1, 0), ("1.Sa", 1, 0), ("2.Sa", 0, 0), ("1Mo", 0, 1), ("2Jan", 1, 0), ("USB", 1, 1), ("MF-15", 0, 1), ("Mo-Sa", 1, 1)):
            self.assertEqual((s.on_day(t, sat), s.on_day(t, mon)), (bool(a), bool(b)), t)
        self.assertEqual([s.on_day("Last7", dt.date(2027, 1, d)) for d in (24, 31)], [False, True]); self.assertIsNone(s.on_day("irr", sat)); self.assertIsNone(s.on_day("altFr", sat))

    def test_on_air(self):
        L = ["9400;0900-1000;;G;Day;E;Eu;;1;;", "9410;2300-0100;Fr;G;Night;E;Eu;;1;;", "9420;0000-2400;;G;Always;E;Eu;;1;;", "9430;0000-2400;;G;Summer;E;Eu;;5;;", "9440;0000-2400;;G;Winter;E;Eu;;4;;", "9450;0000-2400;;G;Gone;E;Eu;;8;;", "9460;0000-2400;;G;Until;E;Eu;;6;2510;0101", "9470;0000-2400;;G;Later;E;Eu;;6;0301;", "9480;0000-2400;irr;G;Maybe;E;Eu;;1;;[0126]"]
        self.assertEqual(names(AT(2027, 1, 2, 9, 0), *L), ["Day", "Always", "Winter", "Maybe"]); self.assertEqual(names(AT(2027, 1, 2, 10, 0), *L), ["Always", "Winter", "Maybe"])
        self.assertIn("Night", names(AT(2027, 1, 2, 0, 59), *L)); self.assertIn("Night", names(AT(2027, 1, 1, 23, 0), *L)); self.assertNotIn("Night", names(AT(2027, 1, 2, 23, 30), *L)); self.assertNotIn("Night", names(AT(2027, 1, 1, 0, 30), *L))
        self.assertIn("Until", names(AT(2027, 1, 1, 5, 0), *L)); self.assertIn("Later", names(AT(2027, 1, 3, 5, 0), *L)); self.assertEqual(names(AT(2027, 7, 1, 12, 0), *L[3:5], code="a27", begins=dt.date(2027, 3, 28)), ["Summer"])

    def test_only_broadcasts(self):
        L = [f"{k};0000-2400;;G;{n};{l};Eu;;1;;" for k, n, l in (("9400", "Radio One", "E"), ("5505", "Shannon Volmet", "E"), ("5598", "Shannon Aeradio A", "E"), ("6210", "Humber Coastguard Wx", "E"), ("6000", "Some Fax", ""), ("4583", "DWD RTTY", "E"), ("9500", "BBC DIGITAL", "E"), ("9510", "A Jammer", "-MX"), ("9520", "X", "-CW"),
                                                        ("8992", "US Air Force Messages", "E"), ("5000", "WWV", "-TS"), ("60", "MSF", "-TS"), ("198", "BBC Radio 4", "E"), ("7490", "WJHR (USB)", "E"))]
        L += ["6876;0000-2400;;USA;Various pirates;E;NAm;;1;;", "8825;0000-2400;;IRL;Shannon HFDL;-HF;NAO;;1;;"]; got = s.on_air(rows(*L), AT(2027, 1, 2, 9, 0)); pick = lambda o: {e["name"]: e["mode"] for e in got if e["other"] is o}
        self.assertEqual(pick(False), {"MSF": "CW", "BBC Radio 4": "AM", "WWV": "AM", "WJHR (USB)": "USB", "Radio One": "AM", "Various pirates": "AM"})
        self.assertEqual(pick(True), {**{n: "USB" for n in ("Shannon Volmet", "Shannon Aeradio A", "Humber Coastguard Wx", "Some Fax", "DWD RTTY", "US Air Force Messages", "Shannon HFDL")}, "X": "CW"}); self.assertEqual([(e["lang"], e["regions"]) for e in got if "HFDL" in e["name"]], [("Aircraft data", ["Europe", "Americas"])])

    def test_what_is_shown(self):
        L = ["6070;0700-2000;;D;Channel 292;D,E;WEu;;1;;", "6070;0700-2000;;D;Channel 292;D,E;ENA;;1;;", "bad line", "x;0700-2000;;D;No;E;Eu;;1;;", "6080;0700-2590;;D;No;E;Eu;;1;;", "6090;0700-2000;;CHN;Far;M;CHN;;1;;"]
        with self.assertLogs("stations", "WARNING"): e = s.on_air(rows(*L), AT(2027, 1, 2, 9, 0))
        self.assertEqual(len(e), 2); self.assertEqual({k: e[0][k] for k in ("hz", "lang", "home", "to", "regions", "until", "maybe")}, {"hz": 6_070_000, "lang": "German, English", "home": "Germany", "to": ["West Europe", "Eastern North America"], "regions": ["Europe", "Americas"], "until": "20:00", "maybe": False}); self.assertEqual(e[1]["regions"], ["Asia"])


class Fetching(unittest.TestCase):
    def test_kept_and_refreshed(self):
        f = pathlib.Path(tempfile.mkdtemp()) / "stations.json"; asked, clock, what = [], [1e9], [None]; now = AT(2027, 1, 2, 9, 0)
        def fetch(code, modified=""):
            asked.append((code, modified))
            if isinstance(what[0], Exception): raise what[0]
            return what[0]
        for t, r in (("shackpanel.stations.fetch", fetch), ("shackpanel.stations.time.time", lambda: clock[0])): p = unittest.mock.patch(t, r); p.start(); self.addCleanup(p.stop)
        what[0] = OSError("no internet"); st = s.Stations(f); self.assertIn("could not", st.now(now)["problem"]); st.now(now); self.assertEqual(len(asked), 1); clock[0] += 601           # does not pester the website
        what[0] = (HEAD + "9400;0900-1000;;G;One;E;Eu;;1;;", "Sun, 20 Dec 2026 13:21:14 GMT"); d = st.now(now); self.assertEqual((d["stations"][0]["name"], d["changed"], d["old"]), ("One", "20 Dec 2026", False)); st.now(now); self.assertEqual(len(asked), 2)
        st = s.Stations(f); self.assertEqual(st.now(now)["stations"][0]["name"], "One"); self.assertEqual(len(asked), 2); clock[0] += 86401; what[0] = None; self.assertTrue(st.now(now)["stations"]); self.assertEqual(asked[-1], ("b26", "Sun, 20 Dec 2026 13:21:14 GMT"))
        clock[0] += 86401; what[0] = urllib.error.HTTPError("", 404, "", {}, io.BytesIO()); d = st.now(AT(2027, 3, 28, 9, 30)); self.assertEqual((asked[-1], d["old"], len(d["stations"])), (("a27", ""), True, 1))      # the new list is late: the old one still serves
        f.write_text("broken"); self.assertIn("problem", s.Stations(f).now(now))


class Web(unittest.IsolatedAsyncioTestCase):
    async def test_page(self):
        hub = Hub(dict(DEFAULTS), FakePort, audio=False); c = TestClient(TestServer(hub.app())); await c.start_server(); self.addAsyncCleanup(c.close)
        with unittest.mock.patch("shackpanel.stations.fetch", lambda *a: (HEAD + "9400;0000-2400;;G;One;E;Eu;;1;;", "")): self.assertEqual((await (await c.get("/api/stations")).json())["stations"][0]["hz"], 9_400_000)


if __name__ == "__main__": unittest.main()
