"""The web side: serves the panel and carries state, waterfall and audio to each browser."""
import argparse
import asyncio
import getpass
import hmac
import ipaddress
import json
import logging
import os
import re
import secrets
import signal
import struct
import sys
import threading
import time
import webbrowser
from logging.handlers import RotatingFileHandler
from pathlib import Path

from aiohttp import WSMsgType, web

from . import __version__
from .audio import RATE, Audio
from .cable import Cable, list_cables
from .lan import LanPort
from .members import BANDS, LICENCES, OWNER, Members, hash_password, password_ok, rights
from .memory import Memories
from .models import MODELS
from .ports import Share, pairs
from .radio import SPANS, Radio, find_usb, usb_port

ROOT = Path(__file__).resolve().parent.parent
WEB = Path(__file__).resolve().parent / "web"
LOCAL = {"localhost", "127.0.0.1"}
# a radio may also have "port" and "audio", for when they cannot be found automatically,
# "share" lists the virtual COM ports other programs use to reach it,
# or "host", "user" and "password" to use its network socket instead of USB, and a "name" for its button.
# With "host" it may have "cable", the virtual audio cable its sound is played into for other programs
DEFAULTS = dict(radios=[{"model": "IC-7610"}, {"model": "IC-9700"}], listen="127.0.0.1", web_port=8610, password_hash="")
STOP_KEY = ROOT / "logs" / "stop.key"
log = logging.getLogger("server")
ADMIN = {"/setup", "/members", "/mac", "/api/radios", "/api/cables", "/api/members"}
IDLE, AWAY = 15 * 60, 60            # seconds before someone else may take control: not touching it, or gone
TRIES, BARRED = 6, 300              # wrong passwords from one address, and the wait after them
FORM = """<!doctype html><html lang=en><meta charset=utf-8><meta name=viewport content="width=device-width"><title>ShackPanel</title><link rel=icon href="data:,">
<style>body{background:#111;color:#ddd;font:18px sans-serif;display:grid;place-content:center;min-height:90vh}form{width:min(320px,88vw)}
label{display:block;margin:0 0 14px}input,button{box-sizing:border-box;width:100%%;font:inherit;padding:10px;margin-top:4px}p{color:#ff8a80}</style>
<form method=post action=%s>%s</form></html>"""
PASSWORD = "<label>Password<input type=password name=password autocomplete=current-password %s></label><button>Open</button>"
CALL = "<label>Callsign<input name=call autocomplete=username autocapitalize=characters spellcheck=false autofocus></label>"
CHANGE = """<h2>Choose your own password</h2>%s<label>Present password<input type=password name=old autocomplete=current-password autofocus></label>
<label>New password, 10 or more characters<input type=password name=new autocomplete=new-password></label>
<label>New password again<input type=password name=again autocomplete=new-password></label><button>Save</button>"""


def allow_firewall(port):
    """Lets the home network, and nobody else, reach this program on this port. Windows asks for permission."""
    import ctypes
    import subprocess
    import sys
    if sys.platform != "win32":
        return
    name = "ShackPanel (home network only)"
    if subprocess.run(["netsh", "advfirewall", "firewall", "show", "rule", f"name={name}"], capture_output=True).returncode == 0:
        return
    print("Windows will now ask permission to change the firewall. Choose Yes.")
    exe = getattr(sys, "_base_executable", sys.executable)
    args = f'advfirewall firewall add rule name="{name}" dir=in action=allow program="{exe}" ' \
           f"protocol=TCP localport={port} remoteip=localsubnet"
    if ctypes.windll.shell32.ShellExecuteW(None, "runas", "netsh", args, None, 0) <= 32:
        print("The firewall was not changed, so other devices may not get through.")


def set_password(path):
    """Asks for a password in the window, then opens the panel to the home network."""
    print("Choose a password for opening ShackPanel from your other devices.")
    print("Nothing shows on the screen while you type.\n")
    while True:
        one = getpass.getpass("Password, 8 or more characters: ")
        if len(one) < 8:
            print("That is too short. Try again.\n")
        elif one != getpass.getpass("Type it again: "):
            print("Those did not match. Try again.\n")
        else:
            break
    cfg = json.loads(path.read_text(encoding="utf-8-sig")) if path.exists() else {}
    cfg.update(listen="0.0.0.0", password_hash=hash_password(one))
    path.write_text(json.dumps(cfg, indent=2), encoding="utf-8")
    print("\nPassword saved.")
    allow_firewall(cfg.get("web_port", DEFAULTS["web_port"]))
    print("Now close ShackPanel's window if it is open, and start it again.")


