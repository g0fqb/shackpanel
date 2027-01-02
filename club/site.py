"""The club website. ShackPanel on a member's computer asks it for permission, then connects straight to the radio.

It holds the members, the radio's own login, the rules and the log, and lends the radio to one member at a time.
The radio's login goes only to a logged in member's app, for as long as they have the radio, and is never shown.

Settings come from the environment: ADMIN_PASSWORD (needed), DATA_DIR, PORT, and BEHIND_PROXY=1 on Railway.
"""
import asyncio
import hmac
import html
import json
import logging
import os
import re
import secrets
import time
from pathlib import Path

from aiohttp import web

from shackpanel import __version__
from shackpanel.models import MODELS
from shackpanel.passwords import hash_password, password_ok

from .calendar import Calendar
from .members import BANDS, LICENCES, LISTEN, OWNER, Members, rights, tuning

WEB = Path(__file__).resolve().parent / "web"
BRAND = Path(__file__).resolve().parent / "brand"        # name.txt and logo.png: each club's own, not in the public code
BEAT, EXPIRE = 20, 120              # the app says it is still there this often; after this silence the radio is free
TRIES, BARRED = 6, 300              # wrong passwords from one address, and the wait after them
ADMIN = {"/api/admin"}
log = logging.getLogger("club")
HEAD = """<!doctype html><html lang=en><head><meta charset=utf-8><meta name=viewport content="width=device-width,initial-scale=1"><title>%(name)s</title>
<link rel=icon href="%(icon)s"><link rel=stylesheet href="site.css"></head><body><header class=top>%(logo)s<div>%(name)s<small>Shack radio</small></div>%(extra)s</header>"""
OUT = "<form method=post action=/logout><button>LOG OUT</button></form>"
PLACES = {"/": "Calendar", "/password": "Password", "/manage": "Manage"}
LOGIN = """<h2>Log in</h2>%s<label>Callsign or username<input name=call autocomplete=username autocapitalize=characters spellcheck=false autofocus></label>
<label>Password<input type=password name=password autocomplete=current-password></label><button class=on>LOG IN</button>"""
CHANGE = """<h2>%s</h2>%s<label>Present password<input type=password name=old autocomplete=current-password autofocus></label>
<label>New password, 10 or more characters<input type=password name=new autocomplete=new-password></label>
<label>New password again<input type=password name=again autocomplete=new-password></label><button class=on>SAVE</button>
<p>To use the radio, open ShackPanel on your computer and log in there.</p>"""


