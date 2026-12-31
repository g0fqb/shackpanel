"""The whole club chain in Edge (hidden), all on this computer: website, two members' apps, pretend radio. browser_club.py OUTDIR"""
import asyncio, sys, tempfile, threading, time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from aiohttp import web
from playwright.sync_api import sync_playwright
import club.site
from club.site import Site
from shackpanel.server import DEFAULTS, Hub
from tests.fake_lan import FakeLan
out, W = sys.argv[1], "http://localhost:8660/"
club.site.BEAT = 2            # seconds, so the test is quick
radio = FakeLan(); radio.start(); T = Path(tempfile.mkdtemp())
def hub(n): (T / n).mkdir(); (T / n / "config.json").write_text('{"radios": []}'); return Hub({**DEFAULTS, "radios": []}, audio=False, path=T / n / "config.json")


async def serve():
    for port, app in ((8660, Site("an admin password", T / "site").app()), (8661, hub("a").app()), (8662, hub("b").app())):
        r = web.AppRunner(app); await r.setup(); await web.TCPSite(r, "127.0.0.1", port).start()
    await asyncio.sleep(65)
threading.Thread(target=lambda: asyncio.run(serve()), daemon=True).start(); time.sleep(2)
with sync_playwright() as p:
    b = p.chromium.launch(channel="msedge"); errs = []

    def person():
        pg = b.new_context(viewport={"width": 1200, "height": 950}).new_page(); pg.set_default_timeout(8000)
        pg.on("console", lambda m: errs.append(m.text) if m.type in ("error", "warning") else None); pg.on("pageerror", lambda e: errs.append(str(e))); return pg
    boss = person(); boss.goto(W); boss.screenshot(path=out + "/c_login.png"); boss.fill("[name=password]", "an admin password"); boss.click(".enter button"); boss.click("button:has-text('RADIO SETTINGS')")
    print("bands ticked to start with:", [x.get_attribute("value") for x in boss.locator("#rbands input:checked").all()])
    boss.select_option("#rmodel", "IC-7610"); boss.fill("#rhost", "127.0.0.1"); boss.fill("#rport", str(radio.base)); boss.fill("#ruser", "me"); boss.fill("#rpass", "secret"); boss.screenshot(path=out + "/c_radio.png"); boss.click("#rsave"); boss.wait_for_selector("text=The radio is free"); temp = {}
    for call, lic in (("G4AAA", "Full"), ("M7BBB", "Foundation")):
        boss.click("#add"); boss.fill("#call", call); boss.select_option("#licence", lic); boss.click("#save"); boss.wait_for_selector(f"#newpass:has-text('{call}')"); temp[call] = boss.inner_text("#newpass code")
    apps = {}
    for call, port in (("G4AAA", 8661), ("M7BBB", 8662)):
        pg = apps[call] = person(); pg.goto(f"http://localhost:{port}/"); pg.wait_for_selector("text=No radios yet"); pg.click("#add"); pg.select_option("#how", "club"); pg.fill("#club", W); pg.click("#test"); pg.wait_for_selector("#result.good")
        if call == "G4AAA": print(pg.inner_text("#result")); pg.screenshot(path=out + "/c_add.png")
        pg.click("#save"); pg.click(".radio button:has-text('OPEN')"); pg.fill("#ccall", call.lower()); pg.fill("#cpw", temp[call])
        if call == "G4AAA": pg.screenshot(path=out + "/c_applogin.png")
        pg.click("#cgo"); pg.wait_for_selector("#cnew:visible"); pg.fill("#cpw", temp[call]); pg.fill("#cnew", "my own password"); pg.fill("#cagain", "my own password"); pg.click("#cgo"); pg.wait_for_selector("text=ready to connect")
    a, m = apps.values(); a.click("#cgo"); a.wait_for_selector("#rig:not(.off)"); a.wait_for_timeout(1500); print("bands shown:", [x.inner_text() for x in a.locator("#bands button:visible").all()], "|", a.inner_text("#rights"))
    a.screenshot(path=out + "/c_on.png"); m.click("#cgo"); m.wait_for_selector("text=In use by G4AAA since"); print(m.inner_text("#why")); m.screenshot(path=out + "/c_busy.png")
    boss.wait_for_selector("text=In use by G4AAA"); boss.screenshot(path=out + "/c_admin.png", full_page=True); a.click("#leave"); a.wait_for_selector("text=ready to connect"); m.click("#cgo"); m.wait_for_selector("#rig:not(.off)"); print("second member:", m.inner_text("#rights"))
    boss.click("button:has-text('END THEIR TURN')"); boss.click("text=SURE?"); m.wait_for_selector("text=Your turn on the radio has ended"); print(m.inner_text("#why")); boss.set_viewport_size({"width": 400, "height": 800}); boss.screenshot(path=out + "/c_phone.png")
    print("browser errors", errs); b.close()