def lan_port(cfg, on_audio, on_status):
    return LanPort(cfg["host"], cfg.get("control_port", 50001), cfg["user"], cfg["password"],
                   MODELS[cfg["model"]]["receivers"] == 2, on_audio, on_status)


def checked_radio(d, kept, free=(), free_cables=()):
    """A radio's details from the Radios page, made safe to save. `kept` is what is saved for it already."""
    text = lambda k, n: " ".join(str(d.get(k) or "").split())[:n]           # noqa: E731
    model = d.get("model")
    if model not in MODELS:
        raise ValueError("choose which radio it is")
    new = {"name": text("name", 24) or model, "model": model}
    share = [str(p) for p in d.get("share") or []]
    if share:
        if bad := [p for p in share if p not in free]:
            raise ValueError(f"{bad[0]} is not available")
        new["share"] = share
    if "host" not in d:                     # by USB: keep any port or sound device set by hand
        return new | {k: kept[k] for k in ("port", "audio") if k in kept and kept.get("model") == model}
    host = text("host", 200).split("://")[-1].strip("/")
    host, _, port = host.partition(":")
    if not re.fullmatch(r"[A-Za-z0-9]([A-Za-z0-9.-]*[A-Za-z0-9])?", host):
        raise ValueError("the address should look like 192.168.1.50")
    if re.fullmatch(r"[0-9.]+", host):
        try:
            ipaddress.IPv4Address(host)
        except ValueError:
            raise ValueError(f"{host} is not a complete address. It needs four numbers, each up to 255, such as 192.168.1.50") from None
    if port and not (port.isdecimal() and 0 < int(port) < 65534):
        raise ValueError("the part after the colon should be a port number, such as 50001")
    new |= {"host": host, "user": text("user", 16), "password": str(d.get("password") or "")[:16] or kept.get("password", "")}
    if port and int(port) != 50001:
        new["control_port"] = int(port)
    if cable := d.get("cable"):
        if cable not in free_cables:
            raise ValueError("that sound cable is not available")
        new["cable"] = cable
    if not new["user"] or not new["password"]:
        raise ValueError("the network username and password are both needed")
    if not (new["user"] + new["password"]).isascii():
        raise ValueError("the radio only accepts plain letters, numbers and symbols in its username and password")
    return new


