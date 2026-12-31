"""The web side: serves the panel and carries state, waterfall and audio to each browser."""
import argparse
import asyncio
import base64
import getpass
import hashlib
import hmac
import json
import logging
import secrets
import signal
import struct
import threading
import webbrowser
from logging.handlers import RotatingFileHandler
from pathlib import Path

from aiohttp import WSMsgType, web

from . import __version__
from .audio import RATE, Audio
from .lan import LanPort
from .memory import Memories
from .models import MODELS
from .radio import SPANS, Radio, usb_port

ROOT = Path(__file__).resolve().parent.parent
WEB = Path(__file__).resolve().parent / "web"
LOCAL = {"localhost", "127.0.0.1"}
# a radio may also have "port" and "audio", for when they cannot be found automatically,
# or "host", "user" and "password" to use its network socket instead of USB, and a "name" for its button
DEFAULTS = dict(radios=[{"model": "IC-7610"}, {"model": "IC-9700"}], listen="127.0.0.1", web_port=8610, password_hash="")
STOP_KEY = ROOT / "logs" / "stop.key"
log = logging.getLogger("server")
LOGIN = """<!doctype html><meta name=viewport content="width=device-width"><title>ShackPanel</title>
<body style="background:#111;color:#ddd;font:18px sans-serif;display:grid;place-content:center;height:90vh">
<form method=post action=/login>Password <input type=password name=password autofocus><button>Open</button></form>"""


def hash_password(password, salt=None):
    salt = salt or secrets.token_bytes(16)
    key = hashlib.scrypt(password.encode(), salt=salt, n=16384, r=8, p=1)
    return base64.b64encode(salt + key).decode()


def password_ok(password, stored):
    return hmac.compare_digest(hash_password(password, base64.b64decode(stored)[:16]), stored)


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


def add_radio(path):
    """Asks for a radio's network details in the window, tries them, and saves them."""
    print("Connect to a radio through its network socket.")
    print("The radio needs Network Control switched on, with a network user and password set in its menus.\n")
    names = list(MODELS)
    for i, m in enumerate(names, 1):
        print(f"  {i}  {m}")
    while (n := input("Which radio? Type its number: ").strip()) not in [str(i + 1) for i in range(len(names))]:
        pass
    model = names[int(n) - 1]
    label = input(f"Name for its button [{model} network]: ").strip()[:24] or f"{model} network"
    host = input("Its address, such as 192.168.1.50: ").strip()
    user = input("Network username: ").strip()
    print("Nothing shows on the screen while you type the password.")
    entry = {"name": label, "model": model, "host": host, "user": user, "password": getpass.getpass("Network password: ")}
    print("\nTrying it (receive only)...")
    port = lan_port(entry, lambda pcm: None, lambda ok, why: None)
    try:
        port.open()
        print("Connected, and the radio accepted the login.")
    except Exception as e:
        print(f"It did not work: {e}")
        if input("Save it anyway? y or n: ").strip().lower() != "y":
            return
    finally:
        port.close()
    cfg = json.loads(path.read_text(encoding="utf-8-sig")) if path.exists() else {}
    radios = cfg.get("radios", DEFAULTS["radios"])
    cfg["radios"] = [entry] + [r for r in radios if r.get("name", r["model"]) != label]
    path.write_text(json.dumps(cfg, indent=2), encoding="utf-8")
    path.chmod(0o600)                       # it holds the radio's password
    print(f"Saved as \"{label}\". Start ShackPanel again to see it.")


