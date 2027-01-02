"""Broadcast stations listed as on the air now, from the EiBi schedules by Eike Bierwirth, http://www.eibispace.de.
His conditions: free of cost, and anyone may use, copy and distribute the lists, also within other software.
The list is fetched from his website when somebody first looks at it, then at most once a day, and kept on this computer.
"""
import datetime as dt
import json
import logging
import os
import re
import threading
import time
import urllib.error
import urllib.request

from .eibi_codes import AREAS, COUNTRIES, LANGUAGES, PARTS

URL = "http://www.eibispace.de/dx/sked-%s.csv"
FRESH, RETRY, BIGGEST = 86400, 600, 5_000_000
DAYS = ["Mo", "Tu", "We", "Th", "Fr", "Sa", "Su"]
# Broadcasters and time signals are for anyone. The list also has ships, aircraft, coastguards and the military, which in the UK and
# elsewhere are not for the public to listen to: those are marked "other", and the panel shows them only when asked, with a notice.
USELESS = re.compile(r"digital|jammer|rfid", re.I)      # DRM, which the radio cannot decode, and noise
NOT_SPEECH = {"-CW": "Morse", "-TY": "Teletype or data", "-HF": "Aircraft data", "-TS": "Time signal"}
STRAYS = re.compile(r"pirate|^wbcq|sedaye|sound of hope|arirang|star-star|voice of korea|xinjiang|rádio casa|birinchi|ballsmacker|indy radio", re.I)   # broadcasters outside the usual bands
BANDS = [(148_500, 283_500), (526_500, 1_705_500), (2_300_000, 2_500_000), (3_200_000, 3_400_000), (3_900_000, 4_000_000), (4_740_000, 5_100_000),
         (5_730_000, 6_400_000), (7_100_000, 7_900_000), (9_200_000, 9_995_000), (11_500_000, 12_200_000), (13_500_000, 13_900_000),
         (15_030_000, 15_900_000), (17_450_000, 18_000_000), (18_900_000, 19_100_000), (21_450_000, 21_900_000), (25_600_000, 26_100_000)]
OTHERS = re.compile(r"volmet|meteo|coastg|uscg| wx\b|^cross |aeradio|spy num|squeaky|\bfax\b|rtty|fsk|ejercito|navy|maritime|kystradio|^dwd |^V[A-Z]{2} "
                    r"|^(auckland|brisbane|nadi|new york|piarco|san francisco|santa maria|tahiti|las palmas|arrecife|coruña|cabo |valencia|reykjavik|iceland|gander|tokyo)\b.*", re.I)
# who a transmission is for, so the panel can leave out what is beamed to the other side of the world
EUROPE = set("ALB AND AUT AZR BEL BIH BLR BUL CVA CYP CZE D DNK E EST F FIN FRO G GIB GRC HNG HOL HRV I IRL ISL LIE LTU LUX LVA MCO MDA "
             "MDR MKD MLT MNE NOR POL POR ROU S SMR SRB SUI SVK SVN TUR UKR".split())
REGIONS = [("Europe", lambda c: c.endswith("Eu") or c in ("SEE", "NAO") or c in EUROPE), ("Africa", lambda c: c.endswith("Af")),
           ("Americas", lambda c: c.endswith("Am") or c in ("Car", "CNA", "ENA", "WNA", "NAO", "USA", "CAN", "MEX", "B", "ARG")),
           ("Middle East", lambda c: c == "ME"), ("Asia", lambda c: c.endswith("As") or c.endswith("In") or c in ("FE", "SEA", "Tib", "Sib", "CHN", "J", "IND", "KRE", "KOR", "TWN", "INS", "NPL", "AFG")),
           ("Oceania", lambda c: c.endswith("Oc") or c in ("Tas", "AUS", "NZL"))]
log = logging.getLogger("stations")


def last_sunday(year, month):
    d = dt.date(year, month, 31)
    return d - dt.timedelta((d.weekday() + 1) % 7)


def season(day):
    """(code, first day, last day): a26 is the summer of 2026, b26 the winter that follows it."""
    for year in (day.year - 1, day.year):
        spring, autumn, after = last_sunday(year, 3), last_sunday(year, 10), last_sunday(year + 1, 3)
        if spring <= day < autumn:
            return f"a{year % 100:02}", spring, autumn - dt.timedelta(1)
        if autumn <= day < after:
            return f"b{year % 100:02}", autumn, after - dt.timedelta(1)


