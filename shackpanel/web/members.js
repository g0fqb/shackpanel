"use strict";
const $ = id => document.getElementById(id);
let info = null, old = null;
const MAY = { listen: "listens", operate: "operates", admin: "administrator" };

async function call(body) {
  let r;
  try { r = await fetch("/api/members", body && { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) }); }
  catch { throw Error("ShackPanel is not answering. Is it still running?"); }
  if (r.status === 401 || r.status === 403) { location.href = "/"; throw Error("Please log in again"); }
  const d = await r.json().catch(() => ({ error: "ShackPanel had a problem (" + r.status + ")" }));
  if (d.error) throw Error(d.error);
  return d;
}
const make = (tag, text, cls = "") => Object.assign(document.createElement(tag), { textContent: text, className: cls });
const button = (text, fn) => Object.assign(make("button", text, "key"), { onclick: fn });
function sure(text, fn) {
  const b = button(text, async () => {
    if (b.textContent === text) { b.textContent = "SURE?"; setTimeout(() => b.textContent = text, 4000); return; }
    try { show(await call(fn())); } catch (e) { $("note").textContent = e.message; }
  });
  return b;
}
function show(d) {
  info = d;
  $("note").textContent = !d.ready ? "Set the shack password first: double-click ShackPanel password, then start ShackPanel again."
    : d.members.length ? d.members.length + (d.members.length === 1 ? " member" : " members") + ". The shack password still works, as an administrator, with the callsign left empty."
    : "No members yet. Until you add one, everybody uses the one shack password.";
  $("add").hidden = !d.ready; $("rule").value = d.rule; $("rule").disabled = !d.ready;
  $("newpass").hidden = !d.password;
  if (d.password) $("newpass").replaceChildren(make("div", "Temporary password for " + d.for + ":"), make("code", d.password), make("div", "Pass it on now, it is not shown again. They choose their own when they first log in.", "dim"));
  $("list").replaceChildren(...d.members.map(m => {
    const row = make("div", "", "radio" + (m.active ? "" : " gone")), text = make("div", "");
    text.append(make("b", m.call + (m.name ? "  " + m.name : "")), make("small", [m.licence, MAY[m.role], m.bands ? (m.bands.join(", ") || "no") + " MHz" : "all bands",
      ...(m.active ? [] : ["switched off"]), ...(m.must_change ? ["has not chosen a password yet"] : []), ...(m.here ? ["here now"] : [])].join(", ")));
    row.append(text, button("EDIT", () => edit(m)), sure("NEW PASSWORD", () => ({ op: "password", old: m.call })), sure("REMOVE", () => ({ op: "remove", old: m.call })));
    return row;
  }));
  $("log").replaceChildren(...d.log.map(e => make("div", new Date(e.at * 1000).toLocaleString() + "  " + e.who + " " + e.what)));
}
function edit(m) {
  old = m ? m.call : null;
  $("title").textContent = m ? "Edit " + m.call : "Add a member";
  $("licence").replaceChildren(...info.licences.map(l => new Option(l, l)));
  $("call").value = m?.call || ""; $("name").value = m?.name || ""; $("licence").value = m?.licence || "Foundation"; $("role").value = m?.role || "listen";
  $("active").checked = m ? m.active : true; $("all").checked = !m?.bands;
  $("bandlist").replaceChildren(...info.bands.map(b => {
    const l = make("label", "", "tick"); l.append(Object.assign(document.createElement("input"), { type: "checkbox", value: b, checked: !!m?.bands?.includes(b) }), " " + b); return l;
  }));
  $("bandlist").hidden = $("all").checked; $("result").textContent = ""; $("dlg").showModal();
}
$("all").onchange = () => $("bandlist").hidden = $("all").checked;
$("add").onclick = () => edit(null);
$("cancel").onclick = () => $("dlg").close();
$("rule").onchange = async () => { try { show(await call({ op: "rule", rule: $("rule").value })); } catch (e) { $("note").textContent = e.message; } };
$("form").onsubmit = async e => {
  e.preventDefault(); $("save").disabled = true;
  try {
    show(await call({ op: "save", old, member: { call: $("call").value, name: $("name").value, licence: $("licence").value, role: $("role").value, active: $("active").checked,
      bands: $("all").checked ? null : [...$("bandlist").querySelectorAll("input:checked")].map(c => c.value) } }));
    $("dlg").close();
  } catch (e) { $("result").textContent = e.message; $("result").className = "bad"; }
  $("save").disabled = false;
};
call().then(show).catch(e => $("note").textContent = e.message);