class Rig:
    """One radio, its sound, and the panels looking at it."""

    def __init__(self, hub, cfg, open_port=None, audio=True):
        self.hub, self.model, self.clients = hub, cfg["model"], {}
        self.name = cfg.get("name") or self.model
        if cfg.get("host") and not open_port:
            open_port, audio = lambda: lan_port(cfg, self.on_audio, self.on_audio_status).open(), False
        self.radio = Radio(self.model, open_port or usb_port(self.model, cfg.get("port")), self.on_state, self.on_scope)
        self.audio_state = {"audio": False, "audioproblem": ""}
        self.audio = Audio(cfg.get("audio") or MODELS[self.model]["audio"], self.radio.wanted,
                           self.on_audio, self.on_audio_status) if audio else None

    # these arrive on other threads
    def on_state(self, delta): self._post("state", json.dumps({"t": "state", **delta}))
    def on_audio(self, pcm): self._post("audio", b"\x02\x00" + pcm)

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
    def __init__(self, cfg, open_port=None, audio=True, memories=None):
        self.cfg, self.loop = cfg, None
        self.memories = Memories(memories)
        self.rigs = {r.get("name") or r["model"]: Rig(self, r, (lambda m=r["model"]: open_port(m)) if open_port else None, audio)
                     for r in cfg["radios"]}
        self.login_lock = asyncio.Lock()
        self.stop_key = secrets.token_urlsafe(24)
        # stays the same across restarts, so devices stay logged in until the password changes
        self.token = hmac.new(cfg["password_hash"].encode(), b"shackpanel session", "sha256").hexdigest() \
            if cfg["password_hash"] else secrets.token_urlsafe(32)

    # ---- web
    def app(self):
        @web.middleware
        async def guard(req, handler):
            host = req.host.rsplit(":", 1)[0] if ":" in req.host else req.host
            if self.cfg["listen"] in LOCAL and host not in LOCAL:
                raise web.HTTPForbidden()   # stops other web sites reaching us by a DNS trick
            if req.path == "/stop":
                return await handler(req)   # has its own key
            if self.cfg["password_hash"] and req.path != "/login" and \
                    not hmac.compare_digest(req.cookies.get("shackpanel", ""), self.token):
                if req.path == "/":
                    return web.Response(text=LOGIN, content_type="text/html")
                raise web.HTTPUnauthorized()
            r = await handler(req)
            if not r.prepared:
                r.headers["Cache-Control"] = "no-cache"
            return r

        app = web.Application(middlewares=[guard])
        app.router.add_get("/", self.index)
        app.router.add_post("/login", self.login)
        app.router.add_get("/mac", self.mac)
        app.router.add_get("/ws", self.ws)
        app.router.add_post("/stop", self.stop_request)
        app.router.add_static("/", WEB)
        app.on_startup.append(self.start)
        app.on_shutdown.append(self.stop)
        return app

    async def index(self, _):
        return web.FileResponse(WEB / "index.html")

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
        given = str((await req.post()).get("password", ""))[:200]
        async with self.login_lock:         # one guess at a time, and wrong ones are slow
            good = bool(self.cfg["password_hash"]) and await asyncio.to_thread(password_ok, given, self.cfg["password_hash"])
            if not good:
                log.warning("wrong password from %s", req.remote)
                await asyncio.sleep(1.5)
                raise web.HTTPFound("/")
        r = web.HTTPFound("/")
        r.set_cookie("shackpanel", self.token, httponly=True, samesite="Strict", max_age=30 * 86400)
        raise r

    async def stop_request(self, req):
        """Lets a fresh start of the program close the old one. The key is only readable on this PC."""
        if not hmac.compare_digest(req.headers.get("X-Stop-Key", ""), self.stop_key):
            raise web.HTTPForbidden()
        log.info("stopping: started again")
        asyncio.get_running_loop().call_later(0.2, signal.raise_signal, signal.SIGINT)
        return web.Response(text="ok")

    def memory_request(self, rig, d):
        s = rig.radio.state
        if d["op"] == "recall":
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
            r.radio.start()
            if r.audio:
                r.audio.start()

    async def stop(self, _):
        for r in self.rigs.values():
            r.radio.stop()
            if r.audio:
                r.audio.stopping = True
        for r in self.rigs.values():
            await asyncio.to_thread(r.radio.join, 3)
            for ws in list(r.clients):
                await ws.close()

    async def ws(self, req):
        origin = req.headers.get("Origin", "")
        if origin.split("://")[-1] != req.host:
            raise web.HTTPForbidden()
        rig = self.rigs.get(req.query.get("radio"), next(iter(self.rigs.values())))
        ws = web.WebSocketResponse(heartbeat=10, max_msg_size=4096)
        await ws.prepare(req)
        q = asyncio.Queue(400)
        m = MODELS[rig.model]
        q.put_nowait(json.dumps({"t": "hello", "version": __version__, "rate": RATE, "spans": SPANS, "radios": {k: MODELS[r.model]["ranges"] for k, r in self.rigs.items()}, "model": rig.name,
                                 **{k: m[k] for k in ("bands", "modes", "att", "preamp", "receivers", "ranges", "second", "data")}}))
        q.put_nowait(self.memory_message())
        q.put_nowait(json.dumps({"t": "state", **rig.radio.state, **rig.audio_state}))

        async def sender():
            while True:
                item = await q.get()
                await (ws.send_str(item) if isinstance(item, str) else ws.send_bytes(item))
        c = rig.clients[ws] = {"q": q, "audio": False, "task": asyncio.create_task(sender())}
        rig.radio.use(1)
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
                        self.memory_request(rig, d["v"])
                    else:
                        rig.radio.command(d["c"], d.get("v"))
                except (ValueError, KeyError, TypeError) as e:
                    q.put_nowait(json.dumps({"t": "refused", "why": str(e)}))
        finally:
            c["task"].cancel()
            rig.clients.pop(ws, None)
            rig.radio.use(-1)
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
    ap.add_argument("--add-radio", action="store_true", help="set up a radio through its network socket")
    a = ap.parse_args()
    if a.add_radio:
        return add_radio(ROOT / "config.json")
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
        hub = Hub(cfg, memories=ROOT / "memories.json")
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
