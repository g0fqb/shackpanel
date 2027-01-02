"""A club radio, used through the club's website. The website says whether this member may use it now and on which bands,
and lends the radio's own login. That is held in memory only while connected: never saved, logged or shown.
"""
import json
import logging
import os
import re
import threading
import time
import urllib.error
import urllib.request

from .lan import LanPort
from .models import MODELS
from .radio import Lost, Refused

log = logging.getLogger("club")
SILENT = 85             # seconds without word from the website before letting go, sooner than it gives up on us (120)
HOPELESS = 90           # seconds of failing to reach the radio before giving up the turn


class Problem(Exception):
    def __init__(self, text, status=0, data=None):
        super().__init__(text)
        self.status, self.data = status, data or {}


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a):
        return None


def ask(site, path, body=None, session="", timeout=10):
    """One question to the website. Anything but a proper answer is a Problem with a message fit to show."""
    req = urllib.request.Request(site + path, None if body is None else json.dumps(body).encode(),
                                 {"Content-Type": "application/json", "User-Agent": "ShackPanel", "Authorization": "Bearer " + session})
    try:
        with urllib.request.build_opener(NoRedirect).open(req, timeout=timeout) as r:
            return json.loads(r.read(65536))
    except urllib.error.HTTPError as e:
        text = e.read(2000).decode("utf-8", "replace")
        try:
            data = json.loads(text)
            text = data["error"]
        except (ValueError, KeyError, TypeError):
            data = {}
        if e.code not in (401, 403, 409, 410) or "<" in text:
            text = f"the club website had a problem ({e.code})"
        raise Problem(text[:200], e.code, data) from None
    except (OSError, ValueError):
        raise Problem("the club website cannot be reached") from None


def site_address(text):
    text = str(text or "").strip().rstrip("/")
    if "://" not in text:
        text = "https://" + text
    if not re.fullmatch(r"https://[A-Za-z0-9.-]+(:\d+)?|http://(localhost|127\.0\.0\.1)(:\d+)?", text):
        raise ValueError("the website address should look like radio.example.org")
    return text


class Sessions:
    """Which member is logged in to which website. Holds no passwords."""

    def __init__(self, path=None):
        self.path, self.lock, self.all = path, threading.Lock(), {}
        if path and path.exists():
            try:
                self.all = json.loads(path.read_text(encoding="utf-8"))
            except (ValueError, OSError):
                log.warning("club login could not be read: log in again")

    def put(self, site, value):
        with self.lock:
            self.all.pop(site, None)
            if value:
                self.all[site] = value
            if self.path:
                part = self.path.with_suffix(".part")
                part.touch(0o600)
                part.write_text(json.dumps(self.all), encoding="utf-8")
                os.replace(part, self.path)


class ClubPort(LanPort):
    link = None

    def close(self):
        super().close()
        self.link.closed()


