/* TOTEM configurator front end. Talks to the HTTP API in ../SPEC.md. */
"use strict";

/* ---------- small helpers ---------- */

const $ = (id) => document.getElementById(id);
const clone = (v) => JSON.parse(JSON.stringify(v));
const same = (a, b) => canonical(a) === canonical(b);
function canonical(v) {
  return JSON.stringify(v, (_, o) =>
    o && typeof o === "object" && !Array.isArray(o)
      ? Object.fromEntries(Object.keys(o).sort().map((k) => [k, o[k]]))
      : o);
}

function build(el, attrs, children) {
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v === null || v === undefined || v === false) continue;
    if (k.startsWith("on")) el.addEventListener(k.slice(2), v);
    else if (k === "value") el.value = v;
    else if (k === "checked") el.checked = true;
    else el.setAttribute(k, v === true ? "" : v);
  }
  for (const c of children.flat(Infinity)) {
    if (c === null || c === undefined || c === false) continue;
    el.append(c instanceof Node ? c : String(c));
  }
  return el;
}
function h(tag, attrs, ...children) {
  const el = document.createElement(tag);
  const value = attrs && attrs.value;
  build(el, attrs, children);
  if (tag === "select" && value !== undefined) el.value = value; // options exist only now
  return el;
}
const s = (tag, attrs, ...children) => build(document.createElementNS("http://www.w3.org/2000/svg", tag), attrs, children);

/* Replace a container's children without losing keyboard focus or scroll position. */
function replaceKeepingFocus(container, ...nodes) {
  const active = document.activeElement;
  const id = active && container.contains(active) ? active.id : null;
  const caret = id && active.selectionStart !== undefined ? [active.selectionStart, active.selectionEnd] : null;
  const scroll = container.scrollTop;
  const gridScroll = container.querySelector(".key-grid")?.scrollTop;
  container.replaceChildren(...nodes.flat().filter(Boolean));
  container.scrollTop = scroll;
  const grid = container.querySelector(".key-grid");
  if (grid && gridScroll) grid.scrollTop = gridScroll;
  if (id) {
    const next = $(id);
    if (next) {
      next.focus({ preventScroll: true });
      if (caret && caret[0] !== null) {
        try { next.setSelectionRange(...caret); } catch { /* number inputs have no caret */ }
      }
    }
  }
}

