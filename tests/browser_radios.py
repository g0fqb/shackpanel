"""The Radios page in Edge (hidden): add, mistype, fix, remove. browser_radios.py URL OUTDIR"""
import sys
from playwright.sync_api import sync_playwright
url, out = sys.argv[1:3]
with sync_playwright() as p:
    b = p.chromium.launch(channel="msedge"); pg = b.new_page(viewport={"width": 1200, "height": 800}); errs = []; pg.set_default_timeout(8000)
    pg.on("console", lambda m: errs.append(m.text) if m.type in ("error", "warning") else None); pg.on("pageerror", lambda e: errs.append(str(e)))
    pg.goto(url); pg.click("#setup"); pg.wait_for_selector(".radio >> nth=1")
    names = lambda: pg.locator(".radio b").all_inner_texts()
    pg.click("#add"); print("suggested", pg.input_value("#name"))
    pg.fill("#host", "192.168.1"); pg.fill("#user", "me"); pg.fill("#password", "secret"); pg.click("#save"); pg.wait_for_selector("#result.bad"); print("refused:", pg.inner_text("#result")); pg.screenshot(path=out + "/radios_bad.png")
    pg.fill("#host", "192.168.1.109"); pg.click("#save"); pg.wait_for_selector(".radio >> nth=2"); print(names())
    pg.click(".radio:has-text('IC-7610 network') >> text=EDIT"); print("edit shows", pg.input_value("#host"), repr(pg.input_value("#password")), pg.get_attribute("#password", "placeholder"))
    pg.fill("#host", "192.168.1.108"); pg.fill("#name", "Shack 7610"); pg.click("#test"); pg.wait_for_selector("#result.good"); pg.click("#save"); pg.wait_for_selector("text=192.168.1.108"); print(names())
    pg.screenshot(path=out + "/radios.png")
    pg.click(".radio:has-text('Shack 7610') >> text=OPEN"); pg.wait_for_selector("#rig:not(.off)"); print("opened", pg.inner_text("#model"))
    pg.goto(url + "setup"); pg.wait_for_selector(".radio >> nth=2")
    for n in (2, 1, 0):
        pg.locator(".radio").nth(n).get_by_text("REMOVE").click(); pg.click("text=SURE?"); pg.wait_for_function(f"document.querySelectorAll('.radio').length==={n}")
    pg.goto(url); print("with none left, opens at", pg.url.split("/")[-1]); pg.set_viewport_size({"width": 400, "height": 700}); pg.click("#add"); pg.screenshot(path=out + "/radios_phone.png")
    print("browser errors:", errs); b.close()
