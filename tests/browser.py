"""Drives the panel in Edge (hidden). browser.py URL OUTDIR [--readonly]"""
import sys, time
from playwright.sync_api import sync_playwright
url, out, ro = sys.argv[1], sys.argv[2], "--readonly" in sys.argv
with sync_playwright() as p:
    b = p.chromium.launch(channel="msedge", args=["--autoplay-policy=no-user-gesture-required", "--mute-audio"])
    pg = b.new_page(viewport={"width": 1400, "height": 760}); errs = []
    pg.on("console", lambda m: errs.append(m.text) if m.type in ("error", "warning") else None); pg.on("pageerror", lambda e: errs.append(str(e)))
    pg.goto(url); pg.wait_for_selector("#rig:not(.off)", timeout=10000)
    S = lambda k: pg.evaluate(f"S[{k!r}]")
    if ro:
        pg.click("#sound"); time.sleep(6)
        print("sound", pg.evaluate("({on:sound.on,got:sound.w,held:sound.w-sound.r,playing:sound.playing,peak:Math.max(...sound.ring.map(Math.abs))})"), S("audio"), S("audioproblem"))
        print({k: S(k) for k in ("freq", "mode", "span", "smeter", "subfreq", "tx", "scope")})
    else:
        f = S("freq"); pg.focus("#dial"); pg.keyboard.press("ArrowUp"); time.sleep(1); print("dial +1", S("freq") - f)
        pg.mouse.move(*[pg.locator("#dial").bounding_box()[k] + 100 for k in "xy"]); pg.mouse.wheel(0, 300); time.sleep(1); print("wheel", S("freq"))
        bx = pg.locator("#fall").bounding_box(); pg.mouse.click(bx["x"] + bx["width"] * .75, bx["y"] + 20); time.sleep(1); print("click waterfall", S("freq"))
        pg.click("text=/^NR(ON|OFF)$/"); time.sleep(1); print("nr", S("nr"))
        pg.click("text=/^SPAN/"); time.sleep(1); print("span", S("span"))
        pg.click("#lock"); f = S("freq"); pg.click("#up"); time.sleep(.5); print("locked, moved", S("freq") - f); pg.click("#lock")
        pg.click("#bands >> text='7'"); time.sleep(1.5); print("band 7", S("freq"), S("mode"))
        time.sleep(3)
    pg.screenshot(path=out + "/wide.png")
    pg.set_viewport_size({"width": 400, "height": 860}); time.sleep(1); pg.screenshot(path=out + "/phone.png", full_page=True)
    print("browser errors:", errs); b.close()