class Rig:
    """One radio, its sound, and the panels looking at it."""

    def __init__(self, hub, cfg, open_port=None, audio=True):
        self.hub, self.model, self.clients, self.cfg = hub, cfg["model"], {}, cfg
        self.name = cfg.get("name") or self.model
        if cfg.get("host") and not open_port:
            open_port, audio = lambda: lan_port(cfg, self.on_audio, self.on_audio_status).open(), False
        self.radio = Radio(self.model, open_port or usb_port(self.model, cfg.get("port")), self.on_state, self.on_scope)
        self.audio_state = {"audio": False, "audioproblem": ""}
        self.audio = Audio(cfg.get("audio") or MODELS[self.model]["audio"], self.radio.wanted,
                           self.on_audio, self.on_audio_status) if audio else None
        self.cable = Cable(cfg["cable"]) if cfg.get("cable") and cfg.get("host") else None
        self.control = None                 # {"call", "last", "seen"}: who has the radio, once there are members
        self.shares = [Share(p, self.radio) for p in cfg.get("share", [])]

    def start(self):
        self.radio.start()
        if self.audio:
            self.audio.start()
        if self.cable:
            self.cable.start()
        for s in self.shares:
            s.start()

    async def close(self):
        for s in self.shares:
            s.stop()
        for s in self.shares:
            await asyncio.to_thread(s.join, 4)
        self.radio.stop()
        if self.audio:
            self.audio.stopping = True
        await asyncio.to_thread(self.radio.join, 5)
        if self.cable:
            self.cable.stop()
            await asyncio.to_thread(self.cable.join, 4)
        await self.hang_up()

    async def hang_up(self, call=None):
        """Open panels reconnect by themselves a moment later."""
        await asyncio.gather(*(ws.close() for ws, c in list(self.clients.items()) if call is None or c["user"]["call"] == call),
                             return_exceptions=True)

    # ---- one person at a time has control; everyone else can watch and listen
    def _here(self, call):
        return any(c["user"]["call"] == call for c in self.clients.values())

    def free_for(self, user):
        c, now = self.control, time.monotonic()
        return not c or c["call"] == user["call"] or user["role"] == "admin" or now - c["last"] > IDLE \
            or (not self._here(c["call"]) and now - c["seen"] > AWAY)

    def take(self, user, on):
        name, had = user["call"], self.control and self.control["call"]
        if on:
            if user["role"] == "listen":
                raise ValueError("your login is for listening only")
            if not self.free_for(user):
                raise ValueError(f"{had or 'the shack password'} has control")
            now = time.monotonic()
            self.control = {"call": name, "last": now, "seen": now}
            if had != name:
                self.hub.members.note(name, f"took control of {self.name}" + (f" from {had or 'shack password'}" if had is not None else ""))
        elif had == name:
            self.control = None
            self.hub.members.note(name, f"released {self.name}")
        self.tell_control()

    def must_have(self, user):
        """Every command from a panel passes here."""
        if not self.hub.members:
            return
        if user["role"] == "listen":
            raise ValueError("your login is for listening only")
        if not self.control or self.control["call"] != user["call"]:
            raise ValueError("take control first")
        self.control["last"] = time.monotonic()

    def tell_control(self):
        if not self.hub.members:
            return
        calls = sorted({c["user"]["call"] or "shack password" for c in self.clients.values()})
        for c in self.clients.values():
            if not c["q"].full():
                c["q"].put_nowait(json.dumps({"t": "control", "holder": self.control and (self.control["call"] or "shack password"),
                                              "mine": bool(self.control and self.control["call"] == c["user"]["call"]), "here": calls}))

    # these arrive on other threads
    def on_state(self, delta): self._post("state", json.dumps({"t": "state", **delta}))

    def on_audio(self, pcm):
        if self.cable:
            self.cable.feed(pcm)
        self._post("audio", b"\x02\x00" + pcm)

    def on_scope(self, rx, lo, hi, oor, pts):
        self._post("scope", struct.pack("<BBBBII", 1, rx, oor, 0, lo, hi) + pts)

    def on_audio_status(self, ok, why):
        self.audio_state = {"audio": ok, "audioproblem": why}
        self.on_state(self.audio_state)

    def _post(self, kind, msg):
        loop = self.hub.loop
        if self.clients and loop and not loop.is_closed():
            try:
                loop.call_soon_threadsafe(self._fan, kind, msg)
            except RuntimeError:
                pass                        # shutting down

    def _fan(self, kind, msg):
        for c in list(self.clients.values()):
            if kind == "audio" and not c["audio"]:
                continue
            if c["q"].qsize() > 60 and kind != "state":
                continue                    # slow link: drop picture and sound, never state
            if c["q"].full():
                c["dead"] = True
                c["task"].cancel()
                continue
            c["q"].put_nowait(msg)


