"""Members in Edge (hidden), with its own pretend radio: add two, log both in, pass control. browser_members.py OUTDIR"""
import asyncio, sys, tempfile, threading, time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from aiohttp import web
from playwright.sync_api import sync_playwright
from shackpanel.demo import FakePort
from shackpanel.server import DEFAULTS, Hub, hash_password
out, U = sys.argv[1], "http://localhost:8656/"
hub = Hub({**DEFAULTS, "password_hash": hash_password("shack password")}, FakePort, audio=False, members=Path(tempfile.mkdtemp()) / "members.json")


async def serve():
    r = web.AppRunner(hub.app()); await r.setup(); await web.TCPSite(r, "127.0.0.1", 8656).start(); await asyncio.sleep(90)
threading.Thread(target=lambda: asyncio.run(serve()), daemon=True).start(); time.sleep(1.5)
with sync_playwright() as p:
    b = p.chromium.launch(channel="msedge"); errs = []

    def person(w=1200, h=950):
        pg = b.new_context(viewport={"width": w, "height": h}).new_page(); pg.set_default_timeout(8000)
        pg.on("console", lambda m: errs.append(m.text) if m.type in ("error", "warning") else None); pg.on("pageerror", lambda e: errs.append(str(e))); return pg
    boss = person(); boss.goto(U); boss.fill("[name=password]", "shack password"); boss.click("button"); boss.wait_for_selector("#rig:not(.off)"); print("no members: control box shown", boss.is_visible("#who"))
    boss.click("#setup"); boss.click("text=MEMBERS"); people = {}
    for call, lic, role in (("G4AAA", "Full", "operate"), ("M7BBB", "Foundation", "operate")):
        boss.click("#add"); boss.fill("#call", call); boss.select_option("#licence", lic); boss.select_option("#role", role)
        if call == "M7BBB": boss.uncheck("#all"); boss.check("#bandlist input[value='7']"); boss.screenshot(path=out + "/member_edit.png")
        boss.click("#save"); boss.wait_for_selector(f"#newpass:has-text('{call}')"); people[call] = boss.inner_text("#newpass code")
    boss.screenshot(path=out + "/members.png"); pages = {}
    for call, temp in people.items():
        pg = pages[call] = person(); pg.goto(U); pg.fill("[name=call]", call.lower()); pg.fill("[name=password]", temp)
        if call == "G4AAA": pg.screenshot(path=out + "/login.png")
        pg.click("button"); pg.fill("[name=old]", temp); pg.fill("[name=new]", "my own password"); pg.fill("[name=again]", "my own password"); pg.click("button"); pg.wait_for_selector("#rig:not(.off)")
    a, m = pages.values(); f = lambda pg: pg.inner_text("#freq").replace("\n", "")
    was = f(a); a.click("#up"); a.wait_for_selector("#toast.show"); print("without control:", a.inner_text("#toast"), "| unchanged", f(a) == was, "| RADIOS link shown", a.is_visible("#setup"))
    a.click("#take"); a.wait_for_selector("text=You have control"); m.wait_for_selector("text=G4AAA has control"); a.click("#up"); m.wait_for_function("t => document.querySelector('#freq').innerText.replace(/\\n/g, '') !== t", arg=was); print("with control:", was, "->", f(m), "seen by the other")
    print("rights:", a.inner_text("#rights"), "|", m.inner_text("#rights")); a.screenshot(path=out + "/member_panel.png")
    boss.reload(); boss.select_option("#rule", "own"); m.wait_for_selector("text=not allowed on this frequency"); print("own callsigns:", m.inner_text("#rights")); a.wait_for_selector("text=You have control")
    a.click("#take"); a.wait_for_selector("text=Nobody has control"); m.click("#take"); m.wait_for_selector("text=You have control"); m.click("#bands button:has-text('7')"); m.wait_for_selector("text=your limit here is 25 W"); print("on 7 MHz:", m.inner_text("#rights"))
    m.set_viewport_size({"width": 400, "height": 800}); m.screenshot(path=out + "/member_phone.png", full_page=True); m.click("text=Log out"); m.wait_for_selector("[name=call]"); print("log:", boss.locator("#log div").count(), "lines; browser errors", errs); b.close()
