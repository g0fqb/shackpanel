"use strict";
const $ = id => document.getElementById(id);
let S = { online: false };
const COLD = JSON.stringify(S), STEPS = [1, 10, 100, 500, 1000, 5000, 9000, 12500];
let caps = null, ws = null, step = +localStorage.step || 100, locked = false, radio = localStorage.radio || "", touched = {}, sweep = null, live = false;

// ---------- link to the shack program
function connect() {
  const me = ws = new WebSocket((location.protocol === "https:" ? "wss://" : "ws://") + location.host + "/ws?radio=" + encodeURIComponent(radio));
  ws.binaryType = "arraybuffer";
  ws.onopen = () => { if (me !== ws) return; live = true; if (sound.on) send("audio", true); };
  ws.onclose = () => { if (me !== ws) return; live = false; paint(); setTimeout(connect, 1500); };
  ws.onmessage = e => {
    if (me !== ws) return;
    if (typeof e.data !== "string") {
      const v = new DataView(e.data);
      if (v.getUint8(0) === 2) sound.push(new Int16Array(e.data, 2));
      else if (v.getUint8(1) === 0) {
        sweep = { lo: v.getUint32(4, true), hi: v.getUint32(8, true), pts: new Uint8Array(e.data, 12) };
        waterfall(); drawScope();
      }
      return;
    }
    const d = JSON.parse(e.data);
    if (d.t === "hello") {
      if (caps && caps.version !== d.version) return location.reload();     // the shack program was updated
      caps = d; build();
    }
    else if (d.t === "memories") { banks = d.banks; showBanks(); }
    else if (d.t === "refused") { busy = false; toast(S.club && !S.online ? upper(d.why) : "Not done: " + d.why); paint(); }
    else if (d.t === "state") {
      for (const k in d) if (k !== "t" && !(performance.now() - (touched[k] || -1e9) < 600)) S[k] = d[k];
      if (d.club) busy = false;
      if (waiting && S.online) { mem("recall", { id: waiting }); waiting = null; }
      paint();
    }
  };
}
function choose(r) {
  if (r === caps?.model) return;
  radio = localStorage.radio = r; live = false; S = JSON.parse(COLD); touched = {}; sweep = waterfall.was = null; sound.r = sound.w; sound.playing = false;
  for (const id of ["scope", "fall"]) { const c = $(id); c.getContext("2d").clearRect(0, 0, c.width, c.height); }
  ws.close(); connect(); paint();
}
const send = (c, v) => { if (live && ws.readyState === 1) ws.send(JSON.stringify({ c, v })); };
function change(name, v) { S[name] = v; touched[name] = performance.now(); send(name, v); paint(); }

// ---------- tuning
function tuneTo(hz) {
  if (locked || !S.online || S.tx) return;
  hz = Math.round(hz);
  if (S.limits && !S.limits.some(([a, b]) => hz >= a && hz <= b)) return toast("The club radio may not be used there");
  if (caps.ranges.some(([a, b]) => hz >= a && hz <= b)) change("freq", hz);
}
const tuneBy = n => tuneTo((n > 0 ? Math.floor(S.freq / step) : Math.ceil(S.freq / step)) * step + n * step);

function wheel(el, fn) {
  let sum = 0;
  el.addEventListener("wheel", e => {
    e.preventDefault();
    sum -= e.deltaMode ? e.deltaY * 33 : e.deltaY;
    const n = Math.trunc(sum / 60);
    if (n) { sum -= n * 60; fn(n, e); }
  }, { passive: false });
}

const dial = $("dial");
let angle = 0;
function turn(n) { if (!n) return; angle += n * 7; dial.firstElementChild.style.setProperty("--a", angle + "deg"); tuneBy(n); }
wheel(dial, turn);
dial.addEventListener("pointerdown", e => {
  dial.setPointerCapture(e.pointerId);
  const r = dial.getBoundingClientRect(), at = e => Math.atan2(e.clientY - r.top - r.height / 2, e.clientX - r.left - r.width / 2) * 57.2958;
  let last = at(e), sum = 0;
  dial.onpointermove = e => {
    let a = at(e), d = a - last; last = a;
    sum += d > 180 ? d - 360 : d < -180 ? d + 360 : d;
    const n = Math.trunc(sum / 7); sum -= n * 7; turn(n);
  };
});
for (const t of ["pointerup", "pointercancel"]) dial.addEventListener(t, () => dial.onpointermove = null);
addEventListener("keydown", e => {
  if ($("dlg").open || e.target.matches("input") || e.target.classList.contains("knob") || e.ctrlKey || e.altKey || e.metaKey) return;
  const n = { ArrowUp: 1, ArrowRight: 1, ArrowDown: -1, ArrowLeft: -1, PageUp: 10, PageDown: -10 }[e.key];
  if (n) { e.preventDefault(); turn(n); }
});
$("up").onclick = () => turn(1); $("down").onclick = () => turn(-1);
$("ts").onclick = () => { step = STEPS[(STEPS.indexOf(step) + 1) % STEPS.length]; localStorage.step = step; paint(); };
$("lock").onclick = () => { locked = !locked; paint(); };
$("swap").onclick = () => send("swap"); $("equal").onclick = () => send("equal");
$("vfoa").onclick = () => send("vfo", "A"); $("vfob").onclick = () => send("vfo", "B");
$("entry").onclick = () => {
  const t = prompt("Frequency in MHz, for example 14.074"), f = parseFloat((t || "").replace(",", "."));
  if (f) tuneTo(f * 1e6);
};
for (const id of ["scope", "fall"]) {
  const c = $(id);
  c.addEventListener("click", e => {
    if (!sweep) return;
    const r = c.getBoundingClientRect(), hz = sweep.lo + (e.clientX - r.left) / r.width * (sweep.hi - sweep.lo);
    tuneTo(Math.round(hz / step) * step);
  });
  wheel(c, n => turn(n));
}