def clock(seconds):
    m = int(seconds // 60)
    return f"{m // 60} h {m % 60} min" if m >= 60 else f"{m} min" if m else "under a minute"


class Site:
    def __init__(self, admin_password, data=None, proxy=False):
        self.data, self.proxy = data, proxy
        if data:
            data.mkdir(parents=True, exist_ok=True)
        self.members = Members(data / "members.json" if data else None)
        self.admin_hash = hash_password(admin_password)
        # changing the admin password ends every session that used the old one
        self.admin_token = "admin." + hmac.new(self.members.key.encode(), admin_password.encode(), "sha256").hexdigest()
        self.radio, self.lent = None, None
        self.calendar = Calendar(data / "bookings.json" if data else None, self.members.note)
        saved = json.loads((data / "radio.json").read_text(encoding="utf-8")) if data and (data / "radio.json").exists() else {}
        self.radio, self.lent = saved.get("radio"), saved.get("lent")
        if self.lent:                       # we were restarted: give whoever had it time to say so
            self.lent["seen"] = time.time()
        self.wrong, self.login_lock = {}, asyncio.Lock()

    def save(self):
        if self.data:
            part = self.data / "radio-new.json"
            part.touch(0o600)               # it holds the radio's own password
            part.write_text(json.dumps({"radio": self.radio, "lent": self.lent}, indent=1), encoding="utf-8")
            os.replace(part, self.data / "radio.json")

    # ---- lending the radio
    def current(self):
        """Who has the radio now, after clearing away anyone whose app has gone quiet or whose time is up."""
        if self.lent:
            self.calendar.tidy(self.lent["call"], self.lent["seen"])
        if self.lent and time.time() - self.lent["seen"] > EXPIRE:
            self.end("lost touch", at=self.lent["seen"])
        self.calendar.tidy()
        booked = self.calendar.active()
        if self.lent and booked and booked["call"] != self.lent["call"]:
            self.end(f"time for {booked['call']}'s booking")
        return self.lent

    def end(self, why="", at=None):
        gone, self.lent = self.lent, None
        self.save()
        if gone:
            self.members.note(gone["call"], f"disconnected after {clock((at or time.time()) - gone['since'])}" + (f": {why}" if why else ""))

    def terms(self, user):
        bands = [b for b in self.radio["bands"] if user["bands"] is None or b in user["bands"]]
        tx, why = rights({**user, "bands": bands}, self.members.rule)
        b = self.calendar.next_other(user["call"])
        # in seconds from now, as the member's clock may be wrong
        return {"ranges": MODELS[self.radio["model"]]["ranges"] if self.radio.get("anywhere") else tuning(self.radio["bands"]), "tx": tx, "txwhy": why, "idle": self.radio["idle"], "every": BEAT,
                "next": b and {"call": b["call"], "in": round(b["start"] - time.time())}}

    async def start(self, req):
        user, d = self.bearer(req), await req.json()
        if not self.radio:
            raise web.HTTPConflict(text="the club radio has not been set up on the website yet")
        now, lent = self.current(), None
        booked = self.calendar.active()
        if booked and booked["call"] != user["call"]:
            self.members.note(user["call"], f"was refused: booked by {booked['call']}")
            return web.json_response({"error": f"booked by {booked['call']}", "left": round(booked["end"] - time.time())}, status=409)
        if now and now["call"] != user["call"]:
            self.members.note(user["call"], f"was refused: in use by {now['call']}")
            return web.json_response({"error": f"in use by {now['call']}", "since": now["since"]}, status=409)
        if now and hmac.compare_digest(str(d.get("lease", "")).encode(), now["lease"].encode()):
            lent = now                      # the same app, connecting again after a hiccup
            lent["seen"] = time.time()
        elif now:
            self.end("opened on another computer")
        if not lent:
            self.lent = lent = {"call": user["call"], "lease": secrets.token_urlsafe(24), "since": time.time(), "seen": time.time()}
            self.save()
            self.members.note(user["call"], "connected")
        r = self.radio
        return web.json_response({"lease": lent["lease"], "model": r["model"], "host": r["host"], "port": r["port"], "user": r["user"],
                                  "password": r["password"], **self.terms(user)}, headers={"Cache-Control": "no-store"})

    async def beat(self, req):
        user, d = self.bearer(req), await req.json()
        now = self.current()
        if not now or now["call"] != user["call"] or not hmac.compare_digest(str(d.get("lease", "")).encode(), now["lease"].encode()):
            booked = self.calendar.active()
            raise web.HTTPGone(text=f"your turn has ended, as {booked['call']} has booked the radio now" if booked and booked["call"] != user["call"]
                               else "your turn on the radio has ended")
        if d.get("done"):
            self.end(" ".join(str(d.get("why") or "").split())[:80])
            return web.json_response({})
        now["seen"] = time.time()
        return web.json_response(self.terms(user))

    async def about(self, _):
        r = self.radio
        if not r:
            raise web.HTTPConflict(text="the club radio has not been set up on the website yet")
        return web.json_response({"shackpanel": __version__, "name": r["name"], "model": r["model"]})

    # ---- logging in, from the app and from a browser
    def address(self, req):
        return (self.proxy and req.headers.get("X-Real-IP")) or req.remote

    async def check(self, req, call, password, kind):
        """A session for the right callsign and password. Raises ValueError otherwise."""
        now, who = time.monotonic(), self.address(req)
        self.wrong = {k: v for k, v in self.wrong.items() if now - v[1] < BARRED}
        if self.wrong.get(who, (0, 0))[0] >= TRIES:
            raise ValueError("too many wrong tries. Wait five minutes")
        call, password = str(call or "").strip()[:20], str(password or "")[:200]
        # counted first, so many guesses sent at once do not slip through together
        self.wrong[who] = (self.wrong.get(who, (0, 0))[0] + 1, now)
        async with self.login_lock:
            if call:
                good = await asyncio.to_thread(self.members.check, call, password)
                session = good and self.members.session(good, kind)
            else:
                good = ""
                session = await asyncio.to_thread(password_ok, password, self.admin_hash) and self.admin_token
        if not session:
            self.members.note(re.sub(r"[^A-Za-z0-9-]", "", call)[:16].upper() or "someone", f"failed to log in from {who}")
            await asyncio.sleep(1)
            raise ValueError("the callsign, username or password was not right")
        self.wrong.pop(who, None)
        self.members.note(good, "logged in")
        return session

    def who(self, session, kind):
        if not session.isascii():
            return None
        return OWNER if hmac.compare_digest(session, self.admin_token) else self.members.from_session(session, kind)

    def bearer(self, req):
        """The member whose app this is."""
        user = self.who(req.headers.get("Authorization", "").removeprefix("Bearer "), "app")
        if not user or not user["call"]:
            raise web.HTTPUnauthorized(text="please log in again")
        if user["must_change"]:
            raise web.HTTPForbidden(text="choose your own password first")
        return user

    async def app_login(self, req):
        d = await req.json()
        if not str(d.get("call") or "").strip():
            raise web.HTTPForbidden(text="your callsign or username is needed")
        try:
            session = await self.check(req, d["call"], d.get("password"), "app")
        except ValueError as e:
            raise web.HTTPForbidden(text=str(e)) from None
        return web.json_response({"session": session, **self.members.from_session(session, "app")})

    async def app_password(self, req):
        d = await req.json()
        user = self.who(req.headers.get("Authorization", "").removeprefix("Bearer "), "app")
        if not user or not user["call"]:
            raise web.HTTPUnauthorized(text="please log in again")
        try:
            return web.json_response({"session": await self.change(user["call"], d.get("old"), d.get("new"), "app")})
        except ValueError as e:
            raise web.HTTPForbidden(text=str(e)) from None

    async def change(self, call, old, new, kind):
        async with self.login_lock:
            await asyncio.to_thread(self.members.change_password, call, str(old or "")[:200], str(new or ""))
        self.members.note(call, "chose a new password")
        return self.members.session(call, kind)

    # ---- pages
    def cookie(self, session):
        r = web.HTTPFound("/")
        r.set_cookie("club", session, httponly=True, samesite="Strict", max_age=7 * 86400, secure=self.proxy)
        return r

    def head(self, extra=""):
        name = html.escape((BRAND / "name.txt").read_text(encoding="utf-8").strip()) if (BRAND / "name.txt").exists() else "Club radio"
        logo = (BRAND / "logo.png").exists()
        return HEAD % {"name": name, "logo": f'<img src="logo.png" alt="">' if logo else "", "icon": "logo.png" if logo else "data:,", "extra": extra}

    def menu(self, user, here):
        places = [p for p in PLACES if (user["role"] == "admin" or p != "/manage") and (user["call"] or p == "/manage")]
        return "<nav>" + "".join(f'<a href="{p}"{" class=here" if p == here else ""}>{PLACES[p]}</a>' for p in places if not user.get("must_change")) + OUT + "</nav>"

    def page(self, form, *parts, action="/login", user=None):
        return web.Response(text=self.head(self.menu(user, action) if user else "") + f"<form class=enter method=post action={action}>" + form % parts + "</form></body></html>",
                            content_type="text/html")

    async def index(self, req):
        user = req["user"]
        if not user:
            return self.page(LOGIN, "")
        if user.get("must_change"):
            return self.page(CHANGE, user["call"], "", action="/password", user=user)
        if not user["call"]:
            raise web.HTTPFound("/manage")      # the site password is nobody in particular, so it has no bookings
        return web.Response(text=self.head(self.menu(user, "/")) + (WEB / "calendar.html").read_text(encoding="utf-8"), content_type="text/html")

    async def manage(self, req):
        user = req["user"]
        if not user or user.get("must_change") or user["role"] != "admin":
            raise web.HTTPFound("/")
        return web.Response(text=self.head(self.menu(user, "/manage")) + (WEB / "admin.html").read_text(encoding="utf-8"), content_type="text/html")

    async def password_page(self, req):
        user = req["user"]
        if not user or not user["call"]:
            raise web.HTTPFound("/")
        return self.page(CHANGE, user["call"], "", action="/password", user=user)

    async def login(self, req):
        d = await req.post()
        try:
            session = await self.check(req, d.get("call"), d.get("password"), "web")
        except ValueError as e:
            return self.page(LOGIN, f"<p class=bad>{str(e).capitalize()}.</p>")
        raise self.cookie(session)

    async def password(self, req):
        d, user = await req.post(), req["user"]
        if not user or not user["call"]:
            raise web.HTTPFound("/")
        try:
            if d.get("new") != d.get("again"):
                raise ValueError("the two new passwords did not match")
            session = await self.change(user["call"], d.get("old"), d.get("new"), "web")
        except ValueError as e:
            return self.page(CHANGE, user["call"], f"<p class=bad>{str(e).capitalize()}.</p>", action="/password", user=user)
        raise self.cookie(session)

    async def logout(self, _):
        r = web.HTTPFound("/")
        r.del_cookie("club")
        raise r

    # ---- the calendar
    def diary(self, user):
        now = self.current()
        return web.json_response({"me": user["call"], "admin": user["role"] == "admin", "now": time.time(), "lent": now and now["call"],
                                  "bookings": [{k: b[k] for k in ("id", "call", "start", "end")} for b in self.calendar.all]}, headers={"Cache-Control": "no-store"})

    async def calendar_get(self, req):
        return self.diary(self.member(req))

    async def calendar_post(self, req):
        user = self.member(req)
        if req.content_type != "application/json":
            raise web.HTTPForbidden()
        d = await req.json()
        try:
            now = self.current()
            if d["op"] == "book" and user["call"]:
                self.calendar.book(user["call"], d["start"], d["length"], now["call"] if now else "")
            elif d["op"] == "cancel":
                self.calendar.cancel(user["call"], d["id"], user["role"] == "admin")
            else:
                raise ValueError("unknown request")
        except (ValueError, KeyError, TypeError) as e:
            return web.json_response({"error": str(e) if type(e) is ValueError else "that was not understood"})
        return self.diary(user)

    def member(self, req):
        user = req["user"]
        if not user or user.get("must_change"):
            raise web.HTTPUnauthorized()
        return user

    # ---- the admin page
    def everything(self, **more):
        m, r, now = self.members, self.radio, self.current()
        return web.json_response({
            "rule": m.rule, "bands": list(BANDS), "licences": [*LICENCES, LISTEN], "listen": LISTEN, "models": list(MODELS),
            "radio": r and {**{k: v for k, v in r.items() if k != "password"}, "has_password": bool(r["password"])},
            "lent": now and {"call": now["call"], "since": now["since"]},
            "members": [{"call": c, **{k: v for k, v in p.items() if k != "hash"}} for c, p in sorted(m.people.items())],
            "log": m.log[:-201:-1], **more}, headers={"Cache-Control": "no-store"})

    async def admin_get(self, _):
        return self.everything()

    async def admin_post(self, req):
        m, me = self.members, req["user"]["call"]
        if req.content_type != "application/json":
            raise web.HTTPForbidden()
        try:
            d = await req.json()
            op, call, more = d["op"], d.get("old"), {}
            if op in ("password", "remove") and call not in m.people:
                raise ValueError("that member is no longer in the list. Reload this page")
            if call and call == me and (op == "remove" or op == "save" and (d["member"].get("role") != "admin" or not d["member"].get("active", True))):
                raise ValueError("you cannot take away your own access. Ask another administrator")
            if op == "save":
                new, password = await asyncio.to_thread(m.save, call, d["member"])
                if call:
                    self.calendar.rename(call, new if m.people[new]["active"] else None)
                more, p = {"password": password, "for": new}, m.people[new]
                m.note(me, f"{'changed' if call else 'added'} {new}: {p['licence']}, {p['role']}, "
                           f"{'all bands' if p['bands'] is None else ' '.join(p['bands']) or 'no bands'}{'' if p['active'] else ', switched off'}")
                if self.lent and self.lent["call"] == call and (new != call or not p["active"]):
                    self.end("by an administrator")
            elif op == "password":
                more = {"password": await asyncio.to_thread(m.reset, call), "for": call}
                m.note(me, f"gave {call} a new temporary password")
            elif op == "remove":
                if self.lent and self.lent["call"] == call:
                    self.end("by an administrator")
                m.remove(call)
                self.calendar.rename(call)
                m.note(me, f"removed {call}")
            elif op == "rule":
                m.set_rule(d["rule"])
                m.note(me, "changed the transmit rule to " + {"club": "club callsign", "own": "members' own callsigns"}[m.rule])
            elif op == "end":
                if self.current():
                    m.note(me, f"ended {self.lent['call']}'s turn")
                    self.end("by an administrator")
            elif op == "radio":
                new = checked_radio(d["radio"], self.radio or {})
                was, self.radio = self.radio, new
                self.save()
                m.note(me, f"saved the radio settings: {new['model']}, bands {' '.join(new['bands'])}{', listening anywhere' if new['anywhere'] else ''}")
                if self.lent and was and any(was[k] != new[k] for k in ("host", "port", "user", "password", "model")):
                    self.end("the radio settings were changed")
            else:
                raise ValueError("unknown request")
        except (ValueError, KeyError, TypeError, AttributeError) as e:
            return web.json_response({"error": str(e) if type(e) is ValueError else "that was not understood"})
        return self.everything(**more)

    def app(self):
        @web.middleware
        async def guard(req, handler):
            origin = req.headers.get("Origin")
            if req.method == "POST" and origin and origin.split("://")[-1] != req.host:
                raise web.HTTPForbidden()   # another web site, using this browser's login
            user = req["user"] = self.who(req.cookies.get("club", ""), "web")
            if req.path in ADMIN and (not user or user["role"] != "admin" or user.get("must_change")):
                raise web.HTTPUnauthorized()
            try:
                r = await handler(req)
            except json.JSONDecodeError:
                raise web.HTTPBadRequest() from None
            r.headers.setdefault("Cache-Control", "no-cache")
            r.headers["X-Frame-Options"] = "DENY"
            return r

        app = web.Application(middlewares=[guard], client_max_size=65536)
        get, post = app.router.add_get, app.router.add_post
        get("/", self.index)
        get("/manage", self.manage)
        get("/password", self.password_page)
        get("/calendar.js", lambda _: file(WEB / "calendar.js"))
        get("/api/calendar", self.calendar_get)
        post("/api/calendar", self.calendar_post)
        post("/login", self.login)
        post("/password", self.password)
        post("/logout", self.logout)
        get("/admin.js", lambda _: file(WEB / "admin.js"))
        get("/site.css", lambda _: file(WEB / "site.css"))
        get("/logo.png", lambda _: file(BRAND / "logo.png"))
        get("/api/admin", self.admin_get)
        post("/api/admin", self.admin_post)
        get("/api/about", self.about)
        post("/api/login", self.app_login)
        post("/api/password", self.app_password)
        post("/api/start", self.start)
        post("/api/beat", self.beat)
        return app


async def file(path):
    if not path.exists():
        raise web.HTTPNotFound()
    return web.FileResponse(path)


def checked_radio(d, kept):
    text = lambda k, n: " ".join(str(d.get(k) or "").split())[:n]           # noqa: E731
    if d.get("model") not in MODELS:
        raise ValueError("choose which radio it is")
    host = text("host", 200)
    if not re.fullmatch(r"[A-Za-z0-9]([A-Za-z0-9.-]*[A-Za-z0-9])?", host):
        raise ValueError("the radio's address is needed, such as 192.0.2.10")
    port, idle = int(d.get("port") or 50001), int(d.get("idle") or 0)
    if not 0 < port < 65534 or not 0 <= idle <= 600:
        raise ValueError("the port or the idle time is out of range")
    user, password = text("user", 16), str(d.get("password") or "")[:16] or kept.get("password", "")
    if not user or not password or not (user + password).isascii():
        raise ValueError("the radio's own username and password are needed, in plain letters, numbers and symbols")
    bands = [b for b in BANDS if b in (d.get("bands") or [])]
    if not bands:
        raise ValueError("tick at least one band")
    return {"name": text("name", 24) or "Club radio", "model": d["model"], "host": host, "port": port, "user": user, "password": password,
            "bands": bands, "idle": idle, "anywhere": bool(d.get("anywhere"))}


def main():
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    password = os.environ.get("ADMIN_PASSWORD", "")
    if len(password) < 12:
        raise SystemExit("Set ADMIN_PASSWORD to a password of 12 or more characters")
    site = Site(password, Path(os.environ.get("DATA_DIR", "club-data")), os.environ.get("BEHIND_PROXY") == "1")
    web.run_app(site.app(), port=int(os.environ.get("PORT", 8620)), print=lambda t: log.info("club website running"), access_log=None)
