// Shared by the manager page (app.js) and the page for this Mac (local.js); each brings its own render().
// All text from the server is inserted with textContent, never as HTML.
"use strict";

const LOCAL = location.pathname.startsWith("/local");   // the page for this Mac only, without a sign-in
const $ = (s) => document.querySelector(s);

function el(tag, props = {}, ...kids) {
  const e = document.createElement(tag);
  for (const [k, v] of Object.entries(props)) {
    if (v === null || v === undefined || v === false) continue;
    if (k === "class") e.className = v;
    else if (k.startsWith("on")) e.addEventListener(k.slice(2), v);
    else e.setAttribute(k, v === true ? "" : String(v));
  }
  for (const c of kids.flat()) {
    if (c === null || c === undefined || c === false) continue;
    e.append(c instanceof Node ? c : document.createTextNode(String(c)));
  }
  return e;
}

async function api(path, body) {
  const opt = body === undefined ? {} : {
    method: "POST",
    headers: { "Content-Type": "application/json", "X-Requested-With": "aemu" },
    body: JSON.stringify(body),
  };
  const r = await fetch((LOCAL ? "/local" : "") + path, { credentials: "same-origin", ...opt });
  if (r.status === 401) { location.href = "/login"; throw new Error("Signed out"); }
  let data = {};
  try { data = await r.json(); } catch { /* not JSON */ }
  if (!r.ok) throw Object.assign(new Error(data.error || `Request failed (${r.status})`), { status: r.status, data });
  return data;
}

let S = null;                      // last /api/status
let jobTimer = null;
let dismissedJob = 0;
const STATE_TEXT = { active: "Running", activating: "Starting", deactivating: "Stopping", failed: "Failed", inactive: "Stopped" };
const stClass = (s) => (s === "active" ? "st-active" : s === "failed" ? "st-failed" : s === "inactive" ? "st-inactive" : "st-busy");
const gb = (mb) => (mb === null || mb === undefined ? "–" : `${(mb / 1024).toFixed(mb < 10240 ? 1 : 0)} GB`);
const busy = () => S && (S.busy || (S.job && S.job.running));

function toast(msg) {
  const t = $("#toast");
  t.textContent = msg;
  t.hidden = false;
  clearTimeout(toast.timer);
  toast.timer = setTimeout(() => (t.hidden = true), 5000);
}

// Pictures live in art.svg; the page's colours reach into them.
function art(name, cls) {
  const ns = "http://www.w3.org/2000/svg", svg = document.createElementNS(ns, "svg"), use = document.createElementNS(ns, "use");
  svg.setAttribute("class", cls);
  svg.setAttribute("aria-hidden", "true");
  use.setAttribute("href", `/art.svg#${name}`);
  svg.append(use);
  return svg;
}
const CREDIT = "The Android robot is reproduced or modified from work created and shared by Google and used according to terms described in the Creative Commons 3.0 Attribution License.";

// ---------------------------------------------------------------- status
async function refresh() {
  try {
    const now = await api("/api/status"), before = S?.manager?.version;
    if (before && now.manager?.version !== before) { location.reload(); return; }   // the app was updated: this page is the old one
    S = now;
    $("#offline").hidden = true;
  } catch (e) {
    $("#offline").hidden = false;
    $("#offline").textContent = e.status === 409 ? e.message : `Can't reach the manager: ${e.message}`;
    if (typeof renderShut === "function") renderShut(e);
    return;
  }
  if (S.job && S.job.running && !jobTimer) watchJob();
  render();
}

function renderJobBanner() {
  const b = $("#job-banner"), j = S.job || {};
  if (S.busy && !j.running) {
    b.hidden = false;
    b.replaceChildren(el("span", {}, "Another change is in progress (started from the terminal or before the manager restarted). Changes are disabled until it ends."));
    return;
  }
  if (!j.id || j.id === dismissedJob) { b.hidden = true; return; }
  b.hidden = false;
  const mins = Math.round((Date.now() / 1000 - j.started) / 60);
  const last = (watchJob.last?.id === j.id && watchJob.last.output || "").trim().split("\n").pop();
  const state = j.running ? (mins ? `running ${mins} min` : "running") : j.code === 0 ? "done" : "failed";
  b.replaceChildren(
    el("strong", { class: j.running ? "st-busy" : j.code === 0 ? "st-active" : "st-failed" }, `${j.title}: ${state}`),
    el("span", { class: "grow small muted" }, last || ""),
    btn("Show output", jobDialog), j.running ? null : btn("Dismiss", () => { dismissedJob = j.id; render(); }, "btn btn-quiet"));
}