const fmtTime = (iso) => {
  const d = new Date(iso);
  return Number.isNaN(d.getTime()) ? "" : d.toLocaleString([], { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" });
};

/* ---------- API ---------- */

async function api(method, path, body) {
  const init = { method, headers: {} };
  if (method !== "GET") {
    init.headers["Content-Type"] = "application/json";
    init.body = JSON.stringify(body || {});
  }
  let res;
  try {
    res = await fetch(path, init);
  } catch {
    throw Object.assign(new Error("Can't reach the configurator server. Check that it is still running."), { status: 0, details: [] });
  }
  let data = null;
  try { data = await res.json(); } catch { /* empty or non-JSON */ }
  if (!res.ok) {
    throw Object.assign(new Error((data && data.error) || `Request failed (${res.status})`), {
      status: res.status,
      details: (data && data.details) || [],
    });
  }
  return data;
}

/* ---------- constants ---------- */

const FLAVORS = {
  "hold-preferred": "Becomes a hold when the tapping term passes or as soon as another key goes down. Quickest to hold, most accidental holds.",
  "balanced": "Becomes a hold when the tapping term passes, or when another key is pressed and released while this one is still down.",
  "tap-preferred": "Becomes a hold only when the tapping term passes. Other keys don't speed it up, so rolls stay as letters.",
  "tap-unless-interrupted": "Becomes a hold only if another key is pressed before the tapping term ends. Otherwise it is a tap, however long you hold it.",
};
const TIMING_FIELDS = {
  tappingTermMs: { label: "Tapping term", min: 50, max: 1000, slider: 500, help: "How long the key must stay down before it counts as a hold." },
  quickTapMs: { label: "Quick tap", min: 0, max: 1000, slider: 500, help: "Tap, then press again within this time to repeat the tapped key instead of holding. 0 turns it off." },
  requirePriorIdleMs: { label: "Require prior idle", min: 0, max: 1000, slider: 400, help: "If you pressed another key within this time, this one is always a tap. Stops misfires while typing fast; higher makes holds harder to reach mid-word. 0 turns it off." },
};
const POSITIONAL_HELP = "Hold only counts when the next key is on the other hand or a thumb.";
const PROFILES = {
  homeRow: { label: "Home row", help: "Used by mod-tap keys such as your A, S, D, F modifiers." },
  thumb: { label: "Thumbs", help: "Used by layer-tap keys such as Tab/NAVI. Many people run thumbs slightly slower, around 200 to 250 ms." },
};
const BINDING_TYPES = [
  ["kp", "Key press"],
  ["mt", "Tap for key, hold for modifier"],
  ["lt", "Tap for key, hold for layer"],
  ["mo", "Hold for layer"],
  ["tog", "Toggle layer"],
  ["sl", "Sticky layer (next key only)"],
  ["sk", "Sticky modifier (next key only)"],
  ["trans", "Transparent (use the layer below)"],
  ["none", "Nothing"],
  ["bt", "Bluetooth"],
  ["out", "Output: USB or Bluetooth"],
  ["text", "Type some text"],
  ["version", "Type the firmware version name"],
  ["caps_word", "Caps word"],
  ["bootloader", "Bootloader (flash mode)"],
  ["sys_reset", "Restart the half"],
];
const BT_ACTIONS = { BT_NXT: "Next profile", BT_PRV: "Previous profile", BT_SEL: "Select a profile", BT_CLR: "Forget current profile", BT_CLR_ALL: "Forget all profiles" };
const OUT_ACTIONS = { OUT_TOG: "Switch between USB and Bluetooth", OUT_USB: "Use USB", OUT_BLE: "Use Bluetooth" };
const WRAPPERS = [["LS", "Shift"], ["LC", "Ctrl"], ["LA", "Alt"], ["LG", "Cmd"], ["RA", "Right Alt"]];
const WRAPPER_NAMES = { LS: "Shift", RS: "Shift", LC: "Ctrl", RC: "Ctrl", LA: "Alt", RA: "RAlt", LG: "Cmd", RG: "Cmd" };
const VERSION_RE = /^[A-Za-z0-9 ._-]{1,32}$/;
const MAX_COMBO_KEYS = 4;
const MAX_TEXT = 60;
const TEXT_RE = /^[\x20-\x7e]+$/;

/* ---------- state ---------- */

const state = {
  config: null,
  catalog: { groups: [], mods: [] },
  keyIndex: new Map(),
  presets: [],
  builds: [],
  status: null,
  baseline: null,          // {config, name} the change dots compare against
  panel: "timing",
  view: "layers",
  selected: null,          // {layer, pos}
  search: "",
  group: null,
  openCombo: null,
  picking: null,           // combo index while choosing its keys on the board
  undo: [],
  lastUndoTag: null,
  save: "saved",           // saved | pending | saving | invalid | error
  saveProblems: [],
  watching: null,          // build id whose log is shown
  watchData: null,
  renaming: null,
  nameError: null,         // {message, suggestion} after the server refuses a version name
};

/* ---------- labels ---------- */

const layerName = (i) => state.config.layers[i]?.name ?? `layer ${i}`;
const layerClass = (i) => (i >= 1 ? `l${Math.min(i, 4)}` : "");
const modLabel = (code) => state.catalog.mods.find((m) => m.code === code)?.label ?? code;
const shortMod = (code) => modLabel(code).replace(/^(Left|Right) /, "");

function splitKey(code) {
  const mods = [];
  let base = String(code || "");
  let m;
  while ((m = /^(LS|RS|LC|RC|LA|RA|LG|RG)\((.*)\)$/.exec(base))) { mods.push(m[1]); base = m[2]; }
  return { mods, base };
}
const joinKey = (mods, base) => mods.reduceRight((inner, m) => `${m}(${inner})`, base);

function keyLabel(code) {
  const hit = state.keyIndex.get(code);
  if (hit) return hit.label;
  const { mods, base } = splitKey(code);
  const baseLabel = state.keyIndex.get(base)?.label ?? base;
  return [...mods.map((m) => WRAPPER_NAMES[m]), baseLabel].join("+");
}

function legend(b) {
  switch (b.type) {
    case "kp": return { tap: keyLabel(b.key) };
    case "mt": return { tap: keyLabel(b.key), hold: shortMod(b.mod) };
    case "lt": return { tap: keyLabel(b.key), hold: layerName(b.layer), holdClass: layerClass(b.layer) };
    case "mo": return { tap: layerName(b.layer), hold: "hold", tapClass: layerClass(b.layer) };
    case "tog": return { tap: layerName(b.layer), hold: "toggle", tapClass: layerClass(b.layer) };
    case "sl": return { tap: layerName(b.layer), hold: "sticky", tapClass: layerClass(b.layer) };
    case "sk": return { tap: shortMod(b.mod), hold: "sticky" };
    case "none": return { tap: "×" };
    case "bootloader": return { tap: "Boot" };
    case "sys_reset": return { tap: "Reset" };
    case "caps_word": return { tap: "Caps", hold: "word" };
    case "bt": return b.action === "BT_SEL"
      ? { tap: `BT ${(b.index ?? 0) + 1}` }
      : { tap: "BT", hold: { BT_NXT: "next", BT_PRV: "prev", BT_CLR: "clear", BT_CLR_ALL: "clear all" }[b.action] };
    case "out": return { tap: { OUT_TOG: "USB/BT", OUT_USB: "USB", OUT_BLE: "BT out" }[b.action] };
    case "text": return { tap: b.text || "text", hold: "types" };
    case "version": return { tap: "Version", hold: "types name" };
    default: return { tap: "?" };
  }
}
function describeBinding(b) {
  if (b.type === "trans") return "transparent";
  if (b.type === "none") return "nothing";
  const l = legend(b);
  return l.hold ? `${l.tap}, ${l.hold}` : l.tap;
}

/* ---------- what can actually be pressed (ZMK v0.3.0 layer rules) ---------- */

const SWITCHES = ["mo", "lt", "tog", "sl"];
const HOLDS = ["mo", "lt"];
const bit = (i) => 1 << i;
const highest = (mask) => 31 - Math.clz32(mask);

/* A two-layer shortcut owns its target: ZMK turns it off again whenever the rule's layers
   aren't all on, so keys that switch to it have no effect. */
function resolveLayers(config, raw) {
  const rules = config.conditionalLayers || [];
  let active = (raw & ~rules.reduce((m, r) => m | bit(r.thenLayer), 0)) | 1;
  for (let changed = true; changed;) {
    changed = false;
    for (const r of rules) {
      if (!(active & bit(r.thenLayer)) && r.ifLayers.every((l) => active & bit(l))) { active |= bit(r.thenLayer); changed = true; }
    }
  }
  return active;
}

/* Walk every combination of held and toggled layers that key presses can produce. */
function explore(config, start = 0) {
  const states = [];
  const pressable = new Map();  // "layer:position" -> keys held the first (shortest) way there
  const fired = [];             // every binding that can be triggered, keys and combos
  const queue = [{ raw: start, held: [] }];
  const seen = new Set();
  const push = (state, binding, positions) => {
    const raw = state.raw | bit(binding.layer);
    if (resolveLayers(config, raw) === resolveLayers(config, state.raw)) return;
    const held = HOLDS.includes(binding.type) ? [...state.held, ...positions].sort((a, b) => a - b) : state.held;
    queue.push({ raw, held });
  };
  for (let i = 0; i < queue.length && states.length < 4000; i += 1) {
    const here = queue[i];
    const id = `${here.raw}:${here.held}`;
    if (seen.has(id)) continue;
    seen.add(id);
    const active = resolveLayers(config, here.raw);
    states.push({ active, held: here.held });
    for (let pos = 0; pos < TOTEM.keys.length; pos += 1) {
      if (here.held.includes(pos)) continue;
      for (let l = highest(active); l >= 0; l -= 1) {
        const b = active & bit(l) ? config.layers[l]?.bindings[pos] : null;
        if (!b || b.type === "trans") continue;
        if (!pressable.has(`${l}:${pos}`)) pressable.set(`${l}:${pos}`, here.held);
        fired.push(b);
        if (SWITCHES.includes(b.type)) push(here, b, [pos]);
        break;
      }
    }
    for (const combo of config.combos || []) {
      if (combo.positions.length < 2 || combo.positions.some((p) => here.held.includes(p))) continue;
      if (combo.layers?.length && !combo.layers.includes(highest(active))) continue;
      fired.push(combo.binding);
      if (SWITCHES.includes(combo.binding.type)) push(here, combo.binding, combo.positions);
    }
  }
  return { states, pressable, fired };
}

let analysisCache = { key: null, value: null };
function analysis() {
  const key = JSON.stringify(state.config);
  if (analysisCache.key !== key) {
    const value = explore(state.config);
    value.warnings = findWarnings(value);
    analysisCache = { key, value };
  }
  return analysisCache.value;
}

const reachable = (found, layer) => found.states.some((st) => st.active & bit(layer));

/* The shortest ways of being on a layer (fewest keys held). */
function waysOnto(found, layer) {
  let on = found.states.filter((st) => highest(st.active) === layer);
  if (!on.length) on = found.states.filter((st) => st.active & bit(layer));
  return on.filter((a) => !on.some((b) => b.held.length < a.held.length && b.held.every((p) => a.held.includes(p))));
}

/* Keys and combos that switch to a layer, as short phrases. */
function switchersTo(config, layer) {
  const out = [];
  config.layers.forEach((l, li) => l.bindings.forEach((b, pos) => {
    if (SWITCHES.includes(b.type) && b.layer === layer) out.push(`${TOTEM.describe(pos).toLowerCase()} on ${l.name}`);
  }));
  for (const c of config.combos || []) {
    if (SWITCHES.includes(c.binding.type) && c.binding.layer === layer) out.push(`the combo “${c.name}”`);
  }
  return out;
}
function ruleRefusal(layer, switchers) {
  const shown = switchers.slice(0, 3).join(", ") + (switchers.length > 3 ? ` and ${switchers.length - 3} more` : "");
  return `${layerName(layer)} can't be turned on by a two-layer shortcut while keys also switch to it (${shown}). `
    + "ZMK would switch it off again straight away, so those keys would stop working. Remove them first, or leave this shortcut out.";
}

function findWarnings(found) {
  const config = state.config;
  const out = [];
  const add = (text, key = null) => out.push({ text, key });
  const usable = (type) => found.fired.some((b) => b.type === type);

  config.layers.forEach((l, i) => {
    if (i && !reachable(found, i)) add(`Nothing reaches the ${l.name} layer.`);
  });

  const toggled = new Set(found.fired.filter((b) => b.type === "tog").map((b) => b.layer));
  for (const target of toggled) {
    if (!reachable(found, target)) continue;
    const from = explore(config, bit(target));
    if (!from.fired.some((b) => b.type === "tog" && b.layer === target)) {
      add(`Once ${layerName(target)} is toggled on, no key toggles it off again.`);
    }
  }

  if (!usable("bt")) add("No key switches or forgets Bluetooth devices.");
  if (!usable("bootloader")) add("No key opens the bootloader, so flashing needs the reset button.");
  if (!usable("version")) add("No key types the version name, so you can't check what's on the keyboard.");

  config.layers.forEach((l, i) => {
    if (!reachable(found, i)) return;
    l.bindings.forEach((b, pos) => {
      const id = `${i}:${pos}`;
      if (b.type !== "trans" && b.type !== "none" && !found.pressable.has(id)) {
        const covered = found.states.filter((st) => st.active & bit(i)).every((st) => st.held.includes(pos));
        add(`${l.name}: “${describeBinding(b)}” on the ${TOTEM.describe(pos).toLowerCase()} can't be pressed`
          + (covered ? `, because you are holding that key to be on ${l.name}.` : "."), id);
      }
      const held = found.pressable.get(id);
      if (held && held.length <= 1 && b.type === "bt" && b.action.startsWith("BT_CLR")) {
        const how = held.length ? `one hold away: hold the ${TOTEM.describe(held[0]).toLowerCase()}, then press` : "a single press:";
        add(`“Forget ${b.action === "BT_CLR_ALL" ? "all Bluetooth profiles" : "this Bluetooth profile"}” is ${how} the ${TOTEM.describe(pos).toLowerCase()} (${l.name}).`, id);
      }
    });
  });
  return out;
}

/* ---------- editing, undo, autosave ---------- */

/* Every change to the draft goes through here. `tag` merges a run of edits (slider drag, typing) into one undo step. */
function edit(mutate, { tag = null, panel = true } = {}) {
  const before = JSON.stringify(state.config);
  mutate(state.config);
  if (JSON.stringify(state.config) === before) return;
  if (!tag || tag !== state.lastUndoTag) {
    state.undo.push(before);
    if (state.undo.length > 100) state.undo.shift();
  }
  state.lastUndoTag = tag;
  scheduleSave();
  // A field that commits because you pressed on something else must not rebuild it mid-click.
  if (pointerDown && !panel) { pendingRender = true; return; }
  renderStage();
  renderTop();
  if (panel) renderPanel();
}

let pointerDown = false;
let pendingRender = false;
function trackPointer() {
  document.addEventListener("pointerdown", () => { pointerDown = true; }, true);
  const released = () => {
    pointerDown = false;
    setTimeout(() => {
      if (!pendingRender || pointerDown) return;
      pendingRender = false;
      renderStage();
      renderTop();
    }, 0);
  };
  document.addEventListener("pointerup", released, true);
  document.addEventListener("pointercancel", released, true);
}

function undo() {
  const prev = state.undo.pop();
  if (!prev) return;
  state.config = JSON.parse(prev);
  state.lastUndoTag = null;
  state.picking = null;
  state.openCombo = null;
  scheduleSave();
  renderAll();
}

/* Half-finished edits: wait for the user instead of sending something the server will reject. */
function unfinished() {
  const out = [];
  (state.config.combos || []).forEach((c) => {
    if (c.positions.length < 2) out.push(`choose at least two keys for the combo “${c.name}”`);
  });
  for (const b of allBindings()) {
    if (b.type === "text" && !TEXT_RE.test(b.text)) { out.push("enter plain keyboard text for the key that types text"); break; }
  }
  return out;
}
/* Server messages that start with `prefix`, to show beside the thing that caused them. */
function problemsFor(prefix) {
  if (state.save !== "invalid") return null;
  const found = state.saveProblems.filter((m) => m.startsWith(prefix));
  return found.length ? found.map((m) => h("p", { class: "field-error" }, m)) : null;
}

let saveTimer = null;
let saving = null;
function scheduleSave() {
  state.save = "pending";
  clearTimeout(saveTimer);
  saveTimer = setTimeout(flushSave, 600);
  renderTop();
}

async function flushSave() {
  clearTimeout(saveTimer);
  saveTimer = null;
  if (saving) await saving;
  if (state.save === "saved") return true;
  if (unfinished().length) { state.save = "incomplete"; renderTop(); return false; }
  const sent = JSON.stringify(state.config);
  state.save = "saving";
  renderTop();
  saving = api("PUT", "/api/config", { config: JSON.parse(sent) }).then(
    () => {
      state.saveProblems = [];
      if (JSON.stringify(state.config) === sent) state.save = "saved";
      else scheduleSave();
    },
    (err) => {
      state.save = err.status === 400 ? "invalid" : "error";
      state.saveProblems = err.details.length ? err.details : [err.message];
    },
  );
  await saving;
  saving = null;
  renderTop();
  renderStage();
  if (state.save === "invalid") renderPanel();
  return state.save === "saved";
}

/* ---------- top bar ---------- */

function allBindings() {
  return [...state.config.layers.flatMap((l) => l.bindings), ...(state.config.combos || []).map((c) => c.binding)];
}

function renderTop() {
  if (!state.config) return;
  const texts = { saved: "Draft saved", incomplete: "Not saved yet", pending: "Unsaved changes", saving: "Saving", invalid: "Draft not saved", error: "Draft not saved" };
  $("save-state").textContent = texts[state.save];
  $("undo").disabled = state.undo.length === 0;

  const banner = $("banner");
  if (state.save === "invalid" || state.save === "error") {
    banner.hidden = false;
    banner.replaceChildren(
      state.save === "invalid" ? "Fix these before the draft can be saved or built:" : "The draft could not be saved.",
      h("ul", null, state.saveProblems.map((p) => h("li", null, p))),
      state.save === "error" ? h("button", { type: "button", onclick: () => flushSave() }, "Save again") : null,
    );
  } else if (!banner.dataset.fatal) {
    banner.hidden = true;
  }

  const name = $("version-name").value.trim();
  const builder = state.status?.builder;
  const running = state.builds.some((b) => b.status === "building" || b.status === "queued");
  const nameOk = VERSION_RE.test(name);
  $("version-name").setAttribute("aria-invalid", String((name !== "" && !nameOk) || Boolean(state.nameError)));
  let hint = "", bad = false;
  if (builder && !builder.ready) { hint = `Can't build: ${builder.detail}`; bad = true; }
  else if (running) hint = "A build is running. Watch it under Versions.";
  else if (state.save === "invalid") { hint = "Fix the problems above before building."; bad = true; }
  else if (state.save === "incomplete") { hint = `To save and build, ${unfinished()[0] || "finish your edit"}.`; bad = true; }
  else if (name && !nameOk) { hint = "Use letters, numbers, spaces, dots, underscores or hyphens."; bad = true; }
  else if (state.nameError) { hint = state.nameError.message; bad = true; }
  const suggestion = state.nameError?.suggestion;
  $("build-hint").replaceChildren(hint, ...(suggestion && hint === state.nameError.message ? [" ", h("button", {
    type: "button", id: "use-suggestion", onclick: () => {
      $("version-name").value = suggestion;
      state.nameError = null;
      renderTop();
      $("version-name").focus();
    } }, `Use “${suggestion}”`)] : []));
  renderChecks();
  $("build-hint").className = bad ? "build-hint error" : "build-hint";
  $("build-button").disabled = !nameOk || running || state.save === "invalid" || state.save === "incomplete" || !builder?.ready;
}

function usedNames() {
  return new Set(state.builds.flatMap((b) => [b.name, b.firmwareName]).map((n) => String(n).toLowerCase()));
}
function suggestVersionName(taken = null) {
  const used = usedNames();
  if (taken) used.add(taken.toLowerCase());
  const match = taken ? /^(.*?)(\d+)$/.exec(taken) : null;
  const stem = taken ? (match ? match[1] : `${taken} `) : "v";
  let n = taken ? (match ? Number(match[2]) + 1 : 2) : state.builds.filter((b) => !b.stock).length + 1;
  const make = () => `${stem.slice(0, 32 - String(n).length)}${n}`;
  while (used.has(make().toLowerCase())) n += 1;
  return make();
}

/* Things worth a look before building. They never block the build. */
function renderChecks() {
  const warnings = analysis().warnings;
  $("checks").hidden = !warnings.length;
  $("checks-summary").textContent = warnings.length === 1 ? "1 thing to check" : `${warnings.length} things to check`;
  $("checks-list").replaceChildren(...warnings.map((w) => h("li", null, w.text)));
}

async function startBuild(event) {
  event.preventDefault();
  const name = $("version-name").value.trim();
  if (!VERSION_RE.test(name) || $("build-button").disabled) return;
  state.nameError = null;
  $("build-button").disabled = true;
  if (!(await flushSave())) { renderTop(); return; }
  try {
    const created = await api("POST", "/api/builds", { name, config: state.config });
    state.watching = created.id;
    state.watchData = { ...created, log: "" };
    state.view = "versions";
    await refreshBuilds();
    $("version-name").value = suggestVersionName();
    pollBuild();
  } catch (err) {
    if (err.status === 409) {
      try { await refreshBuilds(); } catch { /* keep the list we have */ }
      const busy = state.builds.some((b) => b.status === "building" || b.status === "queued");
      state.nameError = { message: err.message, suggestion: busy ? null : suggestVersionName(name) };
      renderTop();
      $("version-name").focus();
    } else {
      renderTop();
      $("build-hint").textContent = [err.message, ...err.details].join(" ");
      $("build-hint").className = "build-hint error";
    }
    return;
  }
  renderTop();
  renderStageTabs();
  renderStage();
}

/* ---------- left panel ---------- */

const PANEL_TABS = [["timing", "Timing"], ["key", "Key"], ["combos", "Combos"], ["presets", "Presets"]];

function tabList(container, tabs, current, choose) {
  replaceKeepingFocus(container, tabs.map(([id, label]) => h("button", {
    type: "button", role: "tab", id: `${container.id}-${id}`,
    "aria-selected": String(id === current), onclick: () => choose(id),
  }, label)));
}

function renderPanel() {
  if (!state.config) return;
  tabList($("panel-tabs"), PANEL_TABS, state.panel, (id) => {
    state.panel = id;
    if (id !== "combos") state.picking = null;
    renderPanel();
    renderStage();
    $("panel-body").scrollTop = 0;
  });
  const content = { timing: timingPanel, key: keyPanel, combos: combosPanel, presets: presetsPanel }[state.panel]();
  replaceKeepingFocus($("panel-body"), content);
}

/* One millisecond value: slider plus exact number. Applied when you finish (change), never while typing.
   The panel isn't rebuilt here, so a click that ended the edit still lands. */
function msField({ id, field, value, onValue, overridden, onRevert, help = true }) {
  const spec = TIMING_FIELDS[field];
  let current = value;
  const error = h("p", { class: "field-error", role: "alert" });
  const number = h("input", { type: "number", id: `${id}-n`, min: spec.min, max: spec.max, step: 5, value, "aria-label": `${spec.label} in milliseconds` });
  const range = h("input", { type: "range", id: `${id}-r`, min: spec.min, max: Math.max(spec.slider, value), step: 5, value, "aria-label": spec.label });
  const revert = onRevert
    ? h("button", { type: "button", id: `${id}-revert`, class: "quiet revert", hidden: !overridden, onclick: onRevert }, "Use profile value")
    : null;
  const wrapper = h("div", { class: overridden ? "field overridden" : "field" });
  const apply = (raw) => {
    const v = Number(raw);
    if (String(raw).trim() === "" || !Number.isInteger(v) || v < spec.min || v > spec.max) {
      number.value = current;
      range.value = current;
      error.textContent = `Not applied: enter a whole number from ${spec.min} to ${spec.max}. Still ${current} ms.`;
      return;
    }
    error.textContent = "";
    number.value = v;
    range.max = Math.max(spec.slider, v);
    range.value = v;
    if (v === current) return;
    current = v;
    onValue(v);
    if (onRevert) {
      wrapper.classList.add("overridden");
      revert.hidden = false;
      const all = $("key-reset-timing");
      if (all) all.hidden = false;
    }
  };
  range.addEventListener("input", () => { number.value = range.value; });
  range.addEventListener("change", () => apply(range.value));
  number.addEventListener("change", () => apply(number.value));
  wrapper.append(...[
    h("label", { for: `${id}-n` }, spec.label),
    h("div", { class: "ms-row" }, range, number, h("span", { class: "unit" }, "ms")),
    error,
    help ? h("p", { class: "help" }, spec.help) : null,
    revert,
  ].filter(Boolean));
  return wrapper;
}

function timingControls({ idPrefix, timing, set, override, revert, help }) {
  const isOver = (f) => Boolean(override && f in override);
  const over = (f) => (isOver(f) ? "field overridden" : "field");
  const revertButton = (f) => isOver(f)
    ? h("button", { type: "button", id: `${idPrefix}-${f}-revert`, class: "quiet revert", onclick: () => revert(f) }, "Use profile value")
    : null;
  return [
    h("div", { class: over("flavor") },
      h("label", { for: `${idPrefix}-flavor` }, "Flavor"),
      h("select", { id: `${idPrefix}-flavor`, value: timing.flavor, onchange: (e) => set("flavor", e.target.value) },
        Object.keys(FLAVORS).map((f) => h("option", { value: f }, f))),
      h("p", { class: "help" }, FLAVORS[timing.flavor]),
      revertButton("flavor")),
    Object.keys(TIMING_FIELDS).map((f) => msField({
      id: `${idPrefix}-${f}`, field: f, value: timing[f], help,
      onValue: (v) => set(f, v, true),
      overridden: isOver(f), onRevert: revert ? () => revert(f) : null,
    })),
    h("div", { class: over("positional") },
      h("label", { class: "check" },
        h("input", { type: "checkbox", id: `${idPrefix}-positional`, checked: timing.positional, onchange: (e) => set("positional", e.target.checked) }),
        h("span", null, "Positional hold")),
      h("p", { class: "help" }, POSITIONAL_HELP),
      revertButton("positional")),
  ];
}

function timingPanel() {
  return Object.entries(PROFILES).map(([key, meta]) => h("section", { class: "group" },
    h("h2", null, meta.label),
    h("p", { class: "help" }, meta.help),
    problemsFor(`Profile ${key}:`),
    timingControls({
      idPrefix: `profile-${key}`,
      timing: state.config.profiles[key],
      help: key === "homeRow",
      set: (field, v, inPlace) => edit((c) => { c.profiles[key][field] = v; }, inPlace ? { panel: false } : {}),
    })));
}

/* ---------- binding editor (keys and combos) ---------- */

function firstKeyOf(b) {
  return b.key ?? "A";
}
function defaultLayerFor(b, layerIndex) {
  if (b.layer !== undefined) return b.layer;
  return layerIndex === 1 ? Math.min(2, state.config.layers.length - 1) : Math.min(1, state.config.layers.length - 1);
}
function convert(b, type, layerIndex) {
  switch (type) {
    case "kp": return { type, key: firstKeyOf(b) };
    case "mt": return { type, mod: b.mod ?? "LSHFT", key: firstKeyOf(b), profile: "homeRow" };
    case "lt": return { type, layer: defaultLayerFor(b, layerIndex), key: firstKeyOf(b), profile: "thumb" };
    case "mo": case "tog": case "sl": return { type, layer: defaultLayerFor(b, layerIndex) };
    case "sk": return { type, mod: b.mod ?? "LSHFT" };
    case "bt": return { type, action: "BT_NXT" };
    case "out": return { type, action: "OUT_TOG" };
    case "text": return { type, text: "" };
    default: return { type };
  }
}

function pickKeyField(idPrefix, current, choose) {
  const { mods, base } = splitKey(current);
  const query = state.search.trim().toLowerCase();
  const groups = state.catalog.groups;
  const groupOfCurrent = groups.find((g) => g.keys.some((k) => k.code === current || k.code === base));
  const groupName = state.group ?? groupOfCurrent?.name ?? groups[0]?.name;

  const grid = h("div", { class: "key-grid", role: "group", "aria-label": "Keys" });
  const fill = () => {
    const q = state.search.trim().toLowerCase();
    let keys;
    if (q) {
      const rank = (k) => (k.label.toLowerCase() === q || k.code.toLowerCase() === q ? 0
        : k.label.toLowerCase().startsWith(q) || k.code.toLowerCase().startsWith(q) || (k.name || "").toLowerCase().startsWith(q) ? 1 : 2);
      keys = [...state.keyIndex.values()]
        .filter((k) => `${k.code} ${k.label} ${k.name || ""}`.toLowerCase().includes(q))
        .sort((a, b) => rank(a) - rank(b));
    } else {
      keys = groups.find((g) => g.name === (state.group ?? groupName))?.keys ?? [];
    }
    grid.replaceChildren(...keys.map((k) => h("button", {
      type: "button", id: `${idPrefix}-k-${k.code}`, title: k.name || k.code,
      "aria-label": k.name || k.label,
      "aria-pressed": String(k.code === current || (k.code === base && !state.keyIndex.has(current))),
      onclick: () => {
        // Picking a plain key keeps the ticked modifiers; a catalog entry that is already wrapped replaces them.
        const keep = splitKey(current).mods;
        choose(splitKey(k.code).mods.length || state.keyIndex.get(current)?.code.includes("(") ? k.code : joinKey(keep, k.code));
      },
    }, k.label)));
    if (!keys.length) grid.append(h("p", { class: "help" }, "No key matches. Try a name such as enter, page or volume."));
  };

  const groupSelect = h("select", {
    id: `${idPrefix}-group`, "aria-label": "Key group", value: groupName, hidden: Boolean(query),
    onchange: (e) => { state.group = e.target.value; fill(); },
  }, groups.map((g) => h("option", { value: g.name }, g.name)));

  const search = h("input", {
    type: "search", id: `${idPrefix}-search`, placeholder: "Search keys, e.g. esc or volume", value: state.search,
    "aria-label": "Search keys", autocomplete: "off", spellcheck: "false",
    oninput: (e) => { state.search = e.target.value; groupSelect.hidden = Boolean(state.search.trim()); fill(); },
    onkeydown: (e) => { if (e.key === "Enter") { e.preventDefault(); grid.querySelector("button")?.click(); } },
  });
  fill();

  return h("div", { class: "field" },
    h("span", { class: "field-label" }, `Key: ${keyLabel(current)}`),
    search,
    h("div", { class: "field" }, groupSelect),
    grid,
    h("div", { class: "field" },
      h("span", { class: "field-label" }, "Send together with"),
      h("div", { class: "mod-toggles" }, WRAPPERS.map(([w, label]) => h("label", null,
        h("input", {
          type: "checkbox", id: `${idPrefix}-w-${w}`, checked: mods.includes(w),
          onchange: (e) => choose(joinKey(e.target.checked ? [...mods, w] : mods.filter((m) => m !== w), base)),
        }), label)))));
}

function selectField(id, label, value, options, onchange, help) {
  return h("div", { class: "field" },
    h("label", { for: id }, label),
    h("select", { id, value: String(value), onchange: (e) => onchange(e.target.value) },
      options.map(([v, text]) => h("option", { value: String(v) }, text))),
    help ? h("p", { class: "help" }, help) : null);
}

/* set(newBinding, opts) writes the binding back to wherever it lives. */
function bindingEditor({ idPrefix, binding, layerIndex, types, set, get }) {
  let b = binding;
  // `get` reads the binding as it is now: timing fields change it without rebuilding this editor.
  const patch = (changes, opts) => set({ ...(get ? get() : b), ...changes }, opts);
  const out = [];
  out.push(selectField(`${idPrefix}-type`, "What this does", b.type,
    BINDING_TYPES.filter(([t]) => !types || types.includes(t) || t === b.type),
    (t) => set(convert(b, t, layerIndex))));

  if (b.type === "mt" || b.type === "sk") {
    out.push(selectField(`${idPrefix}-mod`, b.type === "mt" ? "Hold for" : "Modifier", b.mod,
      state.catalog.mods.map((m) => [m.code, `${m.code.startsWith("R") ? "Right" : "Left"} ${m.label.replace(/^(Left|Right) /, "")}`]),
      (v) => patch({ mod: v })));
  }
  if (["lt", "mo", "tog", "sl"].includes(b.type)) {
    out.push(selectField(`${idPrefix}-layer`, b.type === "lt" ? "Hold for layer" : "Layer", b.layer,
      state.config.layers.map((l, i) => [i, l.name]), (v) => patch({ layer: Number(v) })));
  }
  if (b.type === "bt") {
    out.push(selectField(`${idPrefix}-bt`, "Bluetooth action", b.action, Object.entries(BT_ACTIONS), (v) => {
      const next = { type: "bt", action: v };
      if (v === "BT_SEL") next.index = b.index ?? 0;
      set(next);
    }));
    if (b.action === "BT_SEL") {
      out.push(selectField(`${idPrefix}-bti`, "Profile", b.index ?? 0, [0, 1, 2, 3, 4].map((i) => [i, `Profile ${i + 1}`]), (v) => patch({ index: Number(v) })));
    }
  }
  if (b.type === "out") {
    out.push(selectField(`${idPrefix}-out`, "Output", b.action, Object.entries(OUT_ACTIONS), (v) => patch({ action: v })));
  }
  if (b.type === "text") {
    out.push(h("div", { class: "field" },
      h("label", { for: `${idPrefix}-text` }, "Text to type"),
      h("input", {
        type: "text", id: `${idPrefix}-text`, value: b.text, maxlength: MAX_TEXT, autocomplete: "off", spellcheck: "false",
        oninput: (e) => {
          b = { ...b, text: e.target.value };
          set(b, { tag: `${idPrefix}-text`, panel: false });
          $(`${idPrefix}-text-error`).hidden = TEXT_RE.test(b.text);
        },
      }),
      h("p", { class: "field-error", id: `${idPrefix}-text-error`, hidden: TEXT_RE.test(b.text) }, "Enter plain keyboard characters: letters, numbers, spaces and punctuation."),
      h("p", { class: "help" }, `Up to ${MAX_TEXT} characters, typed as if on a US layout.`)));
  }
  if (b.type === "version") {
    out.push(h("p", { class: "help" }, "Pressing this types the name you gave the firmware when you built it, so open a text field first."));
  }
  if (b.type === "kp" || b.type === "mt" || b.type === "lt") {
    out.push(pickKeyField(idPrefix, b.key, (code) => patch({ key: code })));
  }
  return out;
}

function keyPanel() {
  const sel = state.selected;
  if (!sel) {
    return h("div", null,
      h("h2", null, "No key selected"),
      h("p", { class: "help" }, "Click a key on any layer to change what it does and how long it takes to count as a hold."));
  }
  const b = state.config.layers[sel.layer].bindings[sel.pos];
  const write = (next, opts) => edit((c) => { c.layers[sel.layer].bindings[sel.pos] = next; }, opts);
  const parts = [h("section", { class: "group" },
    h("h2", null, `${TOTEM.describe(sel.pos)}`),
    h("p", { class: "help" }, `${layerName(sel.layer)} layer, key position ${sel.pos}`),
    problemsFor(`Layer ${layerName(sel.layer)}, key ${sel.pos}:`),
    warningsAt(sel.layer, sel.pos).map((w) => h("p", { class: "note" }, w.text)),
    bindingEditor({
      idPrefix: "key", binding: b, layerIndex: sel.layer, set: write,
      get: () => state.config.layers[sel.layer].bindings[sel.pos],
    }))];

  if (b.type === "mt" || b.type === "lt") {
    const profile = b.profile || (b.type === "mt" ? "homeRow" : "thumb");
    const effective = { ...state.config.profiles[profile], ...(b.timing || {}) };
    const current = () => state.config.layers[sel.layer].bindings[sel.pos];
    const setTiming = (field, value, inPlace) => {
      const timing = { ...(current().timing || {}), [field]: value };
      write({ ...current(), timing }, inPlace ? { panel: false } : {});
    };
    const revert = (field) => {
      const next = clone(current());
      if (field) delete next.timing[field];
      if (!field || !Object.keys(next.timing).length) delete next.timing;
      write(next);
    };
    parts.push(h("section", { class: "group" },
      h("h2", null, "Hold timing"),
      selectField("key-profile", "Starts from profile", profile,
        Object.entries(PROFILES).map(([k, m]) => [k, m.label]), (v) => write({ ...current(), profile: v }),
        "Changing a value below applies to this key only."),
      h("button", { type: "button", id: "key-reset-timing", hidden: !b.timing, onclick: () => revert() }, "Reset all to profile"),
      timingControls({ idPrefix: "key-t", timing: effective, set: setTiming, override: b.timing || {}, revert, help: false })));
  }
  return h("div", null, parts);
}

/* ---------- combos and layer rules ---------- */

function combosPanel() {
  const combos = state.config.combos || [];
  const list = combos.map((combo, i) => {
    const open = state.openCombo === i;
    const write = (changes, opts) => edit((c) => { c.combos[i] = { ...c.combos[i], ...changes }; }, opts);
    const keysText = combo.positions.length
      ? combo.positions.map((p) => describeBinding(state.config.layers[0].bindings[p]).split(",")[0]).join(" + ")
      : "no keys";
    const head = h("div", null,
      h("h3", null, combo.name || "Unnamed combo"),
      h("p", { class: "help" }, `${keysText} sends ${describeBinding(combo.binding)}`),
      combo.positions.length < 2 ? h("p", { class: "field-error" }, "Choose two to four keys.") : null,
      problemsFor(`Combo ${i + 1}:`), problemsFor(`Combo ${i + 1} `));
    const buttons = h("div", { class: "row" },
      h("button", { type: "button", id: `combo-${i}-open`, "aria-expanded": String(open), onclick: () => {
        state.openCombo = open ? null : i;
        state.picking = null;
        state.search = "";
        renderPanel();
        renderStage();
      } }, open ? "Done" : "Edit"),
      h("button", { type: "button", id: `combo-${i}-del`, class: "quiet danger", onclick: () => {
        state.openCombo = null;
        state.picking = null;
        edit((c) => { c.combos.splice(i, 1); });
      } }, "Remove"));
    if (!open) return h("div", { class: "list-item" }, head, buttons);

    return h("div", { class: "list-item" }, head, buttons,
      h("div", { class: "field" },
        h("label", { for: `combo-${i}-name` }, "Name"),
        h("input", { type: "text", id: `combo-${i}-name`, value: combo.name, maxlength: 32,
          oninput: (e) => {
            write({ name: e.target.value }, { tag: `combo-${i}-name`, panel: false });
            e.target.closest(".list-item").querySelector("h3").textContent = e.target.value || "Unnamed combo";
          } })),
      h("div", { class: "field" },
        h("button", { type: "button", id: `combo-${i}-pick`, "aria-pressed": String(state.picking === i), onclick: () => {
          state.picking = state.picking === i ? null : i;
          if (state.picking !== null) state.view = "layers";
          renderPanel(); renderStageTabs(); renderStage();
        } }, state.picking === i ? "Finish choosing keys" : "Choose keys on the board")),
      h("div", { class: "field" },
        h("label", { for: `combo-${i}-timeout` }, "Press all keys within"),
        h("div", { class: "row" },
          h("input", { type: "number", id: `combo-${i}-timeout`, min: 1, max: 1000, step: 5, value: combo.timeoutMs,
            onchange: (e) => {
              const v = Number(e.target.value);
              if (Number.isInteger(v) && v >= 1 && v <= 1000) write({ timeoutMs: v });
              else { e.target.value = combo.timeoutMs; }
            } }),
          h("span", { class: "unit" }, "ms (1 to 1000)"))),
      h("div", { class: "field" },
        h("span", { class: "field-label" }, "Works on"),
        h("div", { class: "mod-toggles" }, state.config.layers.map((l, li) => h("label", null,
          h("input", { type: "checkbox", id: `combo-${i}-l${li}`, checked: (combo.layers || []).includes(li),
            onchange: (e) => write({ layers: e.target.checked ? [...(combo.layers || []), li].sort() : combo.layers.filter((x) => x !== li) }) }),
          l.name))),
        h("p", { class: "help" }, "Leave all unticked to use it on every layer.")),
      bindingEditor({
        idPrefix: `combo-${i}`, binding: combo.binding, layerIndex: 0,
        types: ["kp", "mo", "tog", "sl", "sk", "caps_word", "bt", "out", "text", "version", "bootloader", "sys_reset"],
        set: (binding, opts) => write({ binding }, opts),
      }));
  });

  const rules = state.config.conditionalLayers || [];
  const layerOptions = state.config.layers.map((l, i) => [i, l.name]);
  const ruleItems = rules.map((rule, i) => {
    const write = (fn) => edit((c) => fn(c.conditionalLayers[i]));
    const switchers = switchersTo(state.config, rule.thenLayer);
    const refused = h("p", { class: "field-error", id: `rule-${i}-refused`, role: "alert" },
      switchers.length ? ruleRefusal(rule.thenLayer, switchers) : "");
    return h("div", { class: "list-item" },
      h("div", { class: "row" },
        "Holding",
        rule.ifLayers.map((layer, j) => [
          j ? "and" : null,
          h("select", { id: `rule-${i}-if${j}`, value: String(layer), "aria-label": `Held layer ${j + 1}`,
            onchange: (e) => write((r) => { r.ifLayers[j] = Number(e.target.value); }) },
            layerOptions.map(([v, t]) => h("option", { value: String(v) }, t))),
        ]),
        "turns on",
        h("select", { id: `rule-${i}-then`, value: String(rule.thenLayer), "aria-label": "Layer turned on",
          onchange: (e) => {
            const target = Number(e.target.value);
            const taken = switchersTo(state.config, target);
            if (taken.length) {
              e.target.value = String(rule.thenLayer);
              refused.textContent = ruleRefusal(target, taken);
              return;
            }
            write((r) => { r.thenLayer = target; });
          } },
          layerOptions.map(([v, t]) => h("option", { value: String(v) }, t)))),
      refused,
      problemsFor(`Layer ${layerName(rule.thenLayer)} turns`),
      h("div", { class: "row" }, h("button", { type: "button", id: `rule-${i}-del`, class: "quiet danger",
        onclick: () => edit((c) => { c.conditionalLayers.splice(i, 1); }) }, "Remove")));
  });

  // Only offer a new shortcut for a layer that nothing else switches to.
  const free = state.config.layers.map((_, i) => i).filter((i) => i > 2
    && !switchersTo(state.config, i).length && !rules.some((r) => r.thenLayer === i));
  const last = state.config.layers.length - 1;
  const noRoom = free.length ? null : h("p", { class: "help", id: "rule-blocked" },
    last > 2 && switchersTo(state.config, last).length
      ? ruleRefusal(last, switchersTo(state.config, last))
      : "There is no spare layer for another shortcut to turn on.");

  return h("div", null,
    h("section", { class: "group" },
      h("h2", null, "Combos"),
      h("p", { class: "help" }, "Press several keys at once to send something else."),
      list.length ? list : h("p", { class: "help" }, "No combos yet."),
      h("div", { class: "row" }, h("button", { type: "button", id: "combo-add", onclick: () => {
        state.openCombo = combos.length;
        state.picking = combos.length;
        state.view = "layers";
        state.search = "";
        edit((c) => { (c.combos ||= []).push({ name: `combo ${combos.length + 1}`, positions: [], timeoutMs: 50, binding: { type: "kp", key: "ESC" }, layers: [] }); });
        renderStageTabs();
      } }, "Add combo"))),
    h("section", { class: "group" },
      h("h2", null, "Two-layer shortcuts"),
      h("p", { class: "help" }, "Turn on a layer by holding two others. A layer used this way can't also have keys that switch to it."),
      problemsFor("Conditional layers"),
      ruleItems,
      h("div", { class: "row" }, h("button", { type: "button", id: "rule-add", disabled: !free.length,
        onclick: () => edit((c) => { (c.conditionalLayers ||= []).push({ ifLayers: [1, 2], thenLayer: free[0] }); }) }, "Add rule")),
      noRoom));
}

/* ---------- presets ---------- */

function presetsPanel() {
  return h("div", null,
    h("h2", null, "Presets"),
    h("p", { class: "help" }, "Loading a preset replaces every layer, timing value and combo in your draft."),
    state.presets.map((p) => {
      const active = same(p.config, state.config);
      return h("div", { class: "list-item" },
        h("h3", null, p.name),
        h("p", { class: "help" }, p.description),
        h("div", { class: "row" },
          h("button", { type: "button", id: `preset-${p.id}`, disabled: active, onclick: async () => {
            const ok = await confirmDialog(`Load “${p.name}”?`,
              "This replaces your whole draft. You can undo it until you close the page. Built versions are not affected.", "Load preset");
            if (!ok) return;
            state.selected = null;
            state.openCombo = null;
            state.picking = null;
            edit((c) => {
              for (const k of Object.keys(c)) delete c[k];
              Object.assign(c, clone(p.config));
            });
          } }, active ? "Loaded" : "Load preset")));
    }));
}

/* ---------- stage: layer boards ---------- */

function stageTabs() {
  const tabs = [["layers", "Layers"]];
  state.config.layers.slice(3).forEach((l, i) => tabs.push([`layer-${i + 3}`, l.name]));
  tabs.push(["versions", "Versions and flashing"]);
  return tabs;
}

function renderStageTabs() {
  const tabs = stageTabs();
  if (!tabs.some(([id]) => id === state.view)) state.view = "layers";
  tabList($("view-tabs"), tabs, state.view, (id) => {
    state.view = id;
    if (id === "versions") state.picking = null;
    renderStageTabs();
    renderStage();
    $("stage-body").scrollTop = 0;
  });
}

/* How you get to a layer, which keys are held while you're on it, and what its transparent keys mean. */
function reachInfo(layer) {
  const found = analysis();
  if (layer === 0) return { held: new Set(), text: "Always on", plainTrans: false };
  const ways = waysOnto(found, layer);
  const held = new Set(ways.flatMap((w) => w.held));
  // Entered by way of another layer: a transparent key can't be assumed to give the base key.
  const plainTrans = ways.some((w) => w.active & ~(1 | bit(layer)));
  const rules = (state.config.conditionalLayers || []).filter((r) => r.thenLayer === layer);
  const phrases = [];

  if (rules.length) {
    for (const rule of rules) {
      const names = rule.ifLayers.map(layerName).join(" and ");
      const possible = found.states.some((st) => rule.ifLayers.every((l) => st.active & bit(l)));
      phrases.push(possible ? `hold ${names} together` : `${names} can't be held at the same time`);
    }
  } else {
    const direct = [];
    state.config.layers.forEach((l, li) => {
      if (li === layer) return;
      l.bindings.forEach((b, pos) => {
        if (!SWITCHES.includes(b.type) || b.layer !== layer || !found.pressable.has(`${li}:${pos}`)) return;
        const name = b.type === "lt" ? keyLabel(b.key) : `the ${TOTEM.describe(pos).toLowerCase()}`;
        if (li === 0 && HOLDS.includes(b.type)) { direct.push(name); return; }
        const action = HOLDS.includes(b.type) ? `hold ${name}` : b.type === "tog" ? `tap ${name} to toggle` : `tap ${name}`;
        phrases.push(li === 0 ? action : `on ${layerName(li)}, ${action}`);
      });
    });
    for (const c of state.config.combos || []) {
      if (SWITCHES.includes(c.binding.type) && c.binding.layer === layer) phrases.push(`use the combo “${c.name}”`);
    }
    if (direct.length) phrases.unshift(`hold ${direct.join(" or ")}`);
  }

  let text = phrases.join("; ");
  if (!reachable(found, layer)) text = text && rules.length ? `never turns on: ${text}` : "no key reaches this layer";
  return { held, text: text.charAt(0).toUpperCase() + text.slice(1), plainTrans };
}

function fitText(text, size, width) {
  const t = String(text);
  const shown = t.length > 12 ? `${t.slice(0, 11)}…` : t;
  const fitted = Math.min(size, width / (Math.max(shown.length, 1) * 0.52));
  return { shown, size: Math.max(7.5, Math.round(fitted * 10) / 10) };
}

const warningsAt = (layer, pos) => analysis().warnings.filter((w) => w.key === `${layer}:${pos}`);

function keyNode(layer, key, info, errorPositions) {
  const { position: pos, x, y, a } = key;
  const b = state.config.layers[layer].bindings[pos];
  const trans = b.type === "trans";
  const classes = ["key"];
  if (trans) classes.push("is-trans");
  if (b.type === "none") classes.push("is-none");
  if (info.held.has(pos)) classes.push("is-held", layerClass(layer));
  const selected = state.selected && state.selected.layer === layer && state.selected.pos === pos && state.panel === "key";
  if (selected) classes.push("is-selected");
  const comboIndex = state.picking ?? (state.panel === "combos" ? state.openCombo : null);
  if (comboIndex !== null && state.config.combos[comboIndex]?.positions.includes(pos)) classes.push("in-combo");
  if (errorPositions.has(`${layer}:${pos}`)) classes.push("has-error");

  // A transparent key shows, faintly, what it falls through to on the base layer.
  let l;
  if (trans) {
    const below = state.config.layers[0].bindings[pos];
    l = layer > 0 && !info.plainTrans && !info.held.has(pos) && below.type !== "trans" && below.type !== "none" ? { tap: legend(below).tap } : { tap: "▽" };
    if (info.held.has(pos)) l = { tap: "held" };
  } else l = legend(b);

  const w = TOTEM.KEY_W - 3, hgt = TOTEM.KEY_H - 3;
  const tap = fitText(l.tap, l.tap.length <= 2 ? 20 : 16, w - 5);
  const hold = l.hold ? fitText(l.hold, 12.5, w - 4) : null;
  const changed = state.baseline && !same(b, state.baseline.config.layers[layer]?.bindings[pos]);

  const warned = warningsAt(layer, pos);
  const label = `${layerName(layer)}, ${TOTEM.describe(pos)}: ${describeBinding(b)}${changed ? ", changed" : ""}${b.timing ? ", own timing" : ""}`
    + warned.map((w) => `. Warning: ${w.text}`).join("");
  const node = s("g", {
    class: classes.join(" "), role: "button", "aria-label": label,
    "aria-pressed": String(selected), tabindex: "-1",
    "data-layer": layer, "data-pos": pos,
    transform: `translate(${x} ${y}) rotate(${a})`,
  },
    s("title", null, label),
    s("rect", { class: "cap", x: -w / 2, y: -hgt / 2, width: w, height: hgt, rx: 4 }),
    s("rect", { class: "dish", x: -w / 2 + 4, y: -hgt / 2 + 4, width: w - 8, height: hgt - 8, rx: 6 }),
    s("text", { class: `tap ${l.tapClass || ""}`, y: hold ? -6 : 0, "font-size": tap.size }, tap.shown),
    hold ? s("text", { class: `hold ${l.holdClass || ""}`, y: 11, "font-size": hold.size }, hold.shown) : null,
    changed ? s("circle", { class: "changed", cx: w / 2 - 6, cy: -hgt / 2 + 6, r: 3.2 }) : null,
    b.timing ? s("rect", { class: "own-timing", x: -w / 2 + 3.5, y: -hgt / 2 + 3.5, width: 5, height: 5 }) : null,
    warned.length ? s("path", { class: "warn-mark", d: `M${w / 2 - 1} ${hgt / 2 - 14}V${hgt / 2 - 1}H${w / 2 - 14}Z` }) : null);
  return node;
}

function boardSvg(layer, info, errorPositions) {
  const mirrorX = (x) => TOTEM.W - x;
  const svg = s("svg", { class: "board-svg", viewBox: `-4 -4 ${TOTEM.W + 8} ${TOTEM.H + 8}`, role: "group", "aria-label": `${layerName(layer)} layer. Arrow keys move between keys.` });
  svg.append(...TOTEM.boards.map((d) => s("path", { class: "pcb", d })));
  const c = TOTEM.controller;
  for (const right of [false, true]) {
    const x = right ? mirrorX(c.x + c.w) : c.x;
    svg.append(
      s("rect", { class: "controller", x, y: c.y, width: c.w, height: c.h, rx: 5 }),
      s("rect", { class: "controller-chip", x: right ? x : x + c.w - 14, y: c.y + 16, width: 14, height: 18, rx: 1.5 }),
      s("rect", { class: "reset-button", x: (right ? mirrorX(TOTEM.reset.x) : TOTEM.reset.x) - 8, y: TOTEM.reset.y - 4, width: 16, height: 9, rx: 2 }),
      ...TOTEM.screws.map(([sx, sy]) => s("circle", { class: "screw", cx: right ? mirrorX(sx) : sx, cy: sy, r: 5.5 })));
  }
  const nodes = TOTEM.keys.map((k) => keyNode(layer, k, info, errorPositions));
  const focusPos = state.selected?.layer === layer ? state.selected.pos : 0;
  nodes[focusPos].setAttribute("tabindex", "0");
  svg.append(...nodes);
  return svg;
}

/* Keys named by a server message of the form "Layer NAVI, key 12: ...". */
function problemPositions() {
  const found = new Set();
  if (state.save !== "invalid") return found;
  state.config.layers.forEach((l, i) => {
    for (const message of state.saveProblems) {
      const prefix = `Layer ${l.name}, key `;
      if (message.startsWith(prefix)) found.add(`${i}:${parseInt(message.slice(prefix.length), 10)}`);
    }
  });
  return found;
}

function layerSection(i, errorPositions) {
  const info = reachInfo(i);
  return h("section", { class: "layer", "aria-labelledby": `layer-title-${i}` },
    h("div", { class: "layer-head" },
      h("h2", { id: `layer-title-${i}` }, h("span", { class: `swatch ${layerClass(i)}` }), layerName(i)),
      h("span", { class: "layer-how" }, info.text)),
    boardSvg(i, info, errorPositions));
}

function renderStage() {
  if (!state.config) return;
  const body = $("stage-body");
  if (state.view === "versions") {
    body.classList.remove("all-layers");
    replaceKeepingFocus(body, versionsView());
    const log = body.querySelector(".log");
    if (log) log.scrollTop = log.scrollHeight;
    return;
  }
  const active = document.activeElement?.closest?.(".key");
  const refocus = active && body.contains(active) ? [active.dataset.layer, active.dataset.pos] : null;
  const scroll = [body.scrollTop, body.scrollLeft];

  const layers = state.view === "layers"
    ? state.config.layers.slice(0, 3).map((_, i) => i)
    : [Number(state.view.split("-")[1])];
  const errors = problemPositions();
  body.classList.toggle("all-layers", state.view === "layers");
  body.replaceChildren(
    ...[
      state.picking !== null ? h("div", { class: "pick-bar" },
        `Click two to four keys to add or remove them from “${state.config.combos[state.picking]?.name || "this combo"}”.`,
        h("button", { type: "button", onclick: () => { state.picking = null; renderPanel(); renderStage(); } }, "Finish choosing keys")) : null,
      h("div", { class: "legend-line" },
        state.baseline ? h("span", null, h("span", { class: "dot" }), `Changed from ${state.baseline.name}`) : null,
        h("span", null, h("span", { class: "dot own" }), "Has its own timing"),
        h("span", null, "Coloured outline: key you hold to be on that layer"),
        h("span", null, "Dashed: transparent"),
        h("span", null, h("span", { class: "corner" }), "Worth checking")),
      ...layers.map((i) => layerSection(i, errors)),
    ].filter(Boolean));
  [body.scrollTop, body.scrollLeft] = scroll;
  if (refocus) body.querySelector(`.key[data-layer="${refocus[0]}"][data-pos="${refocus[1]}"]`)?.focus({ preventScroll: true });
}

function activateKey(node) {
  const layer = Number(node.dataset.layer), pos = Number(node.dataset.pos);
  if (state.picking !== null) {
    const chosen = state.config.combos[state.picking].positions;
    if (!chosen.includes(pos) && chosen.length >= MAX_COMBO_KEYS) return;
    edit((c) => {
      const combo = c.combos[state.picking];
      combo.positions = combo.positions.includes(pos)
        ? combo.positions.filter((p) => p !== pos)
        : [...combo.positions, pos].sort((a, b) => a - b);
    });
    return;
  }
  if (!state.selected || state.selected.pos !== pos || state.selected.layer !== layer) {
    state.search = "";
    state.group = null;
    state.lastUndoTag = null;
  }
  state.selected = { layer, pos };
  state.panel = "key";
  renderPanel();
  renderStage();
  $("panel-body").scrollTop = 0;
}

/* Arrow keys follow the keyboard's rows and columns, not screen angles. */
const KEY_ROWS = [
  [0, 1, 2, 3, 4, 5, 6, 7, 8, 9],
  [10, 11, 12, 13, 14, 15, 16, 17, 18, 19],
  [20, 21, 22, 23, 24, 25, 26, 27, 28, 29, 30, 31],
  [32, 33, 34, 35, 36, 37],
];
const FIRST_COLUMN = [0, 0, -1, 2];
function neighbour(pos, direction) {
  const row = KEY_ROWS.findIndex((r) => r.includes(pos));
  const index = KEY_ROWS[row].indexOf(pos);
  if (direction === "ArrowLeft" || direction === "ArrowRight") {
    return KEY_ROWS[row][index + (direction === "ArrowLeft" ? -1 : 1)] ?? null;
  }
  const target = row + (direction === "ArrowUp" ? -1 : 1);
  if (!KEY_ROWS[target]) return null;
  const wanted = FIRST_COLUMN[row] + index - FIRST_COLUMN[target];
  return KEY_ROWS[target][Math.max(0, Math.min(KEY_ROWS[target].length - 1, wanted))];
}

function bindStageEvents() {
  const body = $("stage-body");
  body.addEventListener("click", (e) => {
    const node = e.target.closest(".key");
    if (node) activateKey(node);
  });
  body.addEventListener("keydown", (e) => {
    const node = e.target.closest?.(".key");
    if (!node) return;
    if (e.key === "Enter" || e.key === " ") { e.preventDefault(); activateKey(node); return; }
    if (!e.key.startsWith("Arrow")) return;
    e.preventDefault();
    const next = neighbour(Number(node.dataset.pos), e.key);
    if (next === null) return;
    const target = node.parentNode.querySelector(`.key[data-pos="${next}"]`);
    node.setAttribute("tabindex", "-1");
    target.setAttribute("tabindex", "0");
    target.focus();
  });
}

/* ---------- versions ---------- */

function halfSummary(side) {
  const flash = state.status?.lastFlashed?.[side];
  const known = flash && !flash.unknown ? state.builds.find((b) => b.id === flash.buildId) : null;
  const name = !flash ? "Not flashed from here" : flash.unknown ? "Unknown, flash again" : known?.name ?? flash.name;
  const types = flash && !flash.unknown && flash.buildId !== "stock" ? flash.firmwareName ?? known?.firmwareName : null;
  return h("div", { class: "half", id: `half-${side}` },
    h("span", null, side === "left" ? "Left half" : "Right half"),
    h("strong", null, name),
    types && types !== name ? h("span", { class: "types" }, `types: ${types}`) : null,
    h("span", null, !flash ? "The app has no record for this half"
      : flash.unknown ? `The flash on ${fmtTime(flash.at)} was not confirmed`
      : `Flashed ${fmtTime(flash.at)}`));
}

/* The two ZMK versions (original and built here) may not talk to each other. */
function halvesWarning() {
  const kind = (side) => {
    const f = state.status?.lastFlashed?.[side];
    if (!f) return "unrecorded";
    if (f.unknown) return "unknown";
    return f.buildId === "stock" ? "stock" : "build";
  };
  const sides = ["left", "right"];
  const built = sides.filter((side) => kind(side) === "build");
  if (built.length !== 1) return null;
  const other = sides.find((side) => side !== built[0]);
  const is = { stock: "on the original firmware", unrecorded: "not recorded as flashed from here", unknown: "in an unknown state" }[kind(other)];
  return h("p", { class: "note", id: "halves-warning", role: "status" },
    `The ${built[0]} half runs a version built here, but the ${other} half is ${is}. The halves may not connect to each other: flash the ${other} half with the same version.`);
}

function buildCard(b) {
  const busy = b.status === "building" || b.status === "queued";
  const statusText = { queued: "Waiting to build", building: "Building", succeeded: "Ready", failed: "Build failed" }[b.status];
  const flashedOn = ["left", "right"].filter((side) => state.status?.lastFlashed?.[side]?.buildId === b.id);
  const renaming = state.renaming === b.id;
  const watching = state.watching === b.id;

  const head = renaming
    ? h("form", { class: "row", onsubmit: async (e) => {
        e.preventDefault();
        const name = $(`rename-${b.id}`).value.trim();
        if (!VERSION_RE.test(name)) { $(`rename-error-${b.id}`).textContent = "Use 1 to 32 letters, numbers, spaces, dots, underscores or hyphens."; return; }
        try {
          await api("PATCH", `/api/builds/${encodeURIComponent(b.id)}`, { name });
          state.renaming = null;
          await refreshAfterVersionChange();
        } catch (err) { $(`rename-error-${b.id}`).textContent = err.message; }
      } },
      h("input", { type: "text", id: `rename-${b.id}`, value: b.name, maxlength: 32, "aria-label": "New name" }),
      h("button", { type: "submit" }, "Save name"),
      h("button", { type: "button", onclick: () => { state.renaming = null; renderStage(); } }, "Cancel"),
      h("p", { class: "field-error", id: `rename-error-${b.id}`, role: "alert" }),
      h("p", { class: "help" }, `The keyboard will still type “${b.firmwareName}”.`))
    : h("div", { class: "build-head" },
        h("h3", null, b.name),
        h("span", { class: `build-meta status-${b.status}` }, statusText),
        b.createdAt && !b.stock ? h("span", { class: "build-meta" }, fmtTime(b.createdAt)) : null,
        flashedOn.length ? h("span", { class: "build-meta" }, `On your ${flashedOn.join(" and ")} half`) : null);

  const actions = h("div", { class: "row" });
  if (b.status === "succeeded") {
    actions.append(
      h("button", { type: "button", id: `flash-l-${b.id}`, class: b.stock ? null : "primary", onclick: () => openFlash(b, "left") }, "Flash left"),
      h("button", { type: "button", id: `flash-r-${b.id}`, onclick: () => openFlash(b, "right") }, "Flash right"));
  }
  if (!b.stock && !busy) {
    actions.append(h("button", { type: "button", id: `restore-${b.id}`, onclick: () => restoreBuild(b) }, "Restore to editor"));
  }
  if (!b.stock) {
    actions.append(h("button", { type: "button", id: `log-${b.id}`, "aria-expanded": String(watching), onclick: () => {
      if (watching) { state.watching = null; state.watchData = null; renderStage(); }
      else { state.watching = b.id; state.watchData = null; renderStage(); pollBuild(); }
    } }, watching ? "Hide log" : "Show log"));
  }
  actions.append(h("span", { class: "spacer" }));
  if (b.status === "succeeded") {
    for (const side of ["left", "right"]) {
      actions.append(h("a", { class: "button", href: `/api/builds/${encodeURIComponent(b.id)}/files/${side}.uf2`, download: true }, `Download ${side}`));
    }
  }
  if (!b.stock && !busy) {
    actions.append(
      h("button", { type: "button", id: `ren-${b.id}`, class: "quiet", onclick: () => { state.renaming = b.id; renderStage(); $(`rename-${b.id}`).focus(); } }, "Rename"),
      h("button", { type: "button", id: `del-${b.id}`, class: "quiet danger", onclick: () => deleteBuild(b) }, "Delete"));
  }

  return h("article", { class: "build-card" },
    head,
    b.stock ? h("p", { class: "help" }, "The firmware that came with the repository. Flash it to both halves to go back to where you started.") : null,
    !b.stock && b.firmwareName !== b.name ? h("p", { class: "help" }, `The keyboard types “${b.firmwareName}”.`) : null,
    b.error ? h("p", { class: "field-error" }, b.error) : null,
    actions,
    watching ? h("pre", { class: "log", tabindex: "0", "aria-label": "Build log" },
      state.watchData ? state.watchData.log || "No output yet." : "Loading log") : null);
}

function versionsView() {
  return h("div", { class: "versions" },
    h("div", { class: "flashed" }, halfSummary("left"), halfSummary("right")),
    halvesWarning(),
    h("p", { class: "help" }, "This is what the app last flashed. To check the keyboard itself, press the version key on ADJ in a text field. Keymap and timing changes only need the left half, except the first time, when both halves need the new firmware."),
    h("h2", null, "Versions"),
    state.builds.some((b) => !b.stock) ? null : h("p", { class: "help" }, "No versions built yet. Name one at the top and select Build firmware."),
    state.builds.map(buildCard));
}

async function restoreBuild(b) {
  const ok = await confirmDialog(`Restore “${b.name}” to the editor?`,
    "Your draft is replaced with this version's keymap and timing. You can undo it until you close the page. Nothing is flashed.", "Restore");
  if (!ok) return;
  try {
    clearTimeout(saveTimer);
    if (saving) await saving;
    const res = await api("POST", `/api/builds/${encodeURIComponent(b.id)}/restore`);
    state.undo.push(JSON.stringify(state.config));
    state.lastUndoTag = null;
    state.config = res.config;
    state.save = "saved";
    state.saveProblems = [];
    state.selected = null;
    state.openCombo = null;
    state.view = "layers";
    renderAll();
  } catch (err) {
    if (state.save !== "saved") scheduleSave(); // the pending autosave was cancelled above
    showError(err);
  }
}

async function deleteBuild(b) {
  const ok = await confirmDialog(`Delete “${b.name}”?`, "Its firmware files, saved keymap and log are removed. The keyboard is not touched.", "Delete version");
  if (!ok) return;
  try {
    await api("DELETE", `/api/builds/${encodeURIComponent(b.id)}`);
    if (state.watching === b.id) { state.watching = null; state.watchData = null; }
    await refreshAfterVersionChange();
  } catch (err) { showError(err); }
}

let pollTimer = null;
async function pollBuild() {
  clearTimeout(pollTimer);
  const id = state.watching ?? state.builds.find((b) => b.status === "building" || b.status === "queued")?.id;
  if (!id) return;
  try {
    const data = await api("GET", `/api/builds/${encodeURIComponent(id)}`);
    if (state.watching === id) state.watchData = data;
    const known = state.builds.find((b) => b.id === id);
    const otherRunning = state.builds.some((b) => b.id !== id && (b.status === "building" || b.status === "queued"));
    if (otherRunning || (known && known.status !== data.status)) await refreshBuilds();
    if (state.view === "versions" && !state.renaming) renderStage();
    renderTop();
  } catch (err) {
    if (err.status === 404) { state.watching = null; return; }
  }
  if (state.builds.some((b) => b.status === "building" || b.status === "queued")) {
    // Keep following the running build even if its log is hidden.
    pollTimer = setTimeout(pollBuild, 1500);
  }
}

async function refreshBuilds() {
  state.builds = await api("GET", "/api/builds");
}

async function refreshBaseline() {
  const original = state.presets.find((p) => p.id === "current");
  const flash = state.status?.lastFlashed?.left;
  state.baseline = original ? { config: original.config, name: "your original firmware" } : null;
  if (flash && flash.buildId !== "stock" && state.builds.some((x) => x.id === flash.buildId)) {
    try {
      const data = await api("GET", `/api/builds/${encodeURIComponent(flash.buildId)}`);
      if (data.config) state.baseline = { config: data.config, name: `${flash.name} (on the left half)` };
    } catch { /* the flashed build was deleted: keep comparing with the original */ }
  }
}

async function refreshAfterVersionChange() {
  [state.status] = await Promise.all([api("GET", "/api/status"), refreshBuilds()]);
  await refreshBaseline();
  renderTop();
  renderStage();
}

/* ---------- dialogs ---------- */

function confirmDialog(title, text, okLabel) {
  const dialog = $("confirm-dialog");
  $("confirm-title").textContent = title;
  $("confirm-text").textContent = text;
  $("confirm-ok").textContent = okLabel;
  dialog.returnValue = "";
  dialog.showModal();
  $("confirm-cancel").focus();
  return new Promise((resolve) => {
    $("confirm-ok").onclick = () => dialog.close("ok");
    $("confirm-cancel").onclick = () => dialog.close("");
    dialog.addEventListener("close", () => resolve(dialog.returnValue === "ok"), { once: true });
  });
}

/* A small drawing of both halves that points at the reset button to double-tap. */
function resetFigure(side) {
  const svg = s("svg", { class: "flash-figure", viewBox: `-4 -22 ${TOTEM.W + 8} ${TOTEM.H + 30}`, role: "img", "aria-label": `The reset button is at the top of the ${side} half, on its inner side.` });
  TOTEM.boards.forEach((d, i) => {
    const dim = (i === 0) !== (side === "left");
    const keys = TOTEM.keys.filter((k) => (k.x < TOTEM.W / 2) === (i === 0));
    svg.append(s("g", { class: dim ? "dim" : "" },
      s("path", { class: "pcb", d }),
      keys.map((k) => s("rect", { class: "key-ghost", x: -23, y: -22, width: 46, height: 44, rx: 4, transform: `translate(${k.x} ${k.y}) rotate(${k.a})` }))));
  });
  const x = side === "left" ? TOTEM.reset.x : TOTEM.W - TOTEM.reset.x;
  svg.append(
    s("rect", { class: "reset-button", x: x - 9, y: TOTEM.reset.y - 5, width: 18, height: 10, rx: 2 }),
    s("circle", { class: "reset-halo", cx: x, cy: TOTEM.reset.y, r: 17 }),
    s("text", { class: "reset-label", x, y: -8, "text-anchor": "middle", fill: "#16191e" }, "reset"));
  return svg;
}

function openFlash(buildInfo, initialSide) {
  const dialog = $("flash-dialog");
  const flow = { side: initialSide, device: null, confirmed: false, busy: false, done: false, error: "" };
  let timer = null;
  let closed = false;

  const render = () => {
    const other = flow.side === "left" ? "right" : "left";
    const connected = Boolean(flow.device?.connected);
    if (flow.done) {
      replaceKeepingFocus(dialog,
        h("h2", { id: "flash-title" }, `Flashed the ${flow.side} half`),
        h("p", { class: "success" }, `“${buildInfo.name}” was copied. The half restarts by itself.`),
        h("p", null, flow.side === "left"
          ? "If this is the first time you flash a version built here, or you are going back to the original, flash the right half too."
          : "If you haven't flashed this version to the left half yet, do that too: the keymap lives there."),
        h("div", { class: "dialog-actions" },
          h("button", { type: "button", id: "flash-other", onclick: () => { Object.assign(flow, { side: other, done: false, confirmed: false, device: null, error: "" }); render(); poll(); } }, `Flash the ${other} half`),
          h("button", { type: "button", id: "flash-close", class: "primary", onclick: () => dialog.close() }, "Done")));
      return;
    }
    replaceKeepingFocus(dialog,
      h("h2", { id: "flash-title" }, `Flash “${buildInfo.name}”`),
      h("fieldset", { class: "side-choice" },
        h("legend", null, "Which half?"),
        ["left", "right"].map((side) => h("label", null,
          h("input", { type: "radio", name: "side", id: `side-${side}`, checked: flow.side === side, disabled: flow.busy,
            onchange: () => { flow.side = side; flow.confirmed = false; flow.error = ""; render(); } }),
          side === "left" ? "Left (holds the keymap)" : "Right"))),
      resetFigure(flow.side),
      h("ol", null,
        h("li", null, `Connect only the ${flow.side} half to the computer running this app, with a USB data cable.`),
        h("li", null, "Double-tap its reset button quickly."),
        h("li", null, "Wait for the drive to show up below.")),
      h("div", { class: connected ? "device found" : "device", role: "status" },
        !flow.device ? "Looking for the bootloader drive"
          : connected ? `Bootloader drive found: ${flow.device.volume}`
          : flow.device.detail || "Waiting for the bootloader drive"),
      h("p", { class: "note" }, "The drive looks the same for both halves, so the app can't tell which one is plugged in. If you flash the wrong file, double-tap reset again and flash the right one."),
      h("p", null, h("label", { class: "check" },
        h("input", { type: "checkbox", id: "flash-confirm", checked: flow.confirmed, disabled: !connected || flow.busy,
          onchange: (e) => { flow.confirmed = e.target.checked; render(); } }),
        h("span", null, `The half plugged in is the ${flow.side} one.`))),
      flow.error ? h("p", { class: "field-error", role: "alert" }, flow.error) : null,
      h("div", { class: "dialog-actions" },
        h("button", { type: "button", id: "flash-cancel", disabled: flow.busy, onclick: () => dialog.close() }, "Cancel"),
        h("button", { type: "button", id: "flash-go", class: "primary", disabled: !connected || !flow.confirmed || flow.busy, onclick: go },
          flow.busy ? "Flashing" : `Flash ${flow.side} half`)));
  };

  const poll = async () => {
    clearTimeout(timer);
    if (closed || flow.done) return;
    if (!flow.busy) {
      let device;
      try { device = await api("GET", "/api/device"); }
      catch (err) { device = { connected: false, volume: null, detail: err.message }; }
      if (closed) return;
      if (!same(device, flow.device)) {
        // A different or reconnected drive needs a fresh confirmation.
        if (!device.connected || device.volume !== flow.device?.volume) flow.confirmed = false;
        flow.device = device;
        render();
      }
    }
    timer = setTimeout(poll, 1000);
  };

  const go = async () => {
    flow.busy = true;
    flow.error = "";
    render();
    try {
      await api("POST", `/api/builds/${encodeURIComponent(buildInfo.id)}/flash`, { side: flow.side });
      flow.done = true;
      await refreshAfterVersionChange();
    } catch (err) {
      flow.error = [err.message, ...err.details].join(" ");
      flow.confirmed = false;
      // A flash that failed part-way leaves that half "unknown": show it straight away.
      try { await refreshAfterVersionChange(); } catch { /* the flash error is already shown */ }
    }
    flow.busy = false;
    if (!closed) { render(); if (!flow.done) poll(); }
  };

  dialog.oncancel = (e) => { if (flow.busy) e.preventDefault(); };
  dialog.addEventListener("close", () => { closed = true; clearTimeout(timer); }, { once: true });
  render();
  dialog.showModal();
  poll();
}

function showError(err) {
  const banner = $("banner");
  banner.hidden = false;
  banner.dataset.fatal = "1";
  banner.replaceChildren([err.message, ...(err.details || [])].join(" "), " ",
    h("button", { type: "button", onclick: () => { delete banner.dataset.fatal; banner.hidden = true; renderTop(); } }, "Dismiss"));
}

/* ---------- start ---------- */

function renderAll() {
  renderTop();
  renderPanel();
  renderStageTabs();
  renderStage();
}

async function start() {
  bindStageEvents();
  trackPointer();
  $("build-form").addEventListener("submit", startBuild);
  $("version-name").addEventListener("input", () => { state.nameError = null; renderTop(); });
  $("undo").addEventListener("click", undo);
  document.addEventListener("keydown", (e) => {
    if ($("confirm-dialog").open || $("flash-dialog").open || !state.config) return;
    const typing = e.target.matches?.("input[type=text], input[type=search], input[type=number]");
    if ((e.metaKey || e.ctrlKey) && !e.shiftKey && e.key.toLowerCase() === "z" && !typing) { e.preventDefault(); undo(); }
    if (e.key === "Escape" && !typing && (state.selected || state.picking !== null)) {
      state.selected = null;
      state.picking = null;
      renderPanel();
      renderStage();
    }
  });
  window.addEventListener("beforeunload", (e) => {
    if (!state.config || state.save === "saved") return;
    if (state.save === "pending") {
      fetch("/api/config", { method: "PUT", keepalive: true, headers: { "Content-Type": "application/json" }, body: JSON.stringify({ config: state.config }) });
    }
    if (state.save !== "pending" && state.save !== "saving") e.preventDefault();
  });
  window.addEventListener("focus", async () => {
    if (!state.config) return;
    try { state.status = await api("GET", "/api/status"); renderTop(); } catch { /* shown on next action */ }
  });

  try {
    const [config, catalog, presets, builds, status] = await Promise.all([
      api("GET", "/api/config"), api("GET", "/api/catalog"), api("GET", "/api/presets"),
      api("GET", "/api/builds"), api("GET", "/api/status"),
    ]);
    Object.assign(state, { config: config.config, catalog, presets, builds, status });
    state.config.combos ||= [];
    state.config.conditionalLayers ||= [];
    for (const group of catalog.groups) for (const k of group.keys) if (!state.keyIndex.has(k.code)) state.keyIndex.set(k.code, k);
    await refreshBaseline();
    $("version-name").value = suggestVersionName();
    renderAll();
    const running = state.builds.find((b) => b.status === "building" || b.status === "queued");
    if (running) { state.watching = running.id; pollBuild(); }
  } catch (err) {
    const banner = $("banner");
    banner.hidden = false;
    banner.replaceChildren(`${err.message} `, h("button", { type: "button", onclick: () => location.reload() }, "Reload"));
    $("save-state").textContent = "Not loaded";
  }
}

start();