// The radio rounds some of these to its own steps (measured on both), so a wheel step must be at least one of them.
// ---------- knobs: name, label, lowest, highest, wheel step, resting place for a double click, how to show it
const pct = v => Math.round(v / 2.55) + "%", off = v => Math.round((v - 128) / 1.28);
const widthHz = i => S.mode?.mode === "AM" ? (i + 1) * 200 : i < 10 ? (i + 1) * 50 : (i - 4) * 100;
const vol = { value: +(localStorage.volume ?? 120) };
const KNOBS = [
  ["volume", "VOLUME", 0, 255, 6, null, pct], ["rfgain", "RF GAIN", 0, 255, 6, 255, pct], ["squelch", "SQL", 0, 255, 6, 0, pct],
  ["pbtin", "PBT IN", 0, 255, 6, 128, off], ["pbtout", "PBT OUT", 0, 255, 6, 128, off], ["width", "WIDTH", 0, 40, 1, null, v => widthHz(v) + " Hz"],
  ["nrlevel", "NR LEVEL", 0, 255, 16, null, v => v >> 4], ["nblevel", "NB LEVEL", 0, 255, 6, null, pct], ["notchpos", "NOTCH", 0, 255, 2, 128, off],
  ["ritfreq", "RIT", -9999, 9999, 10, 0, v => (v > 0 ? "+" : "") + v + " Hz"], ["digilevel", "DIGI-SEL", 0, 255, 23, 128, v => Math.round((v - 128) / 23.3)], ["cwpitch", "CW PITCH", 0, 255, 4, 128, v => Math.round((300 + v * 600 / 255) / 5) * 5 + " Hz"],
  ["speaker", "SHACK SPKR", 0, 255, 6, null, pct], ["ref", "SCOPE REF", -2000, 2000, 50, 0, v => v / 100 + " dB"],
].map(([k, label, lo, hi, inc, rest, show]) => {
  const el = document.createElement("div"); el.className = "knob"; el.tabIndex = 0; el.setAttribute("role", "slider"); el.setAttribute("aria-label", label);
  el.setAttribute("aria-valuemin", lo); el.setAttribute("aria-valuemax", hi);
  el.append(document.createElement("i"), Object.assign(document.createElement("span"), { textContent: label }), document.createElement("small"));
  const get = () => k === "volume" ? vol.value : S[k] ?? lo;
  const set = v => {
    v = Math.max(lo, Math.min(hi, Math.round(v)));
    if (k === "ref") v = Math.round(v / 50) * 50;
    if (k === "volume") { vol.value = localStorage.volume = v; sound.level(); paint(); }
    else if (S.online && !S.tx && v !== S[k]) change(k, v);
  };
  wheel(el, n => set(get() + n * inc));
  el.addEventListener("pointerdown", e => {
    el.setPointerCapture(e.pointerId);
    const y = e.clientY, v = get(), scale = k === "ritfreq" ? 5 : (hi - lo) / 170;
    el.onpointermove = e => { if (Math.abs(y - e.clientY) > 2) set(v + (y - e.clientY) * scale); };
  });
  for (const t of ["pointerup", "pointercancel"]) el.addEventListener(t, () => el.onpointermove = null);
  if (rest !== null) { el.title = "Double click to reset"; el.addEventListener("dblclick", () => set(rest)); }
  el.addEventListener("keydown", e => {
    const n = { ArrowUp: 1, ArrowRight: 1, ArrowDown: -1, ArrowLeft: -1 }[e.key];
    if (n) { e.preventDefault(); set(get() + n * inc); }
  });
  $("knobs").append(el);
  return () => {
    el.hidden = k !== "volume" && S[k] == null;
    el.firstElementChild.style.setProperty("--a", ((get() - lo) / (hi - lo) * 270 - 135) + "deg");
    el.setAttribute("aria-valuenow", get()); el.lastChild.textContent = show(get());
  };
});