const btn = (label, onclick, cls = "btn", extra = {}) => el("button", { class: cls, type: "button", onclick, ...extra }, label);
const deviceAction = (inst, action, extra = {}) => () => doAction({ action, name: inst.name, ...extra });

let logLines = Number(localStorage.getItem("aemu.logLines")) || 200;

// Copies text to the clipboard (the manager is HTTPS, so the Clipboard API is allowed).
async function copyText(text, what) {
  try { await navigator.clipboard.writeText(text); toast(`${what} copied to the clipboard.`); }
  catch { toast(`Couldn't copy ${what.toLowerCase()}: use Download instead.`); }
}

function downloadText(text, filename) {
  const url = URL.createObjectURL(new Blob([text], { type: "text/plain" }));
  const a = el("a", { href: url, download: filename });
  document.body.append(a); a.click(); a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

const stamp = () => new Date().toISOString().slice(0, 16).replace(/[:T]/g, "-");

function textTools(getText, name, what) {
  return [
    btn("Copy", () => copyText(getText(), what), "btn btn-quiet"),
    btn("Download", () => downloadText(getText(), `${name}-${stamp()}.txt`), "btn btn-quiet"),
  ];
}

function logDialog(inst) {
  const body = el("div", {});
  const lines = el("select", { "aria-label": "Log lines", onchange: (e) => {
    logLines = Number(e.target.value); localStorage.setItem("aemu.logLines", String(logLines)); loadLogs(inst, body);
  } }, [200, 1000, 2000].map((n) => el("option", { value: n, selected: n === logLines }, `${n} lines`)));
  dialog(`Log of ${inst.name}`, [el("div", { class: "row wrap" }, lines, btn("Refresh", () => loadLogs(inst, body), "btn btn-quiet"),
    ...textTools(() => body.textContent, `${inst.name}-log`, "Log")), body], null, null, { wide: true });
  loadLogs(inst, body);
}

function jobDialog() {
  dialog(S.job?.title || "Output", [el("pre", { class: "log", id: "job-log" }, jobText()),
    el("div", { class: "row" }, ...textTools(jobText, "job-output", "Output"))], null, null, { wide: true });
}

async function loadLogs(inst, body) {
  if (!body.firstChild) body.append(el("pre", { class: "log" }, "Loading…"));
  try {
    const r = await api(`/api/logs?name=${encodeURIComponent(inst.name)}&lines=${logLines}`);
    const pre = el("pre", { class: "log" }, r.output || "(no log lines yet)");
    body.replaceChildren(pre);
    pre.scrollTop = pre.scrollHeight;
  } catch (e) {
    body.replaceChildren(el("pre", { class: "log" }, `Couldn't load logs: ${e.message}`));
  }
}

async function diagnostics(how) {
  toast("Collecting diagnostics…");
  try {
    const text = (await api("/api/diagnostics")).output || "";
    if (how === "copy") await copyText(text, "Diagnostics");
    else downloadText(text, `android-emu-diagnostics-${stamp()}.txt`);
  } catch (e) { toast(`Couldn't collect diagnostics: ${e.message}`); }
}

// ---------------------------------------------------------------- jobs
function jobText() {
  return (watchJob.last && watchJob.last.output) || "No job output yet.";
}

async function watchJob() {
  clearTimeout(jobTimer);
  try {
    const j = await api("/api/job");
    watchJob.last = j;
    const pre = $("#job-log");
    if (pre) {
      const atBottom = pre.scrollTop + pre.clientHeight >= pre.scrollHeight - 20;
      pre.textContent = j.output || "…";
      if (atBottom) pre.scrollTop = pre.scrollHeight;
    }
    if (S) { S.job = j; renderJobBanner(); }
    if (j.running) { jobTimer = setTimeout(watchJob, 1500); return; }
  } catch { /* the manager may have restarted */ }
  jobTimer = null;
  refresh();
}

async function doAction(body) {
  try {
    const r = await api("/api/action", body);
    if (r.job) { dismissedJob = 0; watchJob(); }
    else if (body.action === "keyboard") toast(`${body.name}: on-screen keyboard ${body.show ? "on until it next starts" : "off"}.`);
    else if (body.action === "animations") toast(`${body.name}: animations ${body.on ? "on" : "off"}.`);
    else if (body.action === "autostart") toast(`${body.name} starts ${body.on ? "when you log in to this Mac" : "only when you start it"}.`);
    else if (body.action === "rotate") { /* the picture shows it */ }
    else if (body.action === "profile") toast(`${body.name} now uses the ${body.profile} network profile.`);
    else if (body.action === "dns") toast(`Force internal DNS is ${body.dns === "network" ? "on" : "off"}. Devices use it from their next start.`);
    else if (body.action === "login") toast(`This page ${body.on ? "is there whenever you log in to this Mac" : "no longer starts by itself. It keeps running for now"}.`);
    else if (body.action === "shortcut") toast(body.on ? "The shortcut is on the Desktop." : "The shortcut is gone from the Desktop.");
    else if (body.action === "display") toast(`Display updated on ${body.name}.`);
    else toast(`${body.action} ${body.name}: done`);
  } catch (e) {
    toast(e.message);
    refresh();
    return false;
  }
  refresh();
  return true;
}

// ---------------------------------------------------------------- dialogs
function dialog(title, fields, submitLabel, onSubmit, { danger = false, wide = false } = {}) {
  const dlg = $("#dlg");
  dlg.className = wide ? "wide" : "";
  const err = el("p", { class: "error", role: "alert", hidden: true });
  const form = el("form", { class: "dlg-body", method: "dialog" },
    el("h2", { id: "dlg-title" }, title), ...fields, err,
    el("div", { class: "dlg-actions" },
      el("button", { class: "btn", type: "button", onclick: () => dlg.close() }, submitLabel ? "Cancel" : "Close"),
      submitLabel ? el("button", { class: danger ? "btn btn-danger-confirm" : "btn btn-primary", type: "submit" }, submitLabel) : null));
  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    err.hidden = true;
    // A step may open the next dialog (password, then QR code, then recovery codes): close only if this one is still showing.
    try { await onSubmit(new FormData(form)); if (form.isConnected) dlg.close(); }
    catch (x) { err.textContent = x.message; err.hidden = false; }
  });
  dlg.replaceChildren(form);
  if (!dlg.open) dlg.showModal();
  form.querySelector("input, select")?.focus();
}

