"use strict";
const $ = id => document.getElementById(id);
let info = null, old = null;

async function call(body) {
  let r;
  try { r = await fetch("/api/admin", body && { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) }); }
  catch { throw Error("The website is not answering"); }
  if (r.status === 401 || r.status === 403) { location.href = "/"; throw Error("Please log in again"); }
  const d = await r.json().catch(() => ({ error: "The website had a problem (" + r.status + ")" }));
  if (d.error) throw Error(d.error);
  return d;
}
const make = (tag, text, cls = "") => Object.assign(document.createElement(tag), { textContent: text, className: cls });
const button = (text, fn) => Object.assign(make("button", text), { onclick: fn });
function sure(text, body) {
  const b = button(text, async () => {
    if (b.textContent === text) { b.textContent = "SURE?"; setTimeout(() => b.textContent = text, 4000); return; }
    try { show(await call(body)); } catch (e) { $("note").textContent = e.message; }
  });
  return b;
}
const when = s => new Date(s * 1000).toLocaleString([], { dateStyle: "short", timeStyle: "short" });
function ticks(box, chosen) {
  $(box).replaceChildren(...info.bands.map(b => {
    const l = make("label", "", "tick"); l.append(Object.assign(document.createElement("input"), { type: "checkbox", value: b, checked: chosen.includes(b) }), " " + b); return l;
  }));
}
const ticked = box => [...$(box).querySelectorAll("input:checked")].map(c => c.value);

function show(d) {
  info = d; const r = d.radio;
  $("note").textContent = d.members.length ? "" : "No members yet.";
  const text = make("div", "");
  text.append(make("b", !r ? "The radio is not set up yet" : d.lent ? "In use by " + d.lent.call + " since " + when(d.lent.since) : "The radio is free"),
    make("small", r ? r.name + ", " + r.model + ", bands " + r.bands.join(", ") + " MHz" + (r.anywhere ? ", listening anywhere" : "") : "Press Radio settings to begin."));
  $("now").replaceChildren(text, ...(d.lent ? [sure("END THEIR TURN", { op: "end" })] : []), button("RADIO SETTINGS", radio));
  $("rule").value = d.rule;
  if (d.password) {
    $("newpass").hidden = false;
    $("newpass").replaceChildren(make("div", "Temporary password for " + d.for + ":"), make("code", d.password), make("div", "Pass it on now, it is not shown again. It works for 7 days. They choose their own when they first log in.", "dim"));
  }
  $("list").replaceChildren(...d.members.map(m => {
    const row = make("div", "", "radio" + (m.active ? "" : " gone")), text = make("div", "");
    text.append(make("b", m.call + (m.name ? "  " + m.name : "")), make("small", [m.licence, ...(m.under18 ? ["under 18"] : []), ...(m.role === "admin" ? ["administrator"] : []), ...(m.bands && m.licence !== d.listen ? ["transmit on " + (m.bands.join(", ") || "no") + " MHz only"] : []),
      ...(m.active ? [] : ["switched off"]), ...(m.must_change ? [m.expires * 1000 < Date.now() ? "temporary password has expired" : "temporary password until " + when(m.expires)] : [])].join(", ")));
    row.append(text, button("EDIT", () => edit(m)), sure("NEW PASSWORD", { op: "password", old: m.call }), sure("REMOVE", { op: "remove", old: m.call }));
    return row;
  }));
  $("log").replaceChildren(...d.log.map(e => make("div", when(e.at) + "  " + e.who + " " + e.what)));
}
function listening() {
  const on = $("licence").value === info.listen;
  $("calllabel").textContent = on ? "Username, 3 to 16 letters and numbers" : "Callsign"; $("listennote").hidden = !on; $("txbands").hidden = on;
}
function edit(m) {
  old = m ? m.call : null;
  $("title").textContent = m ? "Edit " + m.call : "Add a member";
  $("licence").replaceChildren(...info.licences.map(l => new Option(l, l)));
  $("call").value = m?.call || ""; $("name").value = m?.name || ""; $("licence").value = m?.licence || "Foundation"; $("role").value = m?.role || "member";
  $("active").checked = m ? m.active : true; $("under18").checked = !!m?.under18; listening(); $("all").checked = !m?.bands;
  ticks("bandlist", m?.bands || []);
  $("bandlist").hidden = $("all").checked; $("result").textContent = ""; $("dlg").showModal();
}
function radio() {
  const r = info.radio;
  $("rmodel").replaceChildren(...info.models.map(m => new Option(m, m)));
  $("rname").value = r?.name || "Club radio"; $("rmodel").value = r?.model || "IC-7300MK2"; $("rhost").value = r?.host || ""; $("rport").value = r?.port || 50001;
  $("ruser").value = r?.user || ""; $("rpass").value = ""; $("rpass").placeholder = r?.has_password ? "saved, leave empty to keep it" : ""; $("ridle").value = r?.idle ?? 60;
  $("ranywhere").checked = !!r?.anywhere; $("ranywhere").onchange = () => $("rbandslabel").textContent = $("ranywhere").checked ? "Bands members may transmit on (MHz)" : "Bands it may be tuned to (MHz)"; $("ranywhere").onchange();
  ticks("rbands", r?.bands || ["14", "21", "28"]); $("rresult").textContent = ""; $("rdlg").showModal();
}
async function send(e, body, dialog, key, result) {
  e.preventDefault(); $(key).disabled = true;
  try { show(await call(body)); $(dialog).close(); } catch (e) { $(result).textContent = e.message; }
  $(key).disabled = false;
}
$("licence").onchange = listening;
$("all").onchange = () => $("bandlist").hidden = $("all").checked;
$("add").onclick = () => edit(null);
$("cancel").onclick = () => $("dlg").close(); $("rcancel").onclick = () => $("rdlg").close();
$("rule").onchange = async () => { try { show(await call({ op: "rule", rule: $("rule").value })); } catch (e) { $("note").textContent = e.message; } };
$("form").onsubmit = e => send(e, { op: "save", old, member: { call: $("call").value, name: $("name").value, licence: $("licence").value, role: $("role").value, active: $("active").checked, under18: $("under18").checked,
  bands: $("all").checked ? null : ticked("bandlist") } }, "dlg", "save", "result");
$("rform").onsubmit = e => send(e, { op: "radio", radio: { name: $("rname").value, model: $("rmodel").value, host: $("rhost").value, port: $("rport").value, user: $("ruser").value,
  password: $("rpass").value, bands: ticked("rbands"), anywhere: $("ranywhere").checked, idle: $("ridle").value } }, "rdlg", "rsave", "rresult");
setInterval(async () => { if (info && !document.querySelector("dialog[open]") && ![...document.querySelectorAll("button")].some(b => b.textContent === "SURE?")) try { show(await call()); } catch {} }, 10000);
call().then(show).catch(e => $("note").textContent = e.message);