// ---------- buttons on the screen
const next = (list, v) => list[(list.indexOf(v) + 1) % list.length];
const setMode = m => change("mode", { ...S.mode, ...m });
const onoff = (label, k) => [label, () => S[k] ? "ON" : "OFF", () => change(k, S[k] ? 0 : 1), () => S[k], k];
const SOFT = [
  ["MODE", () => S.mode?.mode, () => pick("Mode", caps.modes.map(m => [m, m]), S.mode.mode, m => setMode({ mode: m, data: ["LSB", "USB", "AM", "FM"].includes(m) ? S.mode.data : 0 }))],
  ["DATA", () => S.mode?.data ? "D" + S.mode.data : "OFF", () => setMode({ data: (S.mode.data + 1) % (caps.data + 1) }), () => S.mode?.data],
  ["FILTER", () => "FIL" + S.mode?.filter, () => setMode({ filter: next([1, 2, 3], S.mode.filter) })],
  ["AGC", () => ["", "FAST", "MID", "SLOW"][S.agc], () => change("agc", next([1, 2, 3], S.agc)), null, "agc"],
  ["P.AMP", () => ["OFF", caps?.preamp.length > 2 ? "1" : "ON", "2"][S.preamp], () => change("preamp", next(caps.preamp, S.preamp)), () => S.preamp, "preamp"],
  ["ATT", () => S.att ? S.att + "dB" : "OFF", () => change("att", next(caps.att, S.att)), () => S.att, "att"],
  onoff("NB", "nb"), onoff("NR", "nr"), onoff("AUTO NOTCH", "notch"), onoff("MAN NOTCH", "mnotch"),
  ["N WIDTH", () => ["WIDE", "MID", "NARROW"][S.notchwidth], () => change("notchwidth", (S.notchwidth + 1) % 3), null, "notchwidth"],
  ["PBT", () => S.pbtin === 128 && S.pbtout === 128 ? "CENTRE" : "CLEAR", () => { change("pbtin", 128); change("pbtout", 128); }, () => S.pbtin !== 128 || S.pbtout !== 128, "pbtin"],
  onoff("RIT", "rit"), onoff("IP+", "ipplus"), onoff("DIGI-SEL", "digisel"), onoff("AFC", "afc"),
  ["SCOPE", () => S.scopemode ? "FIXED" : "CENTRE", () => change("scopemode", S.scopemode ? 0 : 1), null, "scopemode"],
  ["SPAN", () => S.scopemode ? "EDGE " + S.edge : S.span ? "\u00b1" + S.span / 1000 + "k" : "-", () => S.scopemode ? change("edge", S.edge % 4 + 1) :
    pick("Span", caps.spans.map(v => ["\u00b1" + v / 1000 + " kHz", v]), S.span, v => change("span", v)), null, "span"],
  ["SPEED", () => ["FAST", "MID", "SLOW"][S.speed], () => change("speed", (S.speed + 1) % 3), null, "speed"],
];
for (const s of SOFT) {
  const b = document.createElement("button"); b.className = "key"; b.append(s[0], document.createElement("small"));
  b.onclick = () => { if (S.online && !S.tx && S.mode) s[2](); };
  s.el = b; $("soft").append(b);
}
function pick(title, options, current, done) {
  const box = $("picker"), close = () => { box.hidden = true; };
  const h = document.createElement("b"); h.textContent = title;
  const x = document.createElement("button"); x.className = "key"; x.textContent = "CLOSE"; x.onclick = close;
  box.replaceChildren(h, ...options.map(([t, v]) => {
    const b = document.createElement("button"); b.className = "key"; b.textContent = t; b.classList.toggle("on", v === current);
    b.onclick = () => { close(); done(v); }; return b;
  }), x);
  box.hidden = false;
}