class ClubLink:
    """One turn on the radio at a time: connect(), then the radio thread calls open(), then a thread here keeps the turn."""

    def __init__(self, site, sessions, on_audio, on_audio_status, on_change):
        self.site, self.sessions = site, sessions
        self.on_audio, self.on_audio_status, self.on_change = on_audio, on_audio_status, on_change
        self.radio = self.port = None       # radio is set by Rig
        self.lease, self.tx, self.txwhy, self.note, self.since = "", [], "", "", 0
        self.due = None                     # the same booking, by the steady clock
        self.until, self.next = 0, None     # when a booking that kept us out ends; the next booking by somebody else
        self.wants, self.lock = False, threading.RLock()

    # ---- for the panel
    def state(self):
        me = self.sessions.all.get(self.site) or {}
        stage = "login" if not me else "password" if me.get("must_change") else "on" if self.wants else "ready"
        return {"club": {"stage": stage, "call": me.get("call", ""), "licence": me.get("licence", ""), "site": self.site.split("://")[1],
                         "note": self.note, "since": self.since, "until": self.until, "next": self.next, "url": self.site, "tx": self.tx, "txwhy": self.txwhy}}

    def say(self, note="", since=0, until=0):
        self.note, self.since, self.until = note, since, until
        self.on_change(self.state())

    def _ask(self, path, body, **k):
        try:
            return ask(self.site, path, body, (self.sessions.all.get(self.site) or {}).get("session", ""), **k)
        except Problem as e:
            if e.status == 401:
                self.sessions.put(self.site, None)
            raise

    def do(self, d):
        """What the panel's buttons ask for. Runs in a thread, as the website may be slow."""
        op = d["op"]
        try:
            if op == "login":
                self.sessions.put(self.site, self._ask("/api/login", {"call": str(d["call"])[:20], "password": str(d["password"])[:200]}))
            elif op == "password":
                me = self.sessions.all[self.site]
                r = self._ask("/api/password", {"old": str(d["old"])[:200], "new": str(d["new"])[:300]})
                self.sessions.put(self.site, {**me, **r, "must_change": False})
            elif op == "logout":
                self.leave()
                self.sessions.put(self.site, None)
            elif op == "connect":
                self.connect()
            elif op == "disconnect":
                self.leave()
            else:
                raise ValueError("unknown request")
        except Problem as e:
            self.say()
            raise ValueError(str(e)) from None
        self.say()

    # ---- a turn on the radio
    def connect(self):
        with self.lock:
            if not self.wants:
                self.wants, self.lease = True, ""
                self.radio.hold = False
                self.radio.used = time.monotonic()
        self.radio.wake.set()

    def leave(self, note="", since=0, tell=""):
        """Give up the turn: the radio thread closes the port, and the website is told."""
        with self.lock:
            had, self.lease, self.wants, self.radio.hold = self.lease, "", False, True
            if self.port:
                self.port.error = self.port.error or note or "disconnected"
        self.radio.wake.set()
        if had:
            for _ in range(30):             # the radio first, so it is free when the website says so
                if not self.port:
                    break
                time.sleep(0.1)
            try:
                self._ask("/api/beat", {"lease": had, "done": True, "why": tell}, timeout=4)
            except Problem as e:
                log.info("could not tell the website we have finished: %s", e)
        self.say(note, since)

    def open(self):
        """Called by the radio thread each time it needs a connection."""
        try:
            d = self._ask("/api/start", {"lease": self.lease})
        except Problem as e:
            if e.status:
                self._stop_trying(str(e), e.data.get("since", 0), e.data.get("left") and time.time() + e.data["left"])
            elif not self.lease:
                self._stop_trying(str(e))
            raise Refused(str(e)) from None
        with self.lock:
            if not self.wants:              # changed their mind meanwhile
                self.lease = d["lease"]
                threading.Thread(target=self.leave, daemon=True).start()
                raise Lost("disconnected")
            fresh, self.lease = self.lease != d["lease"], d["lease"]
        if d["model"] != self.radio.model:
            threading.Thread(target=self.leave, args=("the club has changed its radio. Remove this one on the Radios page and add it again",), daemon=True).start()
            raise Refused("the club has changed its radio")
        self._terms(d)
        if fresh:
            threading.Thread(target=self._keep, args=(d["lease"],), daemon=True, name="club").start()
        port = ClubPort(d["host"], d["port"], d["user"], d["password"], MODELS[d["model"]]["receivers"] == 2, self.on_audio, self.on_audio_status,
                        (self.sessions.all.get(self.site) or {}).get("call", ""))
        port.link = self
        try:
            port.open()
        except Lost as e:                   # its address is not for showing
            raise type(e)(str(e).replace(port.host, "the club radio").replace(d["host"], "the club radio")) from None
        self.port = port
        return port

    def closed(self):
        self.port = None
        if self.lease and not self.radio.wanted():      # the panel was closed
            threading.Thread(target=self.leave, daemon=True).start()

    def _stop_trying(self, note, since=0, until=0):
        with self.lock:
            self.lease, self.wants, self.radio.hold = "", False, True
        self.say(note, since, until or 0)

    def _terms(self, d):
        self.radio.limits, self.idle, self.every = [tuple(r) for r in d["ranges"]], d["idle"], d["every"]
        self.radio._update(limits=self.radio.limits)
        b = d.get("next")                   # older websites have no calendar
        self.due = b and time.monotonic() + b["in"]
        b = b and {"call": str(b["call"])[:16], "at": round((time.time() + b["in"]) / 60) * 60}
        if (d["tx"], d["txwhy"], b) != (self.tx, self.txwhy, self.next):
            self.tx, self.txwhy, self.next = d["tx"], d["txwhy"], b
            self.say(self.note, self.since)

    def _keep(self, lease):
        """Tells the website we are still here, and stops when it says so, cannot be reached, or nobody is using the radio."""
        heard = online = asked = time.monotonic()
        while self.lease == lease:
            time.sleep(0.5)
            now = time.monotonic()
            if self.radio.state["online"] or self.radio.state.get("asleep") or self.radio.state.get("waking"):
                online = now
            if self.idle and now - self.radio.used > self.idle * 60:
                return self.leave(f"disconnected, as nothing was touched for {self.idle} minutes", tell="idle")
            if self.due and now >= self.due:    # at once, so the radio is free when they press CONNECT
                return self.leave(f"your turn has ended, as {self.next['call']} has booked the radio now", tell=f"time for {self.next['call']}'s booking")
            if now - online > HOPELESS:
                return self.leave("the club radio could not be reached. Is it switched on?", tell="could not reach the radio")
            if now - heard > SILENT:
                return self.leave("lost touch with the club website")
            if now - asked >= self.every:
                asked = now
                try:
                    d = self._ask("/api/beat", {"lease": lease}, timeout=8)
                    heard = time.monotonic()
                    if self.lease == lease:
                        self._terms(d)
                except Problem as e:
                    if e.status in (401, 403, 410) and self.lease == lease:
                        self.lease = ""     # already over at the website
                        return self.leave(str(e))