function field(label, input, hint) {
  const id = `f-${input.getAttribute("name")}`;
  input.id = id;
  return el("div", { class: "field" }, el("label", { for: id }, label), input, hint ? el("p", { class: "hint" }, hint) : null);
}

// What Android can reach (src/macos/netfilter.c enforces it).
const NET_PROFILES = [
  ["home", "Home LAN", "this LAN and the internet", "At home"],
  ["outside", "Outside", "the internet only. This LAN needs a VPN app", "Out and about"],
  ["restricted", "Restricted", "websites only. VPNs that need UDP can't connect", "On hotel Wi-Fi"],
  ["offline", "Offline", "nothing at all", "Off the grid"],
];
const profileOf = (i) => NET_PROFILES.find(([id]) => id === i.profile) || NET_PROFILES[0];

// CPU cores a device gets: 1 up to this Mac's cores. Takes effect when the device (re)starts.
function coresField(cur) {
  const max = Math.max(1, (S.host || {}).cores || 4);
  return field("CPU cores", el("input", { name: "cores", type: "number", min: 1, max, value: Math.min(max, cur || 4) }),
    `Of this Mac's ${max}. More cores help when the device is busy; devices running together share them.`);
}

const isChromebook = (i) => i?.type === "chromebook";
const memoryField = (cur) => field("Memory (GB)", el("input", { name: "memory", type: "number", min: 3, max: 64, value: cur || 4 }), "4 is enough for a browser with a few tabs. Android apps need 6, and 8 is better.");
// Android on a Chromebook. Ticking it raises the numbers beside it to what Android needs; unticking puts them back.
const ANDROID_NEEDS = { memory: 8, size: 24 };   // GB. It also runs with 6 and 16
function androidField(on, hint) {
  const was = {};
  const tick = el("input", { type: "checkbox", name: "android_apps", value: "1", checked: on, onchange: () => {
    for (const [name, good] of Object.entries(ANDROID_NEEDS)) {
      const box = tick.form?.elements[name];
      if (!box) continue;
      if (tick.checked && Number(box.value) < good) { was[name] = box.value; box.value = good; }
      else if (!tick.checked && was[name] && Number(box.value) === good) box.value = was[name];
    }
  } });
  return el("div", { class: "field" }, el("label", { class: "check" }, tick, "Android apps and Play Store"), el("span", { class: "hint" }, hint));
}
const wantsAndroid = (f) => f.get("android_apps") === "1";