// ---------- memory banks
let banks = [], bank = localStorage.bank, editing = false, waiting = null;
const mem = (op, more) => send("mem", { op, ...more });
const mhz = hz => (hz / 1e6).toFixed(hz % 100 ? 5 : hz % 1000 ? 4 : 3);
const radioFor = hz => [caps.model, ...Object.keys(caps.radios)].find(r => caps.radios[r].some(([a, b]) => hz >= a && hz <= b));
function recall(m) {
  const r = radioFor(m.freq);
  if (!r) return toast("Neither radio covers " + mhz(m.freq) + " MHz");
  if (S.tx || locked) return toast(locked ? "The dial is locked" : "The radio is transmitting");
  if (r === caps.model && S.online) mem("recall", { id: m.id });
  else { waiting = m.id; if (r !== caps.model) choose(r); }
}
function ask(title, { name = "", bankId = null, remove = null, restore = false }, done) {
  $("dlgtitle").textContent = title; $("dlgname").value = name;
  $("dlgbankrow").hidden = bankId === null;
  $("dlgbank").replaceChildren(...banks.map(b => new Option(b.name, b.id, false, b.id === bankId)));
  $("dlgdel").hidden = !remove; $("dlgnow").hidden = !restore; $("dlgrestore").checked = false;
  $("dlgnow").lastElementChild.textContent = S.online && S.freq ? "Replace with " + mhz(S.freq) + " " + dataTag(S.mode) : "";
  const d = $("dlg"); d.returnValue = "cancel"; d.showModal(); $("dlgname").select();
  d.onclose = () => {
    if (d.returnValue === "del") remove();
    else if (d.returnValue === "ok" && $("dlgname").value.trim()) done($("dlgname").value, $("dlgbank").value, $("dlgrestore").checked);
  };
}
$("dlgname").addEventListener("keydown", e => { if (e.key === "Enter") { e.preventDefault(); $("dlg").close("ok"); } });
$("store").onclick = () => { if (S.online) ask("Store " + mhz(S.freq) + " " + dataTag(S.mode), { name: mhz(S.freq) + " " + dataTag(S.mode), bankId: bank }, (name, b) => { bank = localStorage.bank = b; mem("add", { bank: b, name }); }); };
$("newbank").onclick = () => ask("New bank", {}, name => mem("addbank", { name }));
$("editmem").onclick = () => { editing = !editing; showBanks(); };
function showBanks() {
  if (!banks.some(b => b.id === bank)) bank = banks[0]?.id;
  $("editmem").classList.toggle("on", editing);
  $("banks").replaceChildren(...banks.map(b => {
    const el = document.createElement("button"); el.className = "key"; el.textContent = b.name; el.classList.toggle("on", b.id === bank);
    el.onclick = () => {
      if (editing && b.id === bank) ask("Bank", { name: b.name, remove: () => mem("delbank", { bank: b.id }) }, name => mem("renamebank", { bank: b.id, name }));
      else { bank = localStorage.bank = b.id; showBanks(); }
    };
    return el;
  }));
  const items = banks.find(b => b.id === bank)?.items || [];
  $("mems").replaceChildren(...items.map(m => {
    const el = document.createElement("button"); el.className = "key mem"; el.memory = m;
    el.append(Object.assign(document.createElement("b"), { textContent: m.name }), Object.assign(document.createElement("small"), { textContent: mhz(m.freq) + "  " + dataTag(m.mode) }));
    el.onclick = () => editing ? ask("Edit memory", { name: m.name, bankId: bank, restore: S.online, remove: () => mem("del", { id: m.id }) },
      (name, b, restore) => mem("edit", { id: m.id, name, bank: b, restore })) : recall(m);
    return el;
  }));
  if (!items.length) $("mems").textContent = "Nothing stored in this bank yet. Tune somewhere and press STORE.";
  else if (editing) $("mems").append(Object.assign(document.createElement("p"), { textContent: "Press a memory to change it, or the lit bank name to rename or delete the bank." }));
  markMems();
}
function markMems() {
  for (const el of $("mems").children) if (el.memory) el.classList.toggle("on", el.memory.freq === S.freq && el.memory.mode.mode === S.mode?.mode);
}
// ---------- broadcast stations listed as on the air now
const REGIONS = ["Europe", "Africa", "Americas", "Middle East", "Asia", "Oceania"];
let listed = null, fetching = false;
$("stregion").append(...REGIONS.map(r => new Option("Aimed at " + r, r)));
$("stregion").value = localStorage.stregion ?? "Europe"; $("stenglish").checked = localStorage.stenglish === "1"; $("stother").checked = localStorage.stother === "1";
const reach = hz => !!caps && caps.ranges.some(([a, b]) => hz >= a && hz <= b), allowed = hz => !S.limits || S.limits.some(([a, b]) => hz >= a && hz <= b);
async function getStations() {
  if (fetching || $("stbox").hidden) return;
  fetching = true; if (!listed) $("stnote").textContent = "Fetching the list...";
  try { const r = await fetch("/api/stations"); if (!r.ok) throw 0; listed = await r.json(); } catch { listed = listed || { problem: "Lost touch with the shack program" }; }
  fetching = false; showStations();
}
function showStations() {
  if ($("stbox").hidden || !listed) return;
  if (listed.problem) { $("stnote").textContent = listed.problem; $("stlist").replaceChildren(); return; }
  const other = $("stother").checked; $("stlaw").hidden = !other;
  const words = $("stfind").value.toLowerCase().split(/\s+/).filter(Boolean), region = $("stregion").value, english = $("stenglish").checked;
  const all = listed.stations.filter(s => reach(s.hz) && (other || !s.other)), may = all.filter(s => allowed(s.hz));
  const found = may.filter(s => (!region || s.regions.includes(region)) && (!english || s.lang.includes("English")) &&
    words.every(w => (s.hz / 1000 + " " + s.name + " " + s.lang + " " + s.home + " " + s.to.join(" ")).toLowerCase().includes(w)));
  $("stnote").textContent = all.length && !may.length ? "This club radio is kept to the amateur bands, so it cannot tune to broadcast stations. An administrator can change that on the club website: Radio settings, Listen anywhere."
    : found.length + (found.length === 1 ? " station" : " stations") + " at " + listed.time + " UTC" + (found.length > 300 ? ", showing the first 300" : "") + ". List updated " + (listed.changed || "recently") + (listed.old ? ", for last season: some will have moved" : "") + ".";
  $("stlist").replaceChildren(...found.slice(0, 300).map(s => {
    const b = document.createElement("button"), line = (tag, text) => Object.assign(document.createElement(tag), { textContent: text }); b.className = "key mem"; b.station = s;
    b.append(line("b", s.name), line("small", s.hz / 1000 + " kHz  " + s.mode + (s.lang ? "  " + s.lang : "") + (s.other ? "  OTHER" : "")),
      line("i", "From " + s.home + (s.to.length ? " to " + s.to.join(", ") : "") + (s.always ? ", all day" : ", until " + s.until) + (s.maybe ? ". Not always on" : "")));
    b.onclick = () => {
      if (!S.online) return toast("Connect to the radio first");
      if (S.tx || locked) return toast(locked ? "The dial is locked" : "The radio is transmitting");
      send("recall", { freq: s.hz, mode: { mode: s.mode, data: 0, filter: 1 } });
    };
    return b;
  }));
  markStations();
}
function markStations() {
  $("stations").hidden = !!caps && !caps.ranges.some(([a]) => a < 3e7);
  const here = !$("stbox").hidden && listed?.stations && S.online && S.freq ? listed.stations.filter(s => ($("stother").checked || !s.other) && Math.abs(s.hz - S.freq) < 1000) : [];
  $("sthere").textContent = here.length ? "Listed on " + here[0].hz / 1000 + " kHz now: " + here.slice(0, 3).map(s => s.name + (s.lang ? " (" + s.lang + ")" : "")).join(", ") + (here.length > 3 ? " and " + (here.length - 3) + " more" : "") : "";
  for (const el of $("stlist").children) el.classList.toggle("on", el.station.hz === S.freq);
}
$("stshow").onclick = () => { const on = $("stbox").hidden; $("stbox").hidden = !on; $("stshow").textContent = on ? "HIDE" : "SHOW WHAT IS ON NOW"; $("stshow").setAttribute("aria-expanded", on); markStations(); getStations(); };
$("stfind").oninput = showStations;
$("stregion").onchange = () => { localStorage.stregion = $("stregion").value; showStations(); };
$("stenglish").onchange = () => { localStorage.stenglish = $("stenglish").checked ? "1" : "0"; showStations(); };
$("stother").onchange = () => { localStorage.stother = $("stother").checked ? "1" : "0"; showStations(); };
setInterval(getStations, 60000);