def on_day(text, day):
    """Whether a broadcast starts on this day. None: the list does not say for certain."""
    if not text or text in ("LSB", "USB"):
        return True
    if re.fullmatch("[1-7]+", text):
        return str(day.isoweekday()) in text
    if m := re.fullmatch(r"(\d{1,2})([A-Z][a-z]{2})", text):
        if m[2] in ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"):
            return (day.day, day.strftime("%b")) == (int(m[1]), m[2])
    if m := re.fullmatch(r"([1-5])\.?(Mo|Tu|We|Th|Fr|Sa|Su)", text):
        return day.weekday() == DAYS.index(m[2]) and (day.day - 1) // 7 == int(m[1]) - 1
    if m := re.fullmatch(r"Last([1-7])", text):
        return day.isoweekday() == int(m[1]) and (day + dt.timedelta(7)).month != day.month
    if text == "MF-15":
        return day.weekday() < 5 and day.day <= 15
    if re.fullmatch(r"((Mo|Tu|We|Th|Fr|Sa|Su)[-,]?)+", text):
        for a, b in re.findall(r"(\w\w)(?:-(\w\w))?", text):
            i, j = DAYS.index(a), DAYS.index(b or a)
            if (day.weekday() - i) % 7 <= (j - i) % 7:
                return True
        return False
    return None


def area(code):
    if code in AREAS or code in COUNTRIES:
        return AREAS.get(code) or COUNTRIES[code]
    if len(code) > 2 and code[0] in PARTS and code[1:] in AREAS:
        return {"Am": "{} America", "In": "{} India"}.get(code[1:], "{} " + AREAS[code[1:]]).format(PARTS[code[0]])
    return code


class Row:
    __slots__ = ("hz", "start", "end", "days", "home", "name", "langs", "target", "kind", "first", "last", "listed", "other")

    def __init__(self, line, summer, begins):
        f = line.split(";")
        khz, times, self.days, self.home, self.name, langs, self.target, _, kind, first, last = [x.strip() for x in f]
        self.hz, self.kind, self.langs = round(float(khz) * 1000), int(kind or 0) % 10, langs.split(",") if langs else []
        a, b = times.split("-")
        self.other = not self.broadcast()
        self.start, self.end = (int(x[:2]) * 60 + int(x[2:]) for x in (a, b))
        if not 0 < self.hz < 1e9 or not 0 <= self.start <= 1440 or not 0 <= self.end <= 1440:
            raise ValueError(line)
        self.first, self.last = self._date(first, begins.year, summer, True), self._date(last, begins.year, summer, False)
        if self.first and self.last and self.last < self.first:
            self.last += dt.timedelta(365)
        self.listed = self.kind != 8 and self.kind != (4 if summer else 5)     # inactive, or only in the other half of the year

    @staticmethod
    def _date(text, year, summer, first):
        m = re.fullmatch(r"(\d\d)(\d\d)", text)         # one in [brackets] is when it was last heard
        if not m:
            return None
        month = int(m[2])
        late = month <= 3 if not summer or not first else False     # after the new year
        try:
            return dt.date(year + (late and not (summer and month == 3)), month, int(m[1]))
        except ValueError:
            return None

    def valid(self, day):
        return self.listed and not (self.first and day < self.first) and not (self.last and day > self.last)

    def on_air(self, now):
        """True, False, or None for perhaps."""
        m, day = now.hour * 60 + now.minute, now.date()
        if self.start < self.end:
            if not self.start <= m < self.end:
                return False
        elif m < self.end:                  # it began yesterday
            day -= dt.timedelta(1)
        elif m < self.start:
            return False
        return self.valid(day) and on_day(self.days, day)

    def mode(self):
        if self.days in ("LSB", "USB"):
            return self.days
        if "-TS" in self.langs and (self.hz < 100_000 or "RWM" in self.name):
            return "CW"
        if "-CW" in self.langs:
            return "CW"
        return "USB" if self.other or "USB" in self.name else "AM"

    def broadcast(self):
        if "-TS" in self.langs or STRAYS.search(self.name):
            return True
        return not set(self.langs) & set(NOT_SPEECH) and not OTHERS.search(self.name) and any(a <= self.hz <= b for a, b in BANDS)


