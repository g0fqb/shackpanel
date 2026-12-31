"use strict";
const $ = id => document.getElementById(id);
let info = null, old = null, named = false;

async function call(body) {
  let r;
  try { r = await fetch("/api/radios", body && { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) }); }
  catch { throw Error("ShackPanel is not answering. Is its window still open?"); }
  if (r.status === 401) { location.href = "/"; throw Error("Please log in again"); }
  const d = await r.json().catch(() => ({ error: "ShackPanel had a problem (" + r.status + ")" }));
  if (d.error) throw Error(d.error);
  return d;
}
const button = (text, fn, cls = "key") => Object.assign(document.createElement("button"), { textContent: text, className: cls, onclick: fn });
const line = (tag, text) => Object.assign(document.createElement(tag), { textContent: text });

function show(d) {
  info = d;
  $("back").hidden = !d.radios.length; $("add").hidden = !d.local;
  $("note").textContent = !d.local ? "To change these, open this page on the computer that runs ShackPanel."
    : d.radios.length ? "Changes take effect as soon as you save them." : "No radios yet. Press Add a radio to begin.";
  $("list").replaceChildren(...d.radios.map(r => {
    const row = document.createElement("div"), text = document.createElement("div"); row.className = "radio";
    text.append(line("b", r.name), line("small", r.model + ", " + (r.host ? "network, " + r.host : "USB lead")));
    row.append(text, button("OPEN", () => { localStorage.radio = r.name; location.href = "/"; }));
    if (d.local) {
      row.append(button("EDIT", () => edit(r)));
      const del = button("REMOVE", async () => {
        if (del.textContent === "REMOVE") { del.textContent = "SURE?"; setTimeout(() => del.textContent = "REMOVE", 4000); return; }
        try { show(await call({ op: "remove", old: r.name })); } catch (e) { $("note").textContent = e.message; }
      });
      row.append(del);
    }
    return row;
  }));
}
function say(text, kind = "") { $("result").textContent = text; $("result").className = kind; }
function suggest() {
  if (named) return;
  const base = $("model").value + ($("how").value === "net" ? " network" : ""), taken = info.radios.map(r => r.name).filter(n => n !== old);
  let n = base; for (let i = 2; taken.includes(n); i++) n = base + " " + i;
  $("name").value = n;
}
function edit(r) {
  old = r ? r.name : null; named = !!r;
  $("title").textContent = r ? "Edit " + r.name : "Add a radio";
  $("model").replaceChildren(...info.models.map(m => new Option(m, m)));
  $("model").value = r ? r.model : info.models[0]; $("how").value = !r || r.host ? "net" : "usb";
  $("host").value = r?.host || ""; $("user").value = r?.user || ""; $("password").value = ""; $("name").value = r?.name || "";
  $("password").placeholder = r?.has_password ? "saved, leave empty to keep it" : "";
  $("net").hidden = $("how").value !== "net"; say(""); suggest(); $("dlg").showModal();
}
async function submit(op) {
  const net = $("how").value === "net", radio = { model: $("model").value, name: $("name").value };
  if (net) Object.assign(radio, { host: $("host").value, user: $("user").value, password: $("password").value });
  for (const id of ["test", "save"]) $(id).disabled = true;
  say(op === "test" ? "Trying it. This can take up to half a minute..." : "Saving...");
  try {
    const d = await call({ op, old, radio });
    if (op === "test") say(d.result, "good"); else { show(d); $("dlg").close(); }
  } catch (e) { say(e.message, "bad"); }
  for (const id of ["test", "save"]) $(id).disabled = false;
}
$("add").onclick = () => edit(null);
$("model").onchange = suggest;
$("how").onchange = () => { $("net").hidden = $("how").value !== "net"; suggest(); };
$("name").oninput = () => named = true;
$("test").onclick = () => submit("test");
$("cancel").onclick = () => $("dlg").close();
$("form").onsubmit = e => { e.preventDefault(); submit("save"); };
call().then(show).catch(e => $("note").textContent = e.message);