function toast(t) { $("toast").textContent = t; $("toast").className = "show"; clearTimeout(toast.t); toast.t = setTimeout(() => $("toast").className = "", 3500); }

function build() {
  $("radios").replaceChildren(...(Object.keys(caps.radios).length > 1 ? Object.keys(caps.radios) : []).map(r => {
    const b = document.createElement("button"); b.className = "key"; b.textContent = r; b.title = caps.notes[r]; b.classList.toggle("on", r === caps.model); b.onclick = () => choose(r); return b;
  }));
  $("bands").replaceChildren(...caps.bands.map(([name, code, lo, hi]) => {
    const b = document.createElement("button"); b.className = "key"; b.textContent = name; b.onclick = () => { if (!locked) send("band", code); };
    b.range = [lo * 1e6, hi * 1e6]; return b;
  }));
  $("notes").textContent = [caps.model.includes(caps.kind) ? "" : caps.kind, caps.notes[caps.model]].filter(Boolean).join(", ");
  $("listen").hidden = caps.receivers < 2; $("swap").textContent = caps.receivers < 2 ? "SWAP A/B" : "MAIN/SUB";
  $("vfoa").hidden = $("vfob").hidden = !caps.ab; $("equal").textContent = caps.ab ? "A=B" : "SUB=MAIN";
}