class Hub:
    def __init__(self, cfg, open_port=None, audio=True, memories=None, path=None, members=None):
        self.cfg, self.loop, self.path, self.fake, self.with_audio = cfg, None, path, open_port, audio
        self.setup_lock = asyncio.Lock()
        self.memories = Memories(memories)
        self.rigs = {r.get("name") or r["model"]: self.new_rig(r) for r in cfg["radios"]}
        self.members, self.wrong = Members(members), {}
        self.login_lock = asyncio.Lock()
        self.stop_key = secrets.token_urlsafe(24)
        # stays the same across restarts, so devices stay logged in until the password changes
        self.token = hmac.new(cfg["password_hash"].encode(), b"shackpanel session", "sha256").hexdigest() \
            if cfg["password_hash"] else secrets.token_urlsafe(32)

    def new_rig(self, r):
        return Rig(self, r, (lambda: self.fake(r["model"])) if self.fake else None, self.with_audio)

    # ---- the Radios page
    def radio_list(self, req):
        def address(c):
            return c["host"] + (f":{c['control_port']}" if "control_port" in c else "")
        return web.json_response({"local": req.remote in ("127.0.0.1", "::1"), "models": list(MODELS), "pairs": list(pairs()), "windows": sys.platform == "win32", "radios": [
            {"name": name, "share": {s.theirs: s.status() for s in r.shares}, "cable": r.cfg.get("cable", ""), "cablestatus": r.cable.status() if r.cable else "", "model": r.model, "host": address(r.cfg) if r.cfg.get("host") else "", "user": r.cfg.get("user", ""),
             "has_password": bool(r.cfg.get("password"))} for name, r in self.rigs.items()]})

    async def radios_get(self, req):
        return self.radio_list(req)

    async def cables_get(self, _):
        return web.json_response([] if self.fake else await asyncio.to_thread(list_cables))

    async def radios_post(self, req):
        # only at this computer, and only from our own page
        if req.remote not in ("127.0.0.1", "::1") or req.headers.get("Origin", "").split("://")[-1] != req.host \
                or req.content_type != "application/json":
            raise web.HTTPForbidden()
        self.members and self.members.note(req["user"]["call"], "used the Radios page")
        try:
            d = await req.json()
            old = d.get("old")
            if old is not None and old not in self.rigs:
                raise ValueError("that radio is no longer in the list. Reload this page")
            async with self.setup_lock:
                if d["op"] == "remove":
                    await self.change_radio(old, None)
                    return self.radio_list(req)
                taken = [p for n, r in self.rigs.items() if n != old for p in r.cfg.get("share", [])]
                free = [p for p in pairs() if p not in taken]
                cable = d["radio"].get("cable")
                cables = {self.rigs[old].cfg.get("cable")} if old else set()
                if cable and cable not in cables:
                    cables |= {c["ours"] for c in await asyncio.to_thread(list_cables)}
                    cables -= {r.cfg.get("cable") for n, r in self.rigs.items() if n != old}
                new = checked_radio(d["radio"], self.rigs[old].cfg if old else {}, free, cables)
                if d["op"] == "test":
                    return web.json_response({"result": await self.test_radio(new)})
                if new["name"] != old and new["name"] in self.rigs:
                    raise ValueError(f"there is already a radio called {new['name']}")
                if d["op"] == "save":
                    await self.change_radio(old, new)
                return self.radio_list(req)
        except (ValueError, KeyError, TypeError, AttributeError) as e:
            return web.json_response({"error": str(e) if type(e) is ValueError else "that was not understood"})
        except Exception as e:
            log.warning("radio setup: %s", e)
            return web.json_response({"error": str(e) or type(e).__name__})

    async def change_radio(self, old, new):
        """Swap, add or remove one radio while the others carry on. Saved first, so a failure changes nothing."""
        name = new and new["name"]
        order = [(name if n == old else n, new if n == old else r.cfg) for n, r in self.rigs.items() if new or n != old]
        if new and old is None:
            order.append((name, new))
        if self.path:
            cfg = json.loads(self.path.read_text(encoding="utf-8-sig")) if self.path.exists() else {}
            cfg["radios"] = [c for _, c in order]
            part = self.path.with_suffix(".part")
            part.touch(0o600)               # it holds the radios' passwords
            part.write_text(json.dumps(cfg, indent=2), encoding="utf-8")
            os.replace(part, self.path)
        gone = self.rigs.get(old)
        rigs = {n: self.rigs.get(n) if c is not new else self.new_rig(c) for n, c in order}
        self.rigs.clear()
        self.rigs.update(rigs)
        if gone:
            await gone.close()
        if new:
            rigs[name].start()
        for r in rigs.values():             # so every panel shows the new list
            await r.hang_up()

    async def test_radio(self, r):
        if self.fake:
            return "This is the pretend radio, so there is nothing to test."
        if not r.get("host"):
            port = r.get("port") or await asyncio.to_thread(find_usb, MODELS[r["model"]]["usb"])
            if not port:
                raise ValueError(f"no USB lead to an {r['model']} found. Is the radio switched on?")
            return f"Found it, on {port}."
        same = [x for x in self.rigs.values() if x.cfg.get("host") == r["host"]]
        try:
            for x in same:                  # let go of it ourselves first, as it may only take one connection
                x.radio.hold = True
            for _ in range(50):
                if not any(x.radio.port for x in same):
                    break
                await asyncio.sleep(0.1)
            port = lan_port(r, lambda pcm: None, lambda ok, why: None)

            def attempt():
                try:
                    port.open()
                finally:
                    port.close()
            await asyncio.to_thread(attempt)
        finally:
            for x in same:
                x.radio.hold = False
                x.radio.wake.set()
        return "It works. The radio accepted the login" + (f" and calls itself {port.name}." if port.name else ".")

    # ---- the Members page
    def member_list(self, **more):
        here = {c["user"]["call"] for r in self.rigs.values() for c in r.clients.values()}
        m = self.members
        return web.json_response({"ready": bool(self.cfg["password_hash"]), "rule": m.rule, "bands": list(BANDS), "licences": LICENCES,
                                  "members": [{"call": c, "here": c in here, **{k: v for k, v in p.items() if k != "hash"}}
                                              for c, p in sorted(m.people.items())], "log": m.log[:-101:-1], **more})

    async def members_get(self, _):
        return self.member_list()

    async def members_post(self, req):
        if req.headers.get("Origin", "").split("://")[-1] != req.host or req.content_type != "application/json":
            raise web.HTTPForbidden()
        m, me = self.members, req["user"]["call"]
        try:
            if not self.cfg["password_hash"]:
                raise ValueError("set the shack password first, with the ShackPanel password icon, then start ShackPanel again")
            d = await req.json()
            op, call, more, first = d["op"], d.get("old"), {}, not m
            if op != "save" and op != "rule" and call not in m.people:
                raise ValueError("that member is no longer in the list. Reload this page")
            if call and call == me and op != "password" and (op == "remove" or d["member"].get("role") != "admin" or not d["member"].get("active", True)):
                raise ValueError("you cannot take away your own access. Ask another administrator")
            if op == "save":
                new, password = await asyncio.to_thread(m.save, call, d["member"])
                more = {"password": password, "for": new}
                p = m.people[new]
                m.note(me, f"{'changed' if call else 'added'} {new}: {p['licence']}, {p['role']}, "
                           f"{'all bands' if p['bands'] is None else ' '.join(p['bands']) or 'no bands'}{'' if p['active'] else ', switched off'}")
            elif op == "password":
                more = {"password": await asyncio.to_thread(m.reset, call), "for": call}
                m.note(me, f"gave {call} a new temporary password")
            elif op == "remove":
                m.remove(call)
                m.note(me, f"removed {call}")
            elif op == "rule":
                m.set_rule(d["rule"])
                m.note(me, "changed the transmit rule to " + {"club": "club callsign", "own": "members' own callsigns"}[m.rule])
            else:
                raise ValueError("unknown request")
        except (ValueError, KeyError, TypeError, AttributeError) as e:
            return web.json_response({"error": str(e) if type(e) is ValueError else "that was not understood"})
        except OSError as e:
            log.warning("members: %s", e)
            return web.json_response({"error": "could not save: " + str(e)})
        for r in self.rigs.values():        # their panels reconnect with the new rights, or not at all
            if op in ("save", "remove") and r.control and r.control["call"] == call:
                r.control = None
            await r.hang_up(None if op == "rule" or first or not m else call)
            r.tell_control()
        return self.member_list(**more)

    def who(self, req):
        """The logged in person, or None."""
        if not self.cfg["password_hash"]:
            return OWNER
        cookie = req.cookies.get("shackpanel", "")
        if cookie.isascii() and hmac.compare_digest(cookie, self.token):
            return OWNER
        return self.members.from_session(cookie)

    async def password_page(self, req, problem=""):
        if not req["user"]["call"]:
            raise web.HTTPFound("/")
        return web.Response(text=FORM % ("/password", CHANGE % (f"<p>{problem}</p>" if problem else "")), content_type="text/html")

    async def password_post(self, req):
        if req.headers.get("Origin", "").split("://")[-1] != req.host:
            raise web.HTTPForbidden()
        d, call = await req.post(), req["user"]["call"]
        if d.get("new") != d.get("again"):
            return await self.password_page(req, "The two new passwords did not match.")
        try:
            async with self.login_lock:
                await asyncio.to_thread(self.members.change_password, call, str(d.get("old", ""))[:200], str(d.get("new", "")))
        except ValueError as e:
            return await self.password_page(req, str(e).capitalize() + ".")
        self.members.note(call, "chose a new password")
        for r in self.rigs.values():
            await r.hang_up(call)
        raise self.logged_in(req, self.members.session(call))

    def logged_in(self, req, cookie):
        r = web.HTTPFound("/")
        r.set_cookie("shackpanel", cookie, httponly=True, samesite="Strict", max_age=30 * 86400, secure=req.secure)
        return r

    async def logout(self, req):
        if req.headers.get("Origin", "").split("://")[-1] != req.host:
            raise web.HTTPForbidden()
        r = web.HTTPFound("/")
        r.del_cookie("shackpanel")
        raise r

    # ---- web
    def app(self):
        @web.middleware
        async def guard(req, handler):
            host = req.host.rsplit(":", 1)[0] if ":" in req.host else req.host
            if self.cfg["listen"] in LOCAL and host not in LOCAL:
                raise web.HTTPForbidden()   # stops other web sites reaching us by a DNS trick
            if req.path == "/stop":
                return await handler(req)   # has its own key
            user = req["user"] = self.who(req)
            if req.path != "/login":
                if not user:
                    if req.path == "/":
                        return web.Response(text=self.login_page(), content_type="text/html")
                    if req.path in ("/setup", "/members", "/password"):
                        raise web.HTTPFound("/")
                    raise web.HTTPUnauthorized()
                if user.get("must_change") and req.path not in ("/password", "/logout"):
                    raise web.HTTPFound("/password") if req.path == "/" else web.HTTPForbidden()
                if req.path in ADMIN and user["role"] != "admin":
                    raise web.HTTPFound("/") if req.path in ("/setup", "/members") else web.HTTPForbidden()
            r = await handler(req)
            if not r.prepared:
                r.headers["Cache-Control"] = "no-cache"
            return r

        app = web.Application(middlewares=[guard])
        app.router.add_get("/", self.index)
        app.router.add_post("/login", self.login)
        app.router.add_get("/mac", self.mac)
        app.router.add_get("/setup", self.setup)
        app.router.add_get("/api/radios", self.radios_get)
        app.router.add_post("/api/radios", self.radios_post)
        app.router.add_get("/api/cables", self.cables_get)
        app.router.add_get("/members", self.members_page)
        app.router.add_get("/api/members", self.members_get)
        app.router.add_post("/api/members", self.members_post)
        app.router.add_get("/password", self.password_page)
        app.router.add_post("/password", self.password_post)
        app.router.add_post("/logout", self.logout)
        app.router.add_get("/ws", self.ws)
        app.router.add_post("/stop", self.stop_request)
        app.router.add_static("/", WEB)
        app.on_startup.append(self.start)
        app.on_shutdown.append(self.stop)
        return app

    def login_page(self, problem=""):
        return FORM % ("/login", (f"<p>{problem}</p>" if problem else "") + (CALL if self.members else "") + PASSWORD % ("" if self.members else "autofocus"))

    async def members_page(self, _):
        return web.FileResponse(WEB / "members.html")

    async def index(self, req):
        if not self.rigs:
            if req["user"]["role"] != "admin":
                return web.Response(text="No radio has been set up yet.")
            raise web.HTTPFound("/setup")
        return web.FileResponse(WEB / "index.html")

    async def setup(self, _):
        return web.FileResponse(WEB / "setup.html")

    async def mac(self, _):
        """The program itself, packed for a Mac, with a copy of the memories. No passwords go in it."""
        import io
        import zipfile
        out = io.BytesIO()
        with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
            files = [ROOT / "requirements.txt", *(ROOT / "mac").glob("*"), *(ROOT / "shackpanel").glob("*.py"), *WEB.glob("*")]
            for f in files:
                name = f.name if f.parent == ROOT / "mac" else f.relative_to(ROOT).as_posix()
                info = zipfile.ZipInfo("ShackPanel-Mac/" + name)
                info.external_attr = (0o755 if f.suffix == ".sh" else 0o644) << 16
                z.writestr(info, f.read_bytes().replace(b"\r\n", b"\n"), zipfile.ZIP_DEFLATED)
            z.writestr("ShackPanel-Mac/memories.json", json.dumps({"banks": self.memories.banks}, ensure_ascii=False))
        return web.Response(body=out.getvalue(), content_type="application/zip",
                            headers={"Content-Disposition": 'attachment; filename="ShackPanel-Mac.zip"'})

    async def login(self, req):
        d = await req.post()
        given, call = str(d.get("password", ""))[:200], str(d.get("call", "")).strip()[:20]
        now = time.monotonic()
        self.wrong = {k: v for k, v in self.wrong.items() if now - v[1] < BARRED}
        cookie = None
        async with self.login_lock:         # one guess at a time, and wrong ones are slow
            if self.wrong.get(req.remote, (0, 0))[0] >= TRIES:
                return web.Response(text=self.login_page("Too many wrong tries. Wait five minutes."), content_type="text/html", status=429)
            if call:
                good = await asyncio.to_thread(self.members.check, call, given)
                if good:
                    cookie = self.members.session(good)
                    self.members.note(good, "logged in")
            elif self.cfg["password_hash"] and await asyncio.to_thread(password_ok, given, self.cfg["password_hash"]):
                cookie = self.token
            if not cookie:
                self.wrong[req.remote] = (self.wrong.get(req.remote, (0, 0))[0] + 1, now)
                log.warning("wrong password from %s", req.remote)
                if self.members:
                    self.members.note("someone", f"failed to log in from {req.remote}")
                await asyncio.sleep(1.5)
                return web.Response(text=self.login_page("That was not right. Try again."), content_type="text/html")
        self.wrong.pop(req.remote, None)
        raise self.logged_in(req, cookie)

    async def stop_request(self, req):
        """Lets a fresh start of the program close the old one. The key is only readable on this PC."""
        if not hmac.compare_digest(req.headers.get("X-Stop-Key", ""), self.stop_key):
            raise web.HTTPForbidden()
        log.info("stopping: started again")
        asyncio.get_running_loop().call_later(0.2, signal.raise_signal, signal.SIGINT)
        return web.Response(text="ok")

    def memory_request(self, rig, d, user):
        s = rig.radio.state
        if self.members and d["op"] not in ("recall", "add") and user["role"] != "admin":
            raise ValueError("only an administrator can change the memory banks")
        if user["role"] == "listen":
            raise ValueError("your login is for listening only")
        if d["op"] == "recall":
            rig.must_have(user)
            m = self.memories.find(d["id"])[1]
            rig.radio.command("recall", {"freq": m["freq"], "mode": m["mode"]})
            return
        self.memories.change(d, {"freq": s["freq"], "mode": s["mode"]} if s["online"] else None)
        for r in self.rigs.values():
            r._fan("state", self.memory_message())

    def memory_message(self):
        return json.dumps({"t": "memories", "banks": self.memories.banks})

    async def start(self, _):
        self.loop = asyncio.get_running_loop()
        for r in self.rigs.values():
            r.start()

    async def stop(self, _):
        await asyncio.gather(*(r.close() for r in self.rigs.values()))

    async def ws(self, req):
        origin = req.headers.get("Origin", "")
        if origin.split("://")[-1] != req.host:
            raise web.HTTPForbidden()
        if not self.rigs:
            raise web.HTTPNotFound()
        rig = self.rigs.get(req.query.get("radio")) or next(iter(self.rigs.values()))
        ws = web.WebSocketResponse(heartbeat=10, max_msg_size=4096)
        await ws.prepare(req)
        q = asyncio.Queue(400)
        m, user = MODELS[rig.model], req["user"]
        where, why = rights(user, self.members.rule)
        me = {**user, "tx": where, "txwhy": why} if self.members else None
        q.put_nowait(json.dumps({"t": "hello", "version": __version__, "rate": RATE, "spans": SPANS, "radios": {k: MODELS[r.model]["ranges"] for k, r in self.rigs.items()}, "model": rig.name, "me": me, "admin": user["role"] == "admin",
                                 **{k: m[k] for k in ("bands", "modes", "att", "preamp", "receivers", "ranges", "second", "data")}}))
        q.put_nowait(self.memory_message())
        q.put_nowait(json.dumps({"t": "state", **rig.radio.state, **rig.audio_state}))

        async def sender():
            while True:
                item = await q.get()
                await (ws.send_str(item) if isinstance(item, str) else ws.send_bytes(item))
        c = rig.clients[ws] = {"q": q, "audio": False, "user": user, "task": asyncio.create_task(sender())}
        rig.radio.use(1)
        rig.tell_control()
        log.info("%s panel opened from %s (%d)", rig.model, req.remote, len(rig.clients))
        try:
            async for msg in ws:
                if c.get("dead"):
                    break
                if msg.type != WSMsgType.TEXT:
                    continue
                try:
                    d = json.loads(msg.data)
                    if d["c"] == "audio":
                        c["audio"] = bool(d["v"])
                    elif d["c"] == "mem":
                        self.memory_request(rig, d["v"], user)
                    elif d["c"] == "control":
                        if self.members:
                            rig.take(user, bool(d["v"]))
                    else:
                        rig.must_have(user)
                        rig.radio.command(d["c"], d.get("v"))
                except (ValueError, KeyError, TypeError) as e:
                    q.put_nowait(json.dumps({"t": "refused", "why": str(e)}))
        finally:
            c["task"].cancel()
            rig.clients.pop(ws, None)
            if rig.control and rig.control["call"] == user["call"]:
                rig.control["seen"] = time.monotonic()
            rig.radio.use(-1)
            rig.tell_control()
            log.info("%s panel closed (%d)", rig.model, len(rig.clients))
        return ws