function editDialog(inst) {
  if (isChromebook(inst)) {
    dialog(`Hardware and Android apps of ${inst.name}`, [memoryField(inst.memory_gb), coresField(inst.cores),
      inst.debian ? el("p", { class: "hint" }, "This Chromebook was made with an older Linux that can't run Android apps. A reset can add them.")
        : androidField(inst.android_apps, inst.android_apps ? "Turning them off keeps the apps and their data, for when you turn them on again."
          : "Runs Android 13 inside this Chromebook. The first time downloads about 1.3 GB."),
      el("p", { class: "hint" }, `Storage stays ${inst.size_gb} GB: it can only change with a reset. Saving restarts the Chromebook if it is running.`)],
    "Save", (f) => doAction({ action: "change", name: inst.name, memory: f.get("memory"), cores: f.get("cores"), ...(inst.debian ? {} : { android_apps: wantsAndroid(f) }) }));
    return;
  }
  dialog(`Edit ${inst.name}`, [
    inst.booted ? el("p", { class: "hint" }, `Storage stays ${inst.size_gb} GB: it can only change with a factory reset.`)
      : field("Android storage (GB)", el("input", { name: "size", type: "number", min: 2, max: 512, value: inst.size_gb })),
    coresField(inst.cores),
    el("p", { class: "hint" }, "Saving restarts the device cleanly."),
  ], "Save and restart", (f) => doAction({ action: "change", name: inst.name, size: f.get("size"), cores: f.get("cores") }));
}

function displayDialog(inst) {
  let saved = {};
  try { saved = JSON.parse(localStorage.getItem(`aemu.disp.${inst.name}`) || "{}"); } catch { saved = {}; }
  const dOpts = [
    ["reset", "Default (reset — native DPI)"],
    ["240", "Spacious (240 dpi — ~33% more room)"],
    ["213", "Compact (213 dpi — desktop-like)"],
    ["180", "Extra compact (180 dpi)"],
    ["360", "Large (360 dpi)"],
  ];
  const sOpts = [
    ["reset", "Default (reset — native resolution)"],
    ["1920x1200", "1920×1200 (16:10)"],
    ["2560x1600", "2560×1600 (16:10 WQXGA)"],
    ["1920x1080", "1920×1080 (16:9 Full HD)"],
    ["2560x1440", "2560×1440 (16:9 QHD)"],
  ];
  const mkSel = (name, opts, cur) => el("select", { name }, opts.map(([v, t]) => el("option", { value: v, selected: v === (cur || "reset") }, t)));
  dialog(`Display for ${inst.name}`, [
    field("UI scale (DPI)", mkSel("density", dOpts, saved.density), "Lower DPI fits more content on screen without blurring text."),
    field("Resolution", mkSel("size", sOpts, saved.size), "Applies immediately without restarting Android."),
  ], "Apply", (f) => {
    const density = f.get("density"), size = f.get("size");
    localStorage.setItem(`aemu.disp.${inst.name}`, JSON.stringify({ density, size }));
    return doAction({ action: "display", name: inst.name, density, size });
  });
}

function safeGithubUrl(u) {
  if (typeof u !== "string") return null;
  try {
    const parsed = new URL(u);
    return parsed.protocol === "https:" && parsed.hostname === "github.com" ? parsed.href : null;
  } catch {
    return null;
  }
}

function fmtChecked(ts) {
  if (!ts) return "Not checked yet";
  const mins = Math.max(0, Math.round((Date.now() / 1000 - ts) / 60));
  if (mins < 1) return "Checked just now";
  if (mins < 60) return `Checked ${mins} min ago`;
  const hrs = Math.round(mins / 60);
  return hrs < 48 ? `Checked ${hrs} h ago` : `Checked ${new Date(ts * 1000).toLocaleDateString()}`;
}