// ---------- sound: a small elastic buffer, nudged so it never drifts dry or late
const sound = {
  on: false, ch: +(localStorage.ch || 0), ring: new Float32Array(1 << 16), w: 0, r: 0, playing: false,
  async toggle() {
    this.on = !this.on;
    if (this.on && !this.ctx) {
      this.ctx = new (window.AudioContext || window.webkitAudioContext)({ sampleRate: caps?.rate || 16000 });
      this.gain = this.ctx.createGain(); this.gain.connect(this.ctx.destination);
      this.node = this.ctx.createScriptProcessor(512, 1, 1); this.node.onaudioprocess = e => this.pull(e.outputBuffer.getChannelData(0));
      this.node.connect(this.gain); this.level();
    }
    if (this.on) await this.ctx.resume();
    this.r = this.w; this.playing = false;
    send("audio", this.on); paint();
  },
  level() { if (this.gain) this.gain.gain.value = (vol.value / 255) ** 2 * 4; },
  push(a) {
    for (let i = caps?.receivers > 1 ? this.ch : 0; i < a.length; i += 2) this.ring[this.w++ & 65535] = a[i] / 32768;
    if (this.w - this.r > 9600) this.r = this.w - 2400;           // far behind: jump to now
  },
  pull(out) {
    const have = this.w - this.r, want = 2400;                    // 150 ms
    if (!this.playing && have >= want) this.playing = true;
    if (have < out.length + 16) this.playing = false;
    if (!this.playing) { out.fill(0); return; }
    const rate = 1 + Math.max(-.004, Math.min(.004, (have - want) / want * .004));
    for (let i = 0; i < out.length; i++) {
      const n = Math.floor(this.r), f = this.r - n;
      out[i] = this.ring[n & 65535] * (1 - f) + this.ring[n + 1 & 65535] * f; this.r += rate;
    }
  },
};
$("sound").onclick = () => sound.toggle();
for (const b of $("listen").children) b.onclick = () => { sound.ch = localStorage.ch = +b.dataset.ch; paint(); };

// ---------- drawing
function fit(c) {
  const k = devicePixelRatio || 1, w = Math.round(c.clientWidth * k), h = Math.round(c.clientHeight * k);
  if (w && h && (c.width !== w || c.height !== h)) { c.width = w; c.height = h; }
  return [c.getContext("2d"), c.width, c.height, k];
}
const PAL = new Uint32Array(256);
for (let i = 0; i < 256; i++) {
  const t = Math.min(1, i / 160), c = (a, b) => Math.round(255 * Math.max(0, Math.min(1, (t - a) / (b - a))));
  PAL[i] = 0xff000000 | (t < .45 ? c(.05, .45) : 255 - c(.45, .7) + c(.85, 1)) << 16 | c(.3, .65) << 8 | c(.55, .8);
}
const strip = document.createElement("canvas");
function waterfall() {
  const [g, w, h, k] = fit($("fall")), n = sweep.pts.length, row = Math.max(1, Math.round(k)), was = waterfall.was;
  // Like the radio's own: the past stays put as you tune, so a signal draws a slanting line. Start afresh on a new span or band.
  const span = sweep.hi - sweep.lo;
  if (was && (was.hi - was.lo !== span || Math.abs(was.lo - sweep.lo) >= span)) { g.fillStyle = "#000"; g.fillRect(0, 0, w, h); }
  waterfall.was = sweep;
  g.globalCompositeOperation = "copy"; g.drawImage($("fall"), 0, row); g.globalCompositeOperation = "source-over";
  strip.width = n; strip.height = 1;
  const s = strip.getContext("2d"), im = s.createImageData(n, 1), px = new Uint32Array(im.data.buffer);
  for (let i = 0; i < n; i++) px[i] = PAL[sweep.pts[i]];
  s.putImageData(im, 0, 0); g.drawImage(strip, 0, 0, n, 1, 0, 0, w, row);
}
function drawScope() {
  const [g, w, h, k] = fit($("scope")), p = sweep.pts, n = p.length, y = v => h - Math.min(1, v / 160) * h * .95;
  g.fillStyle = "#020812"; g.fillRect(0, 0, w, h);
  g.strokeStyle = "#1b2b3a"; g.lineWidth = 1; g.beginPath();
  for (let i = 1; i < 10; i++) { g.moveTo(w * i / 10, 0); g.lineTo(w * i / 10, h); }
  for (let i = 1; i < 5; i++) { g.moveTo(0, h * i / 5); g.lineTo(w, h * i / 5); }
  g.stroke();
  g.beginPath(); g.moveTo(0, h);
  for (let i = 0; i < n; i++) g.lineTo(i / (n - 1) * w, y(p[i]));
  g.lineTo(w, h); g.fillStyle = "#2f8fd0"; g.fill();
  const x = (S.freq - sweep.lo) / (sweep.hi - sweep.lo) * w;
  g.fillStyle = S.tx ? "#ff4d42" : "#54d46a"; g.fillRect(x - k, 0, 2 * k, h);
  const f = hz => (hz / 1e6).toFixed(3);
  $("lo").textContent = f(sweep.lo); $("mid").textContent = f((sweep.lo + sweep.hi) / 2); $("hi").textContent = f(sweep.hi);
}
let shown = 0, peak = 0, peakAt = 0;
function drawMeter() {
  const v = S.online ? S.smeter || 0 : 0, now = performance.now();
  shown += (v - shown) * (v > shown ? .5 : .12);
  if (shown > peak || now - peakAt > 1200) { peak = shown; peakAt = now; }
  const [g, w, h, k] = fit($("meter")), X = v => 6 * k + v / 241 * (w - 14 * k), top = h * .42, bh = h * .24;
  g.clearRect(0, 0, w, h); g.font = `600 ${11 * k}px Segoe UI,Arial`; g.textAlign = "center";
  for (const [t, a] of [["1", 13], ["3", 40], ["5", 67], ["7", 93], ["9", 120], ["+20", 160], ["+40", 201], ["+60", 236]]) {
    g.fillStyle = a > 120 ? "#ff6a5f" : "#e6e7e8"; g.fillText(t, Math.min(X(a), w - 12 * k), top - 10 * k); g.fillRect(X(a), top - 6 * k, k, 4 * k);
  }
  g.fillStyle = "#1a2430"; g.fillRect(X(0), top, X(241) - X(0), bh);
  g.fillStyle = "#5cc8f5"; g.fillRect(X(0), top, X(Math.min(shown, 120)) - X(0), bh);
  if (shown > 120) { g.fillStyle = "#ff6a5f"; g.fillRect(X(120), top, X(shown) - X(120), bh); }
  g.fillStyle = "#fff"; g.fillRect(X(peak), top, 2 * k, bh);
  g.fillStyle = "#8d9196"; g.textAlign = "left";
  g.fillText(shown <= 120 ? "S" + Math.round(shown / 120 * 9) : "S9+" + Math.round((shown - 120) / 121 * 60) + " dB", X(0), top + bh + 18 * k);
  requestAnimationFrame(drawMeter);
}