def read(text, code, begins):
    rows, bad = [], 0
    for line in text.splitlines()[1:]:
        try:
            r = Row(line, code[0] == "a", begins)
            if "-EC" not in r.langs and not USELESS.search(r.name):
                rows.append(r)
        except (ValueError, IndexError):
            bad += bool(line.strip())
    if bad:
        log.warning("%d lines of the station list were not understood", bad)
    return rows


def on_air(rows, now):
    """What the panel shows: one entry for each broadcast, however many transmitters carry it."""
    out = {}
    for r in rows:
        if (sure := r.on_air(now)) is False:
            continue
        e = out.setdefault((r.hz, r.name, tuple(r.langs), r.start, r.end), {
            "hz": r.hz, "name": r.name, "lang": ", ".join(LANGUAGES.get(x, x) for x in r.langs if not x.startswith("-") or x == "-MX") or next((NOT_SPEECH[x] for x in r.langs if x in NOT_SPEECH), ""),
            "home": COUNTRIES.get(r.home, r.home), "to": [], "regions": [], "from": f"{r.start // 60 % 24:02}:{r.start % 60:02}", "until": f"{r.end // 60 % 24:02}:{r.end % 60:02}",
            "always": r.end - r.start == 1440, "mode": r.mode(), "other": r.other, "maybe": True})
        e["maybe"] = e["maybe"] and sure is None
        if r.target and area(r.target) not in e["to"]:
            e["to"].append(area(r.target))
        for name, test in REGIONS:
            if (r.target in ("", "Glo") or test(r.target)) and name not in e["regions"]:
                e["regions"].append(name)
    return sorted(out.values(), key=lambda e: (e["hz"], e["name"]))


def fetch(code, modified=""):
    """(text, when it changed), or None if it has not changed since."""
    req = urllib.request.Request(URL % code, headers={"User-Agent": "ShackPanel", **({"If-Modified-Since": modified} if modified else {})})
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            text = r.read(BIGGEST).decode("cp1252", "replace")
            if not text.startswith("kHz"):
                raise OSError("that was not the list")
            return text, r.headers.get("Last-Modified", "")
    except urllib.error.HTTPError as e:
        if e.code == 304:
            return None
        raise


class Stations:
    def __init__(self, path=None):
        self.path, self.lock, self.rows, self.tried = path, threading.Lock(), None, 0
        self.kept = {"season": "", "checked": 0, "modified": "", "text": ""}
        if path and path.exists():
            try:
                self.kept = {**self.kept, **json.loads(path.read_text(encoding="utf-8"))}
            except (ValueError, OSError):
                log.warning("the kept station list could not be read: fetching it again")

    def _update(self, code):
        k, now = self.kept, time.time()
        if k["season"] == code and 0 <= now - k["checked"] < FRESH or 0 <= now - self.tried < RETRY:
            return
        self.tried = now
        try:
            got = fetch(code, k["modified"] if k["season"] == code else "")
        except OSError as e:                # no internet, or the new season's list is not out yet: carry on with the old one
            log.info("station list not fetched: %s", e)
            return
        text, modified = got or (k["text"], k["modified"])
        self.kept, self.rows, self.tried = {"season": code, "checked": now, "modified": modified, "text": text}, None if got else self.rows, 0
        if self.path:
            part = self.path.with_suffix(".part")
            part.write_text(json.dumps(self.kept), encoding="utf-8")
            os.replace(part, self.path)

    def now(self, when=None):
        """Runs in a thread, as the website may be slow."""
        when = when or dt.datetime.now(dt.timezone.utc)
        with self.lock:
            code, begins, _ = season(when.date())
            self._update(code)
            if not self.kept["text"]:
                return {"problem": "The station list could not be fetched. It needs the internet the first time"}
            if self.rows is None:
                mine = self.kept["season"]
                begins = begins if mine == code else last_sunday(2000 + int(mine[1:]), 3 if mine[0] == "a" else 10)
                self.rows = read(self.kept["text"], mine, begins)
            return {"time": when.strftime("%H:%M"), "changed": " ".join(self.kept["modified"].split()[1:4]), "old": self.kept["season"] != code, "stations": on_air(self.rows, when)}