// Release notes from GitHub, as page elements: headings, lists, **bold**, `code` and links. Only text goes in, never HTML,
// and a link has to be https; anything else stays as it was written.
function noteText(text) {
  return text.split(/(\*\*[^*]+\*\*|`[^`]+`|\[[^\]]+\]\([^)\s]+\))/).filter(Boolean).map((part) => {
    if (part.startsWith("**") && part.length > 4) return el("strong", {}, noteText(part.slice(2, -2)));
    if (part.startsWith("`") && part.length > 2) return el("code", {}, part.slice(1, -1));
    const link = /^\[([^\]]+)\]\((.+)\)$/.exec(part);
    if (!link) return part;
    return link[2].startsWith("https://") ? el("a", { href: link[2], target: "_blank", rel: "noopener noreferrer" }, link[1]) : link[1];
  });
}

function releaseNotes(markdown) {
  const out = [];
  let list = null, last = null;      // the open list, and the lines of the open paragraph or list item
  const close = () => { if (last) last.node.append(...noteText(last.lines.join(" ")).flat()); last = null; };
  for (const raw of markdown.split(/\r?\n/)) {
    const line = raw.trim(), head = /^#{1,6}\s+(.+)$/.exec(line), item = /^[-*]\s+(.+)$/.exec(line);
    if (!line) { close(); list = null; continue; }
    if (head) { close(); list = null; out.push(el("h4", {}, noteText(head[1]))); continue; }
    if (item) {
      close();
      if (!list) out.push(list = el("ul", {}));
      last = { node: el("li", {}), lines: [item[1]] };
      list.append(last.node);
      continue;
    }
    if (!last) { last = { node: el("p", {}), lines: [] }; out.push(last.node); }
    last.lines.push(line);
  }
  close();
  return out;
}

const updateAppDialog = (latest) => dialog("Update this app", [
  el("p", {}, `Downloads v${latest} from GitHub, checks it against the release's SHA-256 list, and installs it on the Mac.`),
  el("p", { class: "hint" }, "This page reconnects in a moment. Running devices keep running."),
], "Update this app", () => doAction({ action: "update-app" }));

function updateAppCard(app) {
  const link = safeGithubUrl(app.url), repo = safeGithubUrl((S?.manager || {}).repo);
  const status = app.available
    ? el("span", { class: "mono small st-busy" }, `v${app.current} -> v${app.latest}`)
    : app.error
      ? el("span", { class: "small muted" }, `v${app.current} · ${app.error}`)
      : el("span", { class: "mono small st-active" }, `v${app.current} · up to date`);
  const apply = btn("Update this app…", () => updateAppDialog(app.latest), "btn");
  apply.disabled = !app.available || busy();
  return el("div", { class: "update-card" },
    el("div", { class: "update-head" }, el("strong", {}, "Android emulator manager"), apply),
    el("p", { class: "small muted" }, "This app: the web page you are on and the program behind it. It comes from ",
      repo ? el("a", { href: repo, target: "_blank", rel: "noopener" }, `GitHub, ${new URL(repo).pathname.slice(1)}`) : "GitHub", "."),
    status,
    app.notes ? el("section", { class: "notes", tabindex: "0", "aria-label": `Release notes of v${app.latest}` },
      el("h3", {}, `What's ${app.available ? "new " : ""}in v${app.latest}`), ...releaseNotes(app.notes)) : null,
    link ? el("p", { class: "small" }, el("a", { href: link, target: "_blank", rel: "noopener" }, `v${app.latest} on GitHub`)) : null);
}

function updateSdkCard(sdk, newer) {
  const restart = el("input", { type: "checkbox" });
  const apply = btn("Update Android SDK", () => doAction({ action: "update-sdk", restart: restart.checked }), "btn");
  apply.disabled = !sdk.available || busy();
  const rows = (sdk.installed || []).map((c) => el("li", { class: "mono small" },
    c.available ? [c.id, " ", el("span", { class: "st-busy" }, `${c.version} -> ${c.available}`)] : `${c.id} ${c.version}`));
  const body = sdk.error
    ? el("p", { class: "small muted" }, sdk.error)
    : rows.length
      ? el("ul", { class: "list" }, rows)
      : el("p", { class: "small muted" }, "No SDK packages listed.");
  return el("div", { class: "update-card" },
    el("div", { class: "update-head" }, el("strong", {}, "Android components"), apply),
    body,
    newer.length ? el("ul", { class: "list" }, newer.map((x) => el("li", { class: "small" }, `${x.device} has ${x.has}; ${x.newest} is out. Upgrade it from its details.`))) : null,
    sdk.available ? el("label", { class: "check" }, restart, "Restart running devices after update") : null);
}