def tidy_on_close(rigs):
    """Closing the black window normally kills us outright; this gives the radio a moment to be put back."""
    import sys
    if sys.platform != "win32":             # closing the Terminal window: shut down as for Ctrl+C
        signal.signal(signal.SIGHUP, lambda *_: signal.raise_signal(signal.SIGINT))
        return None
    import ctypes

    @ctypes.WINFUNCTYPE(ctypes.c_int, ctypes.c_uint)
    def handler(event):
        if event == 0:                      # Ctrl+C already shuts down cleanly
            return 0
        log.info("window closed")
        for r in rigs:
            r.radio.stop()
        for r in rigs:
            r.radio.join(2)
        return 0
    ctypes.windll.kernel32.SetConsoleCtrlHandler(handler, 1)
    return handler                          # must be kept alive by the caller


def stop_other(url):
    import time
    import urllib.request
    try:
        req = urllib.request.Request(url + "stop", data=b"", headers={"X-Stop-Key": STOP_KEY.read_text()})
        urllib.request.urlopen(req, timeout=3).read()
    except OSError:
        return False
    for _ in range(40):
        if not already_running(int(url.rsplit(":", 1)[1].strip("/"))):
            return True
        time.sleep(0.25)
    return False


def already_running(port):
    import socket
    with socket.socket() as s:
        s.settimeout(0.5)
        return s.connect_ex(("127.0.0.1", port)) == 0