// ---------- a club radio: log in, connect, disconnect
let busy = false;
const club = v => { busy = true; send("club", v); paint(); };
$("clubform").onsubmit = e => {
  e.preventDefault(); if (busy) return;
  const stage = S.club.stage;
  if (stage === "ready") return club({ op: "connect" });
  if (stage === "login") club({ op: "login", call: $("ccall").value, password: $("cpw").value });
  else if ($("cnew").value !== $("cagain").value) return toast("The two new passwords do not match");
  else club({ op: "password", old: $("cpw").value, new: $("cnew").value });
  for (const id of ["cpw", "cnew", "cagain"]) $(id).value = "";
};
$("on").onclick = () => { S.waking = true; send("power", 1); paint(); };
$("off").onclick = () => {
  const b = $("off"), say = t => b.textContent = t;
  clearTimeout(b.t);
  if (b.textContent.startsWith("SURE")) { send("power", 0); say("SWITCH RADIO OFF"); return; }
  say("SURE? PRESS AGAIN"); b.t = setTimeout(() => say("SWITCH RADIO OFF"), 4000);
};
$("leave").onclick = () => club({ op: "disconnect" });
$("logout").onclick = $("cout").onclick = () => club({ op: "logout" });
const upper = t => t.charAt(0).toUpperCase() + t.slice(1);
const hm = s => new Date(s * 1000).toLocaleTimeString([], { timeStyle: "short" });
let warned = 0;
setInterval(() => { if (S.club) paintClub(); }, 10000);          // the minutes left
function paintClub() {
  const c = S.club, ask = !!c && live && !S.online && c.stage !== "on";
  $("club").hidden = !c || !S.online; $("clubform").hidden = !ask;
  if (!c) return;
  const hz = S.freq || 0, seg = c.tx.find(([a, b]) => hz >= a && hz <= b);
  $("clubwho").textContent = c.call + (c.licence ? ", " + c.licence : "") + ": the radio is yours";
  $("rights").textContent = c.txwhy ? "Transmit: " + c.txwhy : seg ? "Transmit: your limit here is " + seg[2] + " W" : "Transmit: not allowed on this frequency";
  const n = c.next, left = n ? Math.max(0, Math.ceil((n.at - Date.now() / 1000) / 60)) : 999;
  $("nextup").hidden = left > 720; $("nextup").className = left <= 10 ? "soon" : "";
  if (n) $("nextup").textContent = "Booked by " + n.call + " from " + hm(n.at) + (left <= 10 ? ": " + left + " min left" : "");
  if (n && S.online && left <= 5 && warned !== n.at) { warned = n.at; toast(n.call + " has booked the radio from " + hm(n.at) + ". Your turn ends then"); }
  $("book").href = c.url; $("book").hidden = c.stage === "password";
  if (!ask) return;
  for (const l of $("clubform").querySelectorAll("label")) l.hidden = !l.dataset.for.split(" ").includes(c.stage);
  $("cpwlabel").textContent = c.stage === "password" ? "Present password" : "Password";
  $("cgo").textContent = busy ? "WAIT..." : { login: "LOG IN", password: "SAVE", ready: "CONNECT" }[c.stage]; $("cgo").disabled = busy;
  $("cout").hidden = c.stage === "login";
  $("why").textContent = c.note ? upper(c.note) + (c.since ? " since " + hm(c.since) : "") + (c.until ? " until " + hm(c.until) : "")
    : { login: "Log in to " + c.site, password: "Choose your own password", ready: c.call + ": ready to connect" }[c.stage];
}

