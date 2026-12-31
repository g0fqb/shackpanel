"""Hidden-browser check of memories and the extra controls, against --demo. URL OUTDIR"""
import sys, time
from playwright.sync_api import sync_playwright
with sync_playwright() as p:
    b = p.chromium.launch(channel="msedge"); pg = b.new_page(viewport={"width": 1400, "height": 980}); e = []
    pg.set_default_timeout(6000); pg.on("pageerror", lambda x: e.append(str(x))); pg.on("console", lambda m: e.append(m.text) if m.type == "error" else None)
    pg.goto(sys.argv[1]); pg.wait_for_selector("#rig:not(.off)"); S = lambda k: pg.evaluate(f"S[{k!r}]"); nap = lambda: time.sleep(.5)
    def store(name): pg.click("#store"); pg.fill("#dlgname", name); pg.click("#dlg >> text=SAVE"); nap()
    store("FreeDV 20m"); pg.click("#bands >> text='7'"); nap(); nap(); store("40m evening")
    pg.click("#newbank"); pg.fill("#dlgname", "VHF"); pg.keyboard.press("Enter"); nap(); pg.click("#banks >> text=VHF")
    pg.click("#radios >> text=IC-9700"); pg.wait_for_selector("#rig:not(.off)"); nap(); store("2m calling")
    print("banks", pg.evaluate("banks.map(b=>[b.name,b.items.map(m=>m.name+' '+m.freq)])"))
    pg.screenshot(path=sys.argv[2] + "/m97.png")
    pg.click("#banks >> text=General"); pg.click("#mems >> text=FreeDV 20m"); pg.wait_for_function("S.model==='IC-7610' && S.freq===14236000 && S.online"); print("recall across radios ok")
    pg.click("#mems >> text=40m evening"); pg.wait_for_function("S.freq===7133840"); print("recall ok", S("mode"))
    pg.click("#soft >> text=MODE"); nap(); pg.screenshot(path=sys.argv[2] + "/pick.png"); pg.click("#picker >> text='CW'"); nap(); print("mode", S("mode"))
    pg.locator("[aria-label='PBT IN']").hover(); pg.mouse.wheel(0, 300); nap(); print("pbt", S("pbtin")); pg.click("#soft >> text=PBT"); nap(); print("cleared", S("pbtin"))
    pg.click("#soft >> text=MAN NOTCH"); pg.locator("[aria-label='RIT']").hover(); pg.mouse.wheel(0, -180); nap(); print("notch", S("mnotch"), "rit", S("ritfreq"))
    pg.click("#editmem"); pg.click("#mems >> text=40m evening"); pg.click("#dlgdel"); nap(); print("left", pg.evaluate("banks[0].items.map(m=>m.name)")); pg.click("#editmem")
    pg.screenshot(path=sys.argv[2] + "/m76.png"); pg.set_viewport_size({"width": 400, "height": 860}); nap(); pg.screenshot(path=sys.argv[2] + "/mphone.png", full_page=True)
    print("hidden on 7610:", pg.evaluate("[...document.querySelectorAll('#soft [hidden]')].map(x=>x.firstChild.data)"), "errors", e); b.close()