function updateBooksCard(books) {
  return el("div", { class: "update-card" }, el("div", { class: "update-head" }, el("strong", {}, "Chromebooks")),
    el("ul", { class: "list" }, books.map((x) => {
      const waiting = [x.chromeos_new ? `ChromeOS ${x.chromeos_new} is out` : "", x.linux_updates ? `${x.linux_updates} Linux update${x.linux_updates === 1 ? "" : "s"} waiting` : ""].filter(Boolean);
      return el("li", { class: "small" }, `${x.device} has ${x.chromeos}. `, waiting.length ? el("span", { class: "st-busy" }, `${waiting.join(", ")}. `) : "Up to date.",
        waiting.length ? "Update it from its details, under Manage." : "");
    })));
}

async function updatesDialog(res) {
  let state = res;
  if (!state) {
    try { state = await api("/api/updates"); } catch (e) { toast(e.message); return; }
  }
  const d = state.data;
  const checkBtn = btn(state.checking ? "Checking…" : "Check now", async () => {
    checkBtn.disabled = true;
    checkBtn.textContent = "Checking…";
    try {
      const fresh = await api("/api/updates/check", {});
      refresh();
      updatesDialog(fresh);
    } catch (e) {
      toast(e.message);
      checkBtn.disabled = false;
      checkBtn.textContent = "Check now";
    }
  });
  checkBtn.disabled = Boolean(state.checking);
  const cards = d
    ? [updateAppCard(d.app || {}), updateSdkCard(d.sdk || {}, d.newer_android || []), (d.chromebooks || []).length ? updateBooksCard(d.chromebooks) : null]
    : [el("p", { class: "hint" }, state.error || "No update check has finished yet. Select Check now to check GitHub and Google.")];
  dialog("Updates", [
    el("div", { class: "update-head" }, el("span", { class: "small muted" }, fmtChecked(d?.checked_at)), checkBtn),
    state.error && d ? el("p", { class: "error" }, state.error) : null,
    ...cards,
    el("p", { class: "hint" }, "Checks run once a day in the background. Updates are never installed automatically."),
  ], null, async () => {});
}

// ---------------------------------------------------------------- settings
const WINDOWS = [["minimized", "Minimized to the Dock"], ["hidden", "Hidden: only in the browser"], ["normal", "Open on the desktop"]];

const DNS_WHY = "Turn it on if your network controls DNS: for example, your firewall blocks outside DNS servers, or your own server filters or knows internal names. "
  + "Devices then get only the servers your network hands out, even if this Mac or a VPN on it uses others. Off: devices use whatever this Mac uses.";

function settingsFields() {
  const zones = typeof Intl.supportedValuesOf === "function" ? Intl.supportedValuesOf("timeZone") : [];
  return [
    field("Device windows on the Mac", el("select", { name: "windows" }, WINDOWS.map(([id, label]) =>
      el("option", { value: id, selected: id === S?.settings?.windows }, label))), "How each device's own window starts. The browser view works with all of them."),
    field("Time zone (all devices)", el("input", { name: "tz", value: S?.settings?.tz || "", list: "zones", required: true })),
    el("datalist", { id: "zones" }, zones.map((z) => el("option", { value: z }))),
    el("div", { class: "field" },
      el("label", { class: "check" }, el("input", { type: "checkbox", name: "dns", value: "network", checked: S?.settings?.dns === "network", "aria-describedby": "dns-hint" }), "Force internal DNS"),
      el("p", { class: "hint", id: "dns-hint" }, DNS_WHY)),
    el("div", { class: "field" },
      el("label", { class: "check" }, el("input", { type: "checkbox", name: "notify", value: "on", checked: S?.settings?.notify !== "off" }), "Tell this Mac about new versions"),
      el("p", { class: "hint" }, "One notification for each new version of this app. macOS shows it as coming from Script Editor. Updates never install by themselves.")),
    el("label", { class: "check" }, el("input", { type: "checkbox", name: "restart", value: "1" }), "Restart all devices now to apply it (otherwise at their next start)"),
  ];
}
const saveSettings = (f) => doAction({ action: "settings", tz: f.get("tz"), windows: f.get("windows"), dns: f.get("dns") || "mac", notify: f.get("notify") || "off", restart: f.get("restart") === "1" });