// ---------- everything else on the panel
const freqEl = $("freq");
function showFreq(hz) {
  const t = String(hz).padStart(10, "0"), lead = t.search(/[1-9]/);
  if (!freqEl.children.length) for (let i = 0; i < 10; i++) {
    if (i === 4 || i === 7) freqEl.append(".");
    const s = document.createElement("span"); freqEl.append(s);
    wheel(s, n => tuneTo(S.freq + n * 10 ** (9 - i)));
  }
  [...freqEl.children].forEach((s, i) => { if (s.textContent !== t[i]) s.textContent = t[i]; s.className = i < lead ? "z" : ""; s.style.display = i < 4 && i < lead ? "none" : ""; });
}
const dataTag = m => m ? m.mode + (m.data ? "-D" + m.data : "") : "---";
function paint() {
  const ok = live && S.online;
  $("rig").classList.toggle("off", !ok);
  $("why").textContent = !live ? "Lost touch with the shack program. Trying again." : S.waking ? "Switching the radio on. This can take half a minute." : S.asleep ? "The radio is switched off" + (S.problem ? ", or not answering" : " (standby)") : S.problem ? "Radio not connected: " + S.problem : "Connecting to the radio";
  $("on").hidden = !live || S.online || !S.asleep || !!S.waking; $("off").hidden = !ok || !caps.canoff; $("off").disabled = !!S.tx;
  paintClub();
  $("model").textContent = caps?.model || S.model || "\u00a0";
  $("lamp").className = !ok ? "" : S.tx ? "tx" : "on";
  $("status").textContent = !ok ? "Not connected" : S.tx ? "Transmitting" : !S.scope ? "Receiving. For a waterfall set the radio's CI-V USB Baud Rate to Auto" : S.sweeping === false ? "Receiving, but the radio is sending no waterfall" : sound.on && !S.audio ? "No sound: " + S.audioproblem : "Receiving";
  $("sound").textContent = sound.on ? "SOUND ON" : "SOUND OFF"; $("sound").classList.toggle("on", sound.on);
  $("tx").textContent = S.tx ? "TX" : "RX"; $("tx").classList.toggle("tx", !!S.tx);
  $("modetag").textContent = dataTag(S.mode); $("filtag").textContent = "FIL" + (S.mode?.filter ?? "-");
  $("tstag").textContent = "TS " + (step < 1000 ? step + " Hz" : step / 1000 + " kHz");
  $("lock").classList.toggle("on", locked);
  if (S.freq) { showFreq(S.freq); document.title = (S.freq / 1e6).toFixed(3) + " " + dataTag(S.mode) + " " + caps.model + " ShackPanel"; }
  const v = S.vfo, [first, other] = !caps?.ab ? ["MAIN", "SUB"] : v ? ["VFO " + v, "VFO " + (v === "A" ? "B" : "A")] : ["VFO IN USE", "OTHER VFO"];
  $("vfotag").textContent = S.freq ? first : ""; $("vfoa").classList.toggle("on", v === "A"); $("vfob").classList.toggle("on", v === "B");
  $("sub").firstChild.textContent = S.subfreq ? other : ""; $("sub").lastChild.textContent = S.subfreq ? (S.subfreq / 1e6).toFixed(5) + "  " + dataTag(S.submode) : "";
  for (const s of SOFT) { s.el.hidden = !!s[4] && S[s[4]] == null; s.el.lastChild.textContent = S.mode ? s[1]() ?? "" : ""; s.el.classList.toggle("on", !!(s[3] && s[3]())); }
  for (const b of $("bands").children) b.hidden = !!S.limits && !S.limits.some(([lo, hi]) => lo < b.range[1] && hi > b.range[0]);
  for (const b of $("bands").children) b.classList.toggle("on", S.freq >= b.range[0] && S.freq < b.range[1]);
  for (const b of $("listen").children) b.classList.toggle("on", sound.ch === +b.dataset.ch);
  for (const show of KNOBS) show();
  markMems(); markStations();
  const fence = JSON.stringify([S.limits, caps?.model]); if (fence !== paint.fence) { paint.fence = fence; showStations(); }
}
document.addEventListener("click", e => { if (!$("picker").contains(e.target) && !$("soft").contains(e.target)) $("picker").hidden = true; });
paint(); connect(); requestAnimationFrame(drawMeter);
