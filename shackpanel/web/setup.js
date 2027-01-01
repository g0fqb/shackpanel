"use strict";
const $ = id => document.getElementById(id);
let info = null, old = null, named = false, cables = [];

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
  $("callform").hidden = !d.local;
  if (document.activeElement !== $("callsign") && !$("callsign").dataset.touched) $("callsign").value = d.callsign;
  if (!$("callnote").className.includes("bad")) $("callnote").textContent = d.callsign ? "Anyone else who tries a network radio while you have it is told it is in use by " + d.callsign + "."
    : "Please fill this in: it tells anyone else who tries a network radio that it is you using it.";
  $("list").replaceChildren(...d.radios.map(r => {
    const row = document.createElement("div"), text = document.createElement("div"); row.className = "radio";
    text.append(line("b", r.name), line("small", r.model + ", " + (r.club ? "club, " + r.club : r.host ? "network, " + r.host : "USB lead")));
    if (r.notes) text.firstChild.after(Object.assign(line("span", r.notes), { className: "notes" }));
    const ports = Object.entries(r.share || {}).map(([p, s]) => p + " " + s).join(", ");
    if (ports) text.append(line("small", "Other programs: " + ports));
    if (r.cable) text.append(line("small", "Sound to " + r.cable + ": " + r.cablestatus));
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
  const base = $("how").value === "club" ? "" : $("model").value + ($("how").value === "net" ? " network" : ""), taken = info.radios.map(r => r.name).filter(n => n !== old);
  let n = base; if (n) for (let i = 2; taken.includes(n); i++) n = base + " " + i;
  $("name").value = n;
}
function cableHelp() {
  const c = cables.find(c => c.ours === $("cable").value);
  $("cablehelp").textContent = c ? "In WSJT-X or JTDX, choose " + c.theirs + " as the sound input."
    : $("cable").value ? "This cable cannot be found on this computer at the moment."
    : cables.length ? "Lets WSJT-X, JTDX and similar programs hear this radio."
    : "This needs a virtual audio cable: the free " + (info.windows ? "VB-CABLE" : "BlackHole") + ". Install it, then open this again.";
}
async function listCables(r) {
  const fill = () => {
    const used = Object.fromEntries(info.radios.filter(x => x !== r && x.cable).map(x => [x.cable, x.name]));
    const now = $("cable").value || r?.cable || "", names = [...new Set([...cables.map(c => c.ours), ...(r?.cable ? [r.cable] : [])])];
    $("cable").replaceChildren(new Option("Off", ""), ...names.map(n => Object.assign(new Option(n + (used[n] ? " (used for " + used[n] + ")" : ""), n), { disabled: !!used[n] })));
    $("cable").value = now; cableHelp();
  };
  $("cable").replaceChildren(); fill();
  try { const got = await (await fetch("/api/cables")).json(); if (Array.isArray(got)) cables = got; } catch {}
  if ($("dlg").open && old === (r ? r.name : null)) { const off = $("cable").dataset.touched && !$("cable").value; fill(); if (off) { $("cable").value = ""; cableHelp(); } }
}
function rows() {
  const how = $("how").value;
  $("net").hidden = how !== "net"; $("clubrow").hidden = how !== "club"; $("modelrow").hidden = how === "club"; $("sound").hidden = how === "usb";
  $("name").placeholder = how === "club" ? "as the club calls it" : "";
}
function edit(r) {
  old = r ? r.name : null; named = !!r;
  $("title").textContent = r ? "Edit " + r.name : "Add a radio";
  $("model").replaceChildren(...info.models.map(m => new Option(m, m)));
  $("model").value = r ? r.model : info.models[0]; $("how").value = r?.club ? "club" : !r || r.host ? "net" : "usb"; $("club").value = r?.club || "";
  $("host").value = r?.host || ""; $("user").value = r?.user || ""; $("password").value = ""; $("name").value = r?.name || ""; $("notes").value = r?.notes || "";
  $("password").placeholder = r?.has_password ? "saved, leave empty to keep it" : "";
  const others = Object.fromEntries(info.radios.filter(x => x !== r).flatMap(x => Object.keys(x.share || {}).map(p => [p, x.name])));
  $("portlist").replaceChildren(...info.pairs.map(p => {
    const l = document.createElement("label"), c = Object.assign(document.createElement("input"), { type: "checkbox", value: p, checked: !!r?.share?.[p], disabled: !!others[p] });
    l.className = "tick"; l.append(c, " " + p + (others[p] ? " (used for " + others[p] + ")" : "")); return l;
  }));
  $("ports").hidden = !info.windows;
  $("porthelp").textContent = info.pairs.length ? "Tick one port for each program, then choose that port and this radio in WSJT-X, JTDX or your logger. They cannot transmit yet."
    : "This needs virtual COM ports, made with the free com0com program. ShackPorts can set them up.";
  rows(); say(""); suggest(); $("dlg").showModal();
  delete $("cable").dataset.touched; listCables(r);
}
async function submit(op) {
  const net = $("how").value === "net", radio = { model: $("model").value, name: $("name").value, notes: $("notes").value, share: [...$("portlist").querySelectorAll("input:checked")].map(c => c.value) };
  if (net) Object.assign(radio, { host: $("host").value, user: $("user").value, password: $("password").value, cable: $("cable").value });
  if ($("how").value === "club") Object.assign(radio, { club: $("club").value, cable: $("cable").value });
  for (const id of ["test", "save"]) $(id).disabled = true;
  say(op === "test" ? "Trying it. This can take up to half a minute..." : "Saving...");
  try {
    const d = await call({ op, old, radio });
    if (op === "test") say(d.result, "good"); else { show(d); $("dlg").close(); }
  } catch (e) { say(e.message, "bad"); }
  for (const id of ["test", "save"]) $(id).disabled = false;
}
$("callsign").oninput = () => $("callsign").dataset.touched = "1";
$("callform").onsubmit = async e => {
  e.preventDefault(); $("callnote").className = "dim";
  try { const d = await call({ op: "callsign", callsign: $("callsign").value }); delete $("callsign").dataset.touched; $("callsign").blur(); $("callsign").value = d.callsign; show(d); }
  catch (e) { $("callnote").className = "dim bad"; $("callnote").textContent = e.message; }
};
$("add").onclick = () => edit(null);
$("model").onchange = suggest;
$("cable").onchange = () => { $("cable").dataset.touched = "1"; cableHelp(); };
$("how").onchange = () => { rows(); suggest(); };
$("name").oninput = () => named = true;
$("test").onclick = () => submit("test");
$("cancel").onclick = () => $("dlg").close();
$("form").onsubmit = e => { e.preventDefault(); submit("save"); };
setInterval(async () => { if (info?.radios.some(r => r.cable || Object.keys(r.share || {}).length) && !$("dlg").open && ![...document.querySelectorAll(".radio button")].some(b => b.textContent === "SURE?")) try { show(await call()); } catch {} }, 4000);
call().then(show).catch(e => $("note").textContent = e.message);
