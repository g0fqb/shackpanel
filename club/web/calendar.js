"use strict";
const $ = id => document.getElementById(id), HALF = 1800;
let info = null, day = midnight(new Date()), job = null;

function midnight(d) { return new Date(d.getFullYear(), d.getMonth(), d.getDate()); }
const moved = n => new Date(day.getFullYear(), day.getMonth(), day.getDate() + n);
const make = (tag, text, cls = "") => Object.assign(document.createElement(tag), { textContent: text, className: cls });
const button = (text, fn, cls = "") => Object.assign(make("button", text, cls), { onclick: fn });
const clock = s => new Date(s * 1000).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
const date = s => new Date(s * 1000).toLocaleDateString([], { weekday: "long", day: "numeric", month: "long" });
async function call(body) {
  let r;
  try { r = await fetch("/api/calendar", body && { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) }); }
  catch { throw Error("The website is not answering"); }
  if (r.status === 401) { location.href = "/"; throw Error("Please log in again"); }
  const d = await r.json().catch(() => ({ error: "The website had a problem (" + r.status + ")" }));
  if (d.error) throw Error(d.error.charAt(0).toUpperCase() + d.error.slice(1));
  return d;
}
function ask(title, text, key, body, lengths) {
  job = body; $("title").textContent = title; $("text").textContent = text; $("go").textContent = key; $("lenbox").hidden = !lengths; $("length").value = HALF; $("result").textContent = ""; $("dlg").showModal();
}
const cancel = b => ask(b.call === info.me ? "Cancel your booking?" : "Cancel " + b.call + "'s booking?", date(b.start) + ", " + clock(b.start) + " to " + clock(b.end), "CANCEL IT", { op: "cancel", id: b.id });

function show(d) {
  if (d) info = d;
  const now = info.now, on = info.bookings.find(b => b.start <= now && now < b.end), text = make("div", "");
  text.append(make("b", info.lent ? info.lent === info.me ? "You have the radio" : "In use by " + info.lent : on ? "Booked by " + (on.call === info.me ? "you" : on.call) + " until " + clock(on.end) : "The radio is free now"),
    make("small", "To use it, open ShackPanel on your computer and connect."));
  $("now").replaceChildren(text);
  const mine = info.bookings.filter(b => b.call === info.me);
  $("minebox").hidden = !mine.length;
  $("mine").replaceChildren(...mine.map(b => { const row = make("div", "", "radio"); row.append(make("div", date(b.start) + ", " + clock(b.start) + " to " + clock(b.end)), button("CANCEL", () => cancel(b))); return row; }));
  $("day").textContent = day.toLocaleDateString([], { weekday: "long", day: "numeric", month: "long" });
  $("prev").disabled = day <= midnight(new Date()); $("today").disabled = +day === +midnight(new Date());
  $("date").value = [day.getFullYear(), day.getMonth() + 1, day.getDate()].map(n => String(n).padStart(2, "0")).join("-");
  const cells = [];
  for (let t = day / 1000, end = moved(1) / 1000; t < end; t += HALF) {          // 46 or 50 of them when the clocks change
    if (t + HALF <= now) continue;
    const b = info.bookings.find(b => b.start <= t && t < b.end), own = b && b.call === info.me, c = make("button", "", b ? own ? "mine" : "taken" : "");
    c.append(make("b", clock(t)), make("span", b ? own ? "You" : b.call : "Free"));
    if (!b) c.onclick = () => ask("Book the radio", date(t) + ", from " + clock(t), "BOOK IT", { op: "book", start: t }, true);
    else if (own || info.admin) c.onclick = () => cancel(b);
    else c.disabled = true;
    if (!b && !info.me) c.disabled = true;
    cells.push(c);
  }
  $("grid").replaceChildren(...cells);
}
const go = d => { day = d < midnight(new Date()) ? midnight(new Date()) : d; show(); };
$("prev").onclick = () => go(moved(-1)); $("next").onclick = () => go(moved(1)); $("today").onclick = () => go(midnight(new Date()));
$("date").onchange = () => { const [y, m, d] = $("date").value.split("-").map(Number); if (y > 2000) go(new Date(y, m - 1, d)); };
$("back").onclick = () => $("dlg").close();
$("form").onsubmit = async e => {
  e.preventDefault(); $("go").disabled = true;
  try { show(await call(job.op === "book" ? { ...job, length: +$("length").value } : job)); $("dlg").close(); } catch (e) { $("result").textContent = e.message; }
  $("go").disabled = false;
};
const refresh = async () => { if ($("dlg").open) return; try { const d = await call(); $("note").textContent = ""; if (!$("dlg").open) show(d); } catch (e) { $("note").textContent = e.message; } };
setInterval(() => { if (!document.hidden) refresh(); }, 15000);
document.addEventListener("visibilitychange", () => { if (!document.hidden) refresh(); });
refresh();