def main():
    ap = argparse.ArgumentParser(prog="shackpanel")
    ap.add_argument("--demo", action="store_true", help="pretend radio, no hardware touched")
    ap.add_argument("--web-port", type=int)
    ap.add_argument("--open", action="store_true", help="open the panel in the browser")
    ap.add_argument("--set-password", action="store_true", help="choose a password and allow other devices")
    a = ap.parse_args()
    if a.set_password:
        return set_password(ROOT / "config.json")
    cfg, f = dict(DEFAULTS), ROOT / "config.json"
    if f.exists() and not a.demo:           # the pretend radio stays on this PC, with no password
        cfg.update(json.loads(f.read_text(encoding="utf-8-sig")))
    if a.web_port:
        cfg["web_port"] = a.web_port
    url = f"http://localhost:{cfg['web_port']}/"
    if already_running(cfg["web_port"]):
        print("Closing the copy that is already running...")
        if not stop_other(url):
            raise SystemExit("ShackPanel is already running. Close its window, then start it again.")
    if cfg["listen"] not in LOCAL and not cfg["password_hash"]:
        raise SystemExit("config.json: run SetPassword.cmd before opening the panel to the network")
    (ROOT / "logs").mkdir(exist_ok=True)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s", handlers=[
        logging.StreamHandler(),
        RotatingFileHandler(ROOT / "logs" / ("demo.log" if a.demo else "shackpanel.log"), maxBytes=1_000_000, backupCount=5)])
    logging.getLogger("aiohttp.access").setLevel(logging.WARNING)
    if a.demo:
        from .demo import FakePort
        hub = Hub(cfg, FakePort, audio=False)
    else:
        hub = Hub(cfg, memories=ROOT / "memories.json", path=f, members=ROOT / "members.json")
    if not a.demo:
        STOP_KEY.write_text(hub.stop_key)
    log.info("ShackPanel %s on http://localhost:%s", __version__, cfg["web_port"])
    if cfg["listen"] not in LOCAL:
        import socket
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
                probe.connect(("192.0.2.1", 9))         # sends nothing; shows which address we would use
                log.info("from other devices: http://%s:%s", probe.getsockname()[0], cfg["web_port"])
        except OSError:
            pass
    if a.open:
        threading.Timer(1.5, webbrowser.open, [url]).start()
    keep = tidy_on_close(hub.rigs.values())         # noqa: F841
    web.run_app(hub.app(), host=cfg["listen"], port=cfg["web_port"], print=None)


if __name__ == "__main__":
    main()
