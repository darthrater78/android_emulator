// Web manager page (see DESIGN.md for the look). Plain JS, no framework; shared parts are in common.js.
"use strict";

let selected = localStorage.getItem("aemu.selected") || "";
let renamed = null;               // {from, to} until the list shows the new name
let viewer = null;                 // { name, handle } of the running screen
let panelOpen = localStorage.getItem("aemu.panel") === null ? innerWidth > 1100 : localStorage.getItem("aemu.panel") === "1";

let lastViewKey = "";
const applyPlain = () => document.body.toggleAttribute("data-plain", localStorage.getItem("aemu.plain") === "1");   // no shapes, no robot
applyPlain();
let viewerFailed = null;          // name of a device whose viewer that failed; not retried until asked

// The page polls every 5 s. The device view is rebuilt only when something it shows
// changed, so the screen and the log panel don't reset on every poll.
function viewKey(inst) {
  if (!inst) return "none";
  const f = ["name", "type", "state", "booted", "size_gb", "serial", "cores", "profile", "snapshots", "version", "keyboard_hidden", "animations_off", "autostart", "memory_gb", "chromeos", "chromeos_new", "linux_updates", "android_apps", "debian"];
  return JSON.stringify([f.map((k) => inst[k]), S.settings?.dns, panelOpen, panelTab, busy()]);
}

function render(force = false) {
  const insts = S.instances || [];
  if (renamed && insts.some((i) => i.name === renamed.to)) {   // it stays the one on screen, and keeps what this browser knows of it
    const display = localStorage.getItem(`aemu.disp.${renamed.from}`);
    if (display) { localStorage.setItem(`aemu.disp.${renamed.to}`, display); localStorage.removeItem(`aemu.disp.${renamed.from}`); }
    if (selected === renamed.from) { selected = renamed.to; localStorage.setItem("aemu.selected", selected); }
    renamed = null;
  }
  if (!insts.find((i) => i.name === selected)) selected = insts[0]?.name || "";
  renderSidebar(insts);
  renderJobBanner();
  renderRescueNote();
  renderUpdateNote();
  const inst = insts.find((i) => i.name === selected);
  document.body.dataset.net = profileOf(inst || {})[0];
  const key = viewKey(inst);
  if (!force && key === lastViewKey) return;
  lastViewKey = key;
  renderDevice(inst);
}

// A new version of this app, until it is installed or put off. "Later" is remembered in this browser, for that version.
let updateNote = null;
function renderUpdateNote() {
  const version = S.updates?.version, n = $("#update-note"), show = version && !busy() && localStorage.getItem("aemu.later") !== version ? version : "";
  if (show === updateNote) return;
  updateNote = show;
  n.hidden = !show;
  if (!show) return;
  n.replaceChildren(el("p", {}, `Version ${version} is available.`),
    btn("What's new", () => updatesDialog()), btn("Update…", () => updateAppDialog(version), "btn btn-primary"),
    btn("Later", () => { localStorage.setItem("aemu.later", version); renderUpdateNote(); }));
}

// Whoever signs in learns that someone used break-glass access on the Mac (aemu --break-glass).
function renderRescueNote() {
  const log = S.rescue_log || [], n = $("#notice");
  n.hidden = !log.length;
  if (!log.length) return;
  n.replaceChildren(el("span", { class: "grow" }, "Break-glass access was used on the Mac: ",
    log.map((x) => `${x.what} (${new Date(x.t * 1000).toLocaleString()})`).join(", "), ". If that wasn't you, change the password under Account."),
  btn("Dismiss", async () => { try { await api("/api/rescue-seen", {}); } catch (e) { toast(e.message); } refresh(); }, "btn btn-quiet"));
}

const TYPE_NAME = { phone: "Phone", tablet: "Tablet", desktop: "Android desktop", chromebook: "ChromeOS (virtual Chromebook)" };

// Line icons, 20 x 20. Everything icon-only also has a label.
const ICONS = {
  phone: "M6 2.5h8v15H6zM9 15h2", tablet: "M2.5 4h15v12h-15zM9 13.5h2", desktop: "M2.5 3.5h15V13h-15zM7 17h6M10 13v4",
  chromebook: "M4 4h12v9H4zM2 16h16", add: "M10 4v12M4 10h12", back: "M13 4 6 10l7 6z", open: "M8 5l5 5-5 5", home: "M10 4a6 6 0 1 0 0 12 6 6 0 0 0 0-12z", recents: "M5 5h10v10H5z",
};
function icon(name) {
  const ns = "http://www.w3.org/2000/svg", svg = document.createElementNS(ns, "svg"), path = document.createElementNS(ns, "path");
  svg.setAttribute("viewBox", "0 0 20 20");
  svg.setAttribute("aria-hidden", "true");
  svg.setAttribute("class", "icon");
  path.setAttribute("d", ICONS[name]);
  svg.append(path);
  return svg;
}

let devicesKey = "", linksKey = "";   // drawn again only when they change, so the keyboard and a hover text keep their place
function renderSidebar(insts) {
  const key = JSON.stringify([selected, insts.map((i) => [i.name, i.type, i.state, i.profile])]);
  if (key !== devicesKey) $("#devices").replaceChildren(...(insts.length ? insts.map((i) => {
    const away = i.state === "active" && i.profile && i.profile !== "home";
    return el("li", {}, el("button", {
      class: "device", type: "button", title: `${i.name}: ${TYPE_NAME[i.type]}`, "aria-current": i.name === selected ? "true" : "false",
      onclick: () => { selected = i.name; retries = 0; viewerFailed = null; localStorage.setItem("aemu.selected", selected); render(); },
    }, art(`device-${i.type}`, `thumb device-${i.type}${i.state === "active" ? "" : " off"}`), el("span", { class: "device-text" }, el("strong", {}, i.name),
      el("span", { class: `small ${away ? "st-busy" : stClass(i.state)}` }, (STATE_TEXT[i.state] || i.state) + (away ? `, ${profileOf(i)[1].toLowerCase()}` : "")))));
  }) : [el("li", { class: "muted small" }, "No devices yet.")]));
  devicesKey = key;
  const h = S.host || {}, m = S.manager || {};
  $("#host").replaceChildren(
    el("span", {}, `Memory, ${gb(h.ram_avail_mb)} of ${gb(h.ram_total_mb)} free`),
    h.ram_total_mb ? el("progress", { class: "meter", max: h.ram_total_mb, value: h.ram_total_mb - (h.ram_avail_mb || 0), "aria-label": "Memory in use" }) : "",
    el("span", {}, `Disk, ${gb(h.disk_free_mb)} of ${gb(h.disk_total_mb)} free`));
  const repo = safeGithubUrl(m.repo);
  const notes = repo && safeGithubUrl(`${repo.replace(/\/$/, "")}/releases/tag/v${encodeURIComponent(m.version || "")}`);
  if (linksKey !== `${repo} ${m.version}`) $("#links").replaceChildren(...[repo ? el("a", { href: repo, target: "_blank", rel: "noopener" }, "GitHub") : null,
    notes ? el("a", { href: notes, target: "_blank", rel: "noopener" }, `Release notes v${m.version}`) : `v${m.version || "?"}`].filter(Boolean));
  linksKey = `${repo} ${m.version}`;
  $("#btn-add").disabled = busy();
  const avail = S.updates?.available || 0;
  $("#btn-updates").replaceChildren(...(avail > 0 ? [el("span", { class: "dot", "aria-hidden": "true" }), `Updates (${avail})`] : ["Updates"]));
}

// ---------------------------------------------------------------- device view
const NAV = [["back", "Back"], ["home", "Home"], ["recents", "Recent apps"]];

// Android's own buttons, in the frame under the screen of phones and tablets. A desktop has its shelf there, so its
// buttons are in the heading.
function navTile(inst, running) {
  if (!running || inst.type === "desktop" || isChromebook(inst)) return null;
  return el("div", { class: "nav-tile", role: "group", "aria-label": "Android buttons" }, NAV.map(([key, label]) =>
    el("button", { class: "btn nav-btn", type: "button", onclick: () => viewer?.handle?.press(key) }, icon(key), el("span", {}, label.split(" ")[0], label.includes(" ") ? el("span", { class: "nav-more" }, ` ${label.split(" ")[1]}`) : null))));
}

// For all devices, but beside the network switch, where people look for it. The link explains it: on hover, focus or tap.
function forceDns(dis) {
  const change = async ({ target }) => { if (!await doAction({ action: "dns", dns: target.checked ? "network" : "mac" })) target.checked = !target.checked; };
  return el("div", { class: "dns" },
    el("label", { class: "check" }, el("input", { type: "checkbox", id: "force-dns", checked: S.settings?.dns === "network", disabled: dis, onchange: change }), "Force internal DNS"),
    el("button", { class: "why", type: "button", "aria-describedby": "dns-tip", onclick: (e) => e.currentTarget.focus(), onkeydown: (e) => { if (e.key === "Escape") e.currentTarget.blur(); } }, "What's this?"),
    el("div", { class: "tip", id: "dns-tip", role: "tooltip" }, el("p", {}, DNS_WHY), el("p", {}, "It is one setting for all devices. A running device uses it after a restart.")));
}

// Where the device is, as far as its network goes, and what's used all the time. Everything else is in the details panel.
function placeHead(inst, running, dis) {
  const press = ([key, label]) => el("button", { class: "btn btn-icon", type: "button", "aria-label": label, title: label,
    onclick: () => viewer?.handle?.press(key) }, icon(key));
  const [now, , text, where] = profileOf(inst);
  return el("header", { class: "place-head" },
    el("div", { class: "place-title" }, el("h2", {}, where), el("p", {}, `${inst.name} reaches ${text}.`)),
    el("div", { class: "segments", role: "group", "aria-label": "Network profile" }, NET_PROFILES.map(([id, label]) =>
      btn(label, deviceAction(inst, "profile", { profile: id }), "btn segment", { disabled: dis, "aria-pressed": id === now ? "true" : "false" }))),
    forceDns(dis),
    el("div", { class: "tools" },
      running && isChromebook(inst) ? [btn("Launcher", () => viewer?.handle?.press("launcher")), btn("All windows", () => viewer?.handle?.press("overview")), inst.android_apps ? btn("Android apps", () => androidAppsDialog(inst)) : null, btn("Full screen", fullScreen)] : null,
      running && !isChromebook(inst) ? [...(inst.type === "desktop" ? NAV.map(press) : []),
        btn(`Keyboard ${inst.keyboard_hidden ? "off" : "on"}`, deviceAction(inst, "keyboard", { show: Boolean(inst.keyboard_hidden) }), "btn",
          { "aria-pressed": inst.keyboard_hidden ? "false" : "true", title: "Android's on-screen keyboard: off whenever a device starts. Typing from your computer always works." }),
        btn("Full screen", fullScreen)] : null,
      btn(panelOpen ? "Hide details" : "Details", () => { panelOpen = !panelOpen; localStorage.setItem("aemu.panel", panelOpen ? "1" : "0"); render(); },
        "btn", { "aria-expanded": panelOpen ? "true" : "false" })));
}

// ---- details panel: power on top, then tabs of rows. Every row looks and works the same: its name, its value now, and
// an arrow if it opens a dialog or a switch if it is on or off.
const PANEL_TABS = [["controls", "Controls"], ["manage", "Manage"], ["info", "Info"]];
let panelTab = localStorage.getItem("aemu.panelTab") || "controls";
if (!PANEL_TABS.some(([id]) => id === panelTab)) panelTab = "controls";

const group = (title, ...rows) => el("section", { class: "group" }, el("h3", {}, title), el("div", { class: "rows" }, ...rows));
const rowText = (label, hint) => el("span", { class: "row-text" }, label, hint ? el("span", { class: "small muted" }, hint) : null);
// Opens a dialog, which the arrow announces.
const openRow = (label, value, onclick, { hint, disabled = false, danger = false } = {}) =>
  el("button", { class: `row-btn${danger ? " row-danger" : ""}`, type: "button", onclick, disabled, "aria-haspopup": "dialog" },
    rowText(label, hint), value ? el("span", { class: "row-value" }, value) : null, icon("open"));
// Does something on the device at once.
const doRow = (label, onclick, hint) => el("button", { class: "row-btn", type: "button", onclick }, rowText(label, hint));
const switchRow = (label, on, onclick, hint) => el("button", { class: "row-btn", type: "button", role: "switch", "aria-checked": on ? "true" : "false", onclick },
  rowText(label, hint), el("span", { class: "row-value" }, on ? "On" : "Off"), el("span", { class: "switch", "aria-hidden": "true" }));
const factRow = (label, value, cls = "") => el("div", { class: "row-btn row-fact" }, rowText(label), el("span", { class: `row-value ${cls}` }, value));

function controlsTab(inst, running, dis) {
  if (!running) return [el("p", { class: "muted small" }, "Start the device to use its controls.")];
  const h = () => viewer?.handle;
  if (isChromebook(inst)) {
    return [group("Open on the Chromebook", doRow("Launcher", () => h()?.press("launcher"), "Its apps and search"),
      doRow("All windows", () => h()?.press("overview"), "Shows every open window, to pick one"),
      inst.android_apps ? openRow("Android apps", null, () => androidAppsDialog(inst), { hint: "The Play Store and the apps from it" }) : null),
      inst.android_apps ? group("Apps", openRow("Install an Android app", null, () => apkDialog(inst), { hint: "From an APK file, or drop one on the screen" })) : null,
      el("p", { class: "muted small" }, "Copy and paste work between this browser and the Chromebook while you use its screen.")];
  }
  return [
    group("Apps", openRow("Install an app", null, () => apkDialog(inst), { hint: "From an APK file, or drop one on the screen" })),
    group("Screen",
      inst.type === "desktop" ? null : doRow("Rotate", deviceAction(inst, "rotate"), "Turns it a quarter, or back"),
      openRow("Size and resolution", null, () => displayDialog(inst)),
      switchRow("Animations", !inst.animations_off, deviceAction(inst, "animations", { on: Boolean(inst.animations_off) }), "Off makes Android feel faster")),
    group("Open on the device",
      doRow("Quick settings", () => h()?.expandSettings(), "Wi-Fi, brightness, airplane mode"),
      doRow("Android settings", () => h()?.openSettings()),
      doRow("Menu key", () => h()?.press("menu"), "For older apps")),
    inst.type === "desktop" ? group("Chrome", openRow("Extensions", null, () => extensionDialog(inst), { disabled: dis, hint: "Add one, or lock it in place" })) : null];
}

const copiesGroup = (inst, dis) => group("Backups and copies",
  openRow("Snapshots", String((inst.snapshots || []).length || "None"), () => snapshotsDialog(inst), { disabled: dis, hint: "Save this state, or go back to one" }),
  openRow("Clone", null, () => cloneDialog(inst), { disabled: dis, hint: "Make a second device from this one" }));

function manageTab(inst, dis) {
  if (isChromebook(inst)) {
    const n = inst.linux_updates, off = dis || inst.state !== "active", first = inst.state === "active" ? null : "Start the Chromebook to update it";
    return [
      nameGroup(inst, dis),
      group("Updates",
        openRow("Linux updates", n ? `${n} waiting` : n === 0 ? "None" : null, () => bookUpdateDialog(inst, "linux"), { disabled: off, hint: first || "Security updates install by themselves" }),
        openRow("ChromeOS", inst.chromeos_new ? "Update" : null, () => bookUpdateDialog(inst, "chromeos"), { disabled: off, hint: inst.chromeos_new ? `${inst.chromeos.replace("ChromeOS ", "")}, a newer tested one is out` : inst.chromeos })),
      group("Chrome", openRow("Extensions", null, () => bookExtensionDialog(inst), { disabled: dis, hint: "Add one by its ID and update URL" })),
      group("Hardware and Android", openRow("Memory, cores and Android apps", null, () => editDialog(inst), { disabled: dis, hint: `${inst.memory_gb} GB, ${inst.cores ?? 4} cores, Android apps ${inst.android_apps ? "on" : "off"}` })),
      group("Starting",
        switchRow("Start with this Mac", inst.autostart, deviceAction(inst, "autostart", { on: !inst.autostart }), "Off: only when you press Start")),
      copiesGroup(inst, dis),
      group("Start over",
        openRow("Reset", null, () => resetDialog(inst), { disabled: dis, danger: true, hint: "Erases its files, settings and extensions" }),
        openRow("Remove", null, () => removeDialog(inst), { disabled: dis, danger: true, hint: "Takes the Chromebook off the list" }))];
  }
  return [
    nameGroup(inst, dis),
    group("Android and hardware",
      openRow("Android version", null, () => upgradeDialog(inst), { disabled: dis, hint: inst.android }),
      openRow("Cores and storage", null, () => editDialog(inst), { disabled: dis, hint: `${inst.cores ?? 4} cores, ${inst.size_gb} GB` })),
    group("Starting",
      switchRow("Start with this Mac", inst.autostart, deviceAction(inst, "autostart", { on: !inst.autostart }), "Off: only when you press Start")),
    copiesGroup(inst, dis),
    group("Start over",
      openRow("Factory reset", null, () => resetDialog(inst), { disabled: dis, danger: true, hint: "Erases its apps, sign-ins and settings" }),
      openRow("Remove", null, () => removeDialog(inst), { disabled: dis, danger: true, hint: "Takes the device off the list" }))];
}

function infoTab(inst, running) {
  return [
    group("Now", factRow("State", STATE_TEXT[inst.state] || inst.state, stClass(inst.state)),
      running ? factRow("Running since", inst.since || "–") : null, running && !isChromebook(inst) ? factRow("Memory in use", gb(inst.mem_mb)) : null,
      factRow("Storage in use", `${gb(inst.data_mb)} of ${inst.size_gb} GB`)),
    group("For support", isChromebook(inst) ? factRow("System", inst.chromeos) : factRow("adb name", inst.serial, "mono"), openRow("Log", null, () => logDialog(inst)))];
}

function pickTab(id, focus) {
  panelTab = id;
  localStorage.setItem("aemu.panelTab", id);
  render();
  if (focus) $(`#tab-${id}`)?.focus();
}

function detailsPanel(inst, running, dis) {
  const act = (a) => deviceAction(inst, a), up = running || inst.state === "activating";
  const at = PANEL_TABS.findIndex(([id]) => id === panelTab);
  const arrows = (e) => {   // as in any row of tabs: arrow keys move, Tab leaves
    const step = { ArrowRight: 1, ArrowLeft: -1 }[e.key];
    if (step) { e.preventDefault(); pickTab(PANEL_TABS[(at + step + PANEL_TABS.length) % PANEL_TABS.length][0], true); }
  };
  const content = panelTab === "manage" ? manageTab(inst, dis) : panelTab === "info" ? infoTab(inst, running) : controlsTab(inst, running, dis);
  return el("aside", { class: "details-panel", "aria-label": `Details of ${inst.name}` },
    el("div", { class: "power" }, up ? [btn("Restart", act("restart")), btn("Stop", act("stop"))] : btn("Start", act("start"), "btn btn-primary")),
    el("div", { class: "segments tabs", role: "tablist", "aria-label": "Details", onkeydown: arrows }, PANEL_TABS.map(([id, label]) =>
      btn(label, () => pickTab(id), "btn segment", { role: "tab", id: `tab-${id}`, "aria-selected": id === panelTab ? "true" : "false", "aria-controls": "tab-content",
        tabindex: id === panelTab ? "0" : "-1" }))),
    el("div", { class: "tab-content", id: "tab-content", role: "tabpanel", "aria-labelledby": `tab-${panelTab}` }, content));
}

// Full screen also hands browser shortcuts (Ctrl+T, Alt+Tab) to Android where the browser allows it (Chrome, Edge).
async function fullScreen() {
  try {
    await $("#device-face").requestFullscreen();   // with Android's buttons
    $("#screen canvas")?.focus();
    await navigator.keyboard?.lock?.();
  } catch (e) { toast(`Full screen isn't available: ${e.message || e}`); }
}

// Keeps a live screen across re-renders: reuses the existing node instead of rebuilding it.
function screenFor(inst, running) {
  if (viewer && viewer.name === inst.name && running && $("#screen")) return $("#screen");
  if (running && viewerFailed === inst.name && $("#screen")) return $("#screen");
  if (!running) viewerFailed = null;
  stopViewer();
  const screen = el("section", { class: "screen", id: "screen", "aria-label": `Screen of ${inst.name}` });
  if (running) { startViewer(inst, screen); return screen; }
  const stateText = inst.state === "activating" ? (isChromebook(inst) ? "ChromeOS is starting. The first time it is installed, which takes a few minutes…" : "Android is starting…") : `${inst.name} is ${(STATE_TEXT[inst.state] || inst.state).toLowerCase()}.`;
  const canStart = inst.state === "inactive" || inst.state === "failed";
  screen.append(el("div", { class: "screen-msg" }, el("p", {}, stateText),
    canStart ? btn("Start", deviceAction(inst, "start"), "btn btn-primary") : null));
  return screen;
}

// The frame takes the video's proportions, and changes with them when the device rotates.
const shapeOf = {};               // device name -> width / height of its video
const isTall = (inst) => (shapeOf[inst.name] || (inst.type === "phone" ? 0.45 : 1.6)) < 1;
function fitFrame(frame, inst) {
  const place = frame.closest(".place");
  if (shapeOf[inst.name]) frame.style.setProperty("--ar", shapeOf[inst.name]);
  place?.classList.toggle("tall", isTall(inst));
}
const videoSize = new MutationObserver(() => {
  const c = $("#screen canvas"), inst = (S?.instances || []).find((i) => i.name === selected), frame = c?.closest(".frame");
  if (!frame || !inst || !c.width || !c.height || (c.width === 300 && c.height === 150)) return;   // 300 x 150: no picture yet
  const ratio = Math.round((c.width / c.height) * 1000) / 1000;
  if (shapeOf[inst.name] === ratio) return;
  shapeOf[inst.name] = ratio;
  fitFrame(frame, inst);
});
videoSize.observe($("#device-view"), { subtree: true, childList: true, attributes: true, attributeFilter: ["width", "height"] });

function deviceFace(inst, running) {
  const nav = navTile(inst, running);
  const frame = el("div", { class: `frame device-${inst.type}${nav ? " with-nav" : ""}` }, screenFor(inst, running), nav,
    art(`robot-${running ? profileOf(inst)[0] : "offline"}`, "robot"), el("span", { class: "hand l" }), el("span", { class: "hand r" }));
  return el("div", { class: "device-face", id: "device-face" }, frame);
}

function renderDevice(inst) {
  const view = $("#device-view");
  if (!inst) {
    stopViewer();
    view.replaceChildren(el("div", { class: "place" }, art("shapes", "shapes"),
      el("header", { class: "place-head" }, el("div", { class: "place-title" }, el("h2", {}, "No devices yet"), el("p", {}, "Add a phone, a tablet, an Android desktop or a virtual Chromebook to start."))),
      el("div", { class: "device-face" }, el("div", { class: "frame device-tablet" }, el("div", { class: "screen" }, el("div", { class: "screen-msg" },
        btn("Add a device", typeDialog, "btn btn-primary", { disabled: busy() }))), art("robot-home", "robot"), el("span", { class: "hand l" }), el("span", { class: "hand r" })))));
    return;
  }
  const running = inst.state === "active";
  const dis = busy();
  const face = deviceFace(inst, running);
  const place = el("div", { class: "place" }, art("shapes", "shapes"), placeHead(inst, running, dis), face);
  fitFrame(face.firstChild, inst);
  view.replaceChildren(...[place, panelOpen ? detailsPanel(inst, running, dis) : null].filter(Boolean));
}

function stopViewer() {
  if (!viewer) return;
  const v = viewer;
  viewer = null;
  v.handle?.stop?.().catch?.(() => {});
}

// Nobody watches a tab in the background, but Android would keep encoding video for it: stops the stream after a short
// while (so a quick look at another tab doesn't interrupt it) and starts it again on return.
const HIDDEN_AFTER = 10_000;
let hiddenTimer = null;
let pausedInBackground = false;

document.addEventListener("visibilitychange", () => {
  clearTimeout(hiddenTimer);
  if (document.hidden) {
    hiddenTimer = setTimeout(() => { if (viewer) { stopViewer(); pausedInBackground = true; } }, HIDDEN_AFTER);
    return;
  }
  if (pausedInBackground) { pausedInBackground = false; if (S) render(true); }
  refresh();
});

async function startViewer(inst, screen) {
  const token = { name: inst.name, handle: null };
  viewer = token;
  const msg = el("div", { class: "screen-msg" }, el("p", {}, "Connecting…"));
  screen.replaceChildren(msg);
  const status = { onStatus: (t) => { if (t) msg.firstChild.textContent = t; }, onError: (e) => { if (viewer === token) videoFailed(screen, inst, e); } };
  try {
    if (isChromebook(inst)) {
      const { start } = await import("/chromebook.js");   // loaded when the first Chromebook is opened
      if (viewer !== token) return;
      const handle = await start(screen, { path: `/ws/screen/${inst.name}`, android: inst.android_apps, ...status });
      if (viewer !== token) { handle.stop(); return; }
      token.handle = handle;
      retries = 0;
      return;
    }
    if (!window.AemuVideo) throw new Error("The video player didn't load.");
    const handle = await window.AemuVideo.start(screen, {
      serial: inst.serial,
      adbPath: "/ws/adb",
      serverUrl: "/scrcpy-server",
      desktop: inst.type === "desktop",
      ...status,
    });
    if (viewer !== token) { handle.stop(); return; }
    token.handle = handle;
    retries = 0;
  } catch (e) {
    if (viewer === token) videoFailed(screen, inst, e);
  }
}

// A device that is starting, or an adb server that restarted, needs a moment: tries again by itself for about a minute.
const RETRIES = 20;
let retries = 0;

function videoFailed(screen, inst, e) {
  viewer = null;
  viewerFailed = inst.name;
  const again = () => { if (viewerFailed === inst.name && selected === inst.name) { viewerFailed = null; render(true); } };
  if (retries < RETRIES) {
    retries += 1;
    screen.replaceChildren(el("div", { class: "screen-msg" }, el("p", {}, "Waiting for the screen…"), el("p", { class: "small" }, e.message || String(e))));
    setTimeout(again, 3000);
    return;
  }
  screen.replaceChildren(el("div", { class: "screen-msg" },
    el("p", {}, `The screen couldn't be shown: ${e.message || e}`),
    btn("Try again", () => { retries = 0; again(); })));
}

function profileField() {
  return field("Network profile", el("select", { name: "profile" }, NET_PROFILES.map(([id, label, text]) => el("option", { value: id }, `${label}: ${text}`))),
    "Can be changed at any time above the device's screen. This page works with all of them.");
}

function snapshotsDialog(inst) {
  const list = inst.snapshots || [];
  const remove = (s) => { if (confirm(`Delete snapshot ${s.name} of ${inst.name}? This can't be undone.`)) { $("#dlg").close(); doAction({ action: "delete-snapshot", name: inst.name, snapshot: s.name }); } };
  dialog(`Snapshots of ${inst.name}`, [
    list.length ? el("ul", { class: "snap-list" }, list.map((s) => el("li", { class: "row" },
      el("span", { class: "grow" }, s.name, " ", el("span", { class: "mono small muted" }, `${s.created} · ${s.android}`)),
      btn("Restore", () => restoreDialog(inst, s)), btn("Delete", () => remove(s), "btn btn-danger")))) : el("p", { class: "muted" }, "No snapshots yet."),
    field("New snapshot", el("input", { name: "snapshot", placeholder: "date and time", pattern: "[a-z0-9][a-z0-9\\-]{0,30}" }),
      `Saves ${isChromebook(inst) ? "files, settings, website sign-ins, extensions and ChromeOS itself" : "apps, data and settings"} as they are now. A running device stops for a moment and starts again.`),
  ], "Take snapshot", (f) => doAction({ action: "snapshot", name: inst.name, snapshot: f.get("snapshot") }));
}

function restoreDialog(inst, s) {
  dialog(`Restore ${inst.name}`, [
    el("p", {}, `Puts ${inst.name} back to ${s.name} (${s.created}). Everything changed since then is lost, unless you take a snapshot first.`),
    field(`Type ${inst.name} to confirm`, el("input", { name: "confirm", autocomplete: "off", required: true })),
  ], "Restore", (f) => {
    if (f.get("confirm") !== inst.name) throw new Error(`Type ${inst.name} exactly.`);
    return doAction({ action: "restore", name: inst.name, snapshot: s.name, confirm: f.get("confirm") });
  }, { danger: true });
}

function cloneDialog(inst) {
  dialog(`Clone ${inst.name}`, [
    field("Name", el("input", { name: "new_name", placeholder: "automatic", pattern: "[a-z0-9][a-z0-9\\-]{0,30}" }), "Lowercase letters, digits and dashes. Leave empty for the next free name."),
    el("p", { class: "hint" }, isChromebook(inst) ? "Copies its files, settings, extensions and sign-ins to websites, then starts the copy. A running Chromebook stops for a moment first." : "Copies apps, data, settings and sign-ins, then starts the copy. A running device stops for a moment first. To Google and to apps, both look like the same device."),
  ], "Clone", (f) => doAction({ action: "clone", name: inst.name, new_name: f.get("new_name") }));
}

// The files go from this browser straight to the device, so it has to be running.
function apkDialog(inst, dropped) {
  const files = el("input", { type: "file", accept: ".apk,.xapk,.apks,.apkm", multiple: true, required: !dropped }), bar = el("progress", { class: "meter", max: 1, value: 0, hidden: true, "aria-label": "Sent to the device" });
  const say = el("p", { class: "hint", role: "status" }, "Only install apps from someone you trust. An app that comes in several APK files: choose all of them.");
  dialog(`Install an app on ${inst.name}`, [
    dropped ? el("p", {}, dropped.map((f) => f.name).join(", ")) : field("APK file", files), bar, say,
  ], "Install", async () => {
    const send = $("#dlg button[type=submit]");
    send.disabled = true;
    bar.hidden = false;
    const cancel = new AbortController();   // closing the window stops it, until Android has all of it
    $("#dlg").addEventListener("close", () => cancel.abort(new Error("Cancelled.")), { once: true });
    try {
      const video = window.AemuVideo, book = isChromebook(inst);
      await (book ? video.uploadApk : video.installApk)(dropped || [...files.files], { name: inst.name, serial: inst.serial, signal: cancel.signal, onProgress: (x) => {
        bar.value = x;
        const now = x < 1 ? `Sending it to ${inst.name}: ${Math.floor(x * 100)}%` : "Android is installing it… This can't be stopped any more.";
        if (say.textContent !== now) say.textContent = now;   // read out once
      } });
    } catch (e) { bar.hidden = true; say.textContent = ""; send.disabled = false; throw e; }
    toast(`Installed on ${inst.name}. You find it ${isChromebook(inst) ? "under Android apps" : "among its apps"}.`);
  });
}

// ChromeOS's own shelf and launcher don't know Android's apps, so they open from here, each in a window of its own.
const PLAY_STORE = "com.android.vending";
async function androidAppsDialog(inst) {
  const rows = el("div", { class: "rows" }, el("p", { class: "hint", role: "status" }, "Asking Android for its apps…")), google = el("div", {});
  dialog(`Android apps on ${inst.name}`, [rows, google], null, null);
  const mine = rows.closest("dialog"), load = async () => {
    let got;
    if (!rows.isConnected || !mine?.open) return;
    try { got = await api(`/api/android-apps?name=${encodeURIComponent(inst.name)}`); }
    catch (e) {
      if (!rows.isConnected || !mine?.open) return;
      const starting = /still starting/.test(e.message);   // it follows ChromeOS by up to a minute
      rows.replaceChildren(el("p", { class: starting ? "hint" : "error", role: "status" }, e.message));
      if (starting) setTimeout(load, 3000);
      return;
    }
    if (!rows.isConnected || !mine?.open) return;
    const open = (x) => async () => { 
      $("#dlg").close();
      try {
        const { output } = await api("/api/action", { action: "open-app", name: inst.name, package: x.package });
        if (!/already open/.test(output)) { toast(`${x.name} is opening on ${inst.name}.`); return; }
        toast(`${x.name} is already open: pick its window.`);   // ChromeOS doesn't let Android bring one to the front
        if (viewer?.name === inst.name) viewer.handle?.press("overview");
      } catch (e) { toast(e.message); }
    };
    const store = (x) => x.package !== PLAY_STORE;   // first in the list
    rows.replaceChildren(...got.apps.toSorted((a, b) => store(a) - store(b)).map((x) => el("button", { class: "row-btn", type: "button", onclick: open(x) }, rowText(x.name))));
    if (!got.apps.length) rows.replaceChildren(el("p", { class: "hint" }, "Android listed no apps. Try again in a moment."));
    google.replaceChildren(el("p", { class: "hint" }, "If Google says this device isn't certified, register it once, with the Google account you use in it, at ",
      el("a", { href: "https://www.google.com/android/uncertified/", target: "_blank", rel: "noopener" }, "google.com/android/uncertified"),
      ...(got.id ? [". Its number is ", el("span", { class: "mono" }, got.id), ". Google can take a while; restart the Chromebook afterwards."]
        : [". Its number appears here once the Play Store has been opened."])));
  };
  load();
}

// An APK dropped on the page goes to the device on screen.
const dropTarget = () => (S?.instances || []).find((i) => i.name === selected && i.state === "active" && (!isChromebook(i) || i.android_apps));
const hasFiles = (e) => [...(e.dataTransfer?.types || [])].includes("Files");
$("#device-view").addEventListener("dragover", (e) => { if (!hasFiles(e)) return; e.preventDefault(); const to = dropTarget(); e.dataTransfer.dropEffect = to ? "copy" : "none"; e.currentTarget.classList.toggle("drop", Boolean(to)); });
$("#device-view").addEventListener("dragleave", (e) => { if (!e.currentTarget.contains(e.relatedTarget)) e.currentTarget.classList.remove("drop"); });
$("#device-view").addEventListener("drop", (e) => {
  if (!hasFiles(e)) return;
  e.preventDefault();
  e.currentTarget.classList.remove("drop");
  const to = dropTarget(), files = [...e.dataTransfer.files];
  if (to && files.length) apkDialog(to, files);
});

function renameDialog(inst) {
  dialog(`Rename ${inst.name}`, [
    field("New name", el("input", { name: "new_name", value: inst.name, required: true, maxlength: 31, pattern: "[a-z0-9][a-z0-9\\-]{0,30}" }), "Lowercase letters, digits and dashes."),
    el("p", { class: "hint" }, `Its ${isChromebook(inst) ? "files, settings and extensions" : "apps, data and snapshots"} stay.${inst.state === "active" || inst.state === "activating" ? " It restarts, so save your work in it first." : ""}`),
  ], "Rename", async (f) => {
    const to = f.get("new_name").trim();
    if (to === inst.name) return;
    if (S.instances.some((i) => i.name === to)) throw new Error(`There is already a device named ${to}.`);
    renamed = { from: inst.name, to };
    if (!await doAction({ action: "rename", name: inst.name, new_name: to })) renamed = null;
  });
}
const nameGroup = (inst, dis) => group("Name", openRow("Rename", null, () => renameDialog(inst), { disabled: dis, hint: inst.name }));

function typeDialog() {
  const kinds = [["phone", TYPE_NAME.phone, "A Pixel-size screen, with the Play Store"], ["tablet", TYPE_NAME.tablet, "A large touch screen, with the Play Store"],
    ["desktop", TYPE_NAME.desktop, "Windows, a shelf and a mouse, with the Play Store"],
    ["chromebook", TYPE_NAME.chromebook, "Not a real Chromebook, but as close as this app can get: ChromeOS's own desktop and browser, with extensions. Android apps and the Play Store if you want them"]];
  dialog("Add a device", [el("div", { class: "choices" }, kinds.map(([type, name, text]) => el("button", { class: "device", type: "button", onclick: () => (type === "chromebook" ? addChromebookDialog() : addDialog(type)) },
    icon(type), el("span", { class: "device-text" }, el("strong", {}, name), el("span", { class: "small muted" }, text)))))], null, null);
}

// Google's current list, asked at most every 10 minutes.
async function androidVersions(type) {
  if (!androidVersions.list || Date.now() - androidVersions.at > 600_000) {
    toast("Asking Google which Android versions there are…");
    androidVersions.list = await api("/api/versions");
    androidVersions.at = Date.now();
    $("#toast").hidden = true;
  }
  return androidVersions.list[type === "desktop" ? "desktop" : "phone"];
}

const versionSelect = (list) => el("select", { name: "android" }, list.map((v, n) =>
  el("option", { value: v.version }, `${v.name}${n === 0 ? ", newest" : ""}${v.installed ? "" : " · downloads about 2 GB"}`)));

async function upgradeDialog(inst) {
  let list;
  try { list = await androidVersions(inst.type); } catch (e) { toast(`Couldn't get the list of versions: ${e.message}`); return; }
  const num = (v) => v.split(".").map(Number), newer = (a, b) => a[0] - b[0] || (a[1] || 0) - (b[1] || 0);
  const later = list.filter((v) => newer(num(v.version), num(inst.version)) > 0);
  dialog(`Android version of ${inst.name}`, later.length ? [
    el("p", {}, `${inst.name} has ${inst.android}. An upgrade keeps its apps, data and sign-ins.`),
    field("Upgrade to", versionSelect(later)),
    el("p", { class: "hint" }, "A snapshot is taken first. If the new version doesn't start, the device goes back to it by itself; if an app misbehaves later, restore it from Snapshots. The device restarts."),
  ] : [el("p", {}, `${inst.name} has ${inst.android}, the newest Google offers for a ${inst.type}.`)],
  later.length ? "Upgrade" : null, (f) => doAction({ action: "upgrade", name: inst.name, android: f.get("android") }));
}

const nameField = () => field("Name", el("input", { name: "name", placeholder: "automatic", pattern: "[a-z0-9][a-z0-9\\-]{0,30}" }),
  "Lowercase letters, digits and dashes. Leave empty for the next free name.");

function addChromebookDialog() {
  dialog("Add a virtual Chromebook", [
    el("p", { class: "hint" }, "This isn't a real Chromebook, but as close as this app can get: ChromeOS's own desktop and browser, in a virtual machine. It opens without a Google account, and keeps its files, settings and extensions between starts, until you reset it."),
    nameField(),
    androidField(false, "Adds Android 13 with Google's Play Store. Each app opens in a window of its own, from Android apps above the screen. Needs more memory, and about 1.3 GB more to download the first time."),
    memoryField(4), coresField(4),
    field("Storage (GB)", el("input", { name: "size", type: "number", min: 12, max: 512, value: 20 }), "Takes up space only as it fills. Can only be changed with a reset."),
    profileField(),
    el("p", { class: "hint" }, "The first Chromebook downloads ChromeOS and Linux, about 1 GB. Later ones reuse most of it."),
  ], "Add Chromebook", (f) => doAction({ action: "add", type: "chromebook", name: f.get("name"), size: f.get("size"), cores: f.get("cores"), memory: f.get("memory"), profile: f.get("profile"), android_apps: wantsAndroid(f) }));
}

async function addDialog(type) {
  const h = S.host || {};
  let list = [];
  try { list = await androidVersions(type); } catch (e) { toast(`Couldn't get the list of versions: ${e.message}`); }
  dialog(`Add a ${type}`, [
    type === "desktop" ? el("p", { class: "hint" }, "Google's desktop Android (preview): a shelf, resizable windows, the Play Store, and Chrome with extensions.") : null,
    list.length ? field("Android version", versionSelect(list), "Newer is better for security updates. Pick an older one if an app needs it; it can be upgraded later.") : null,
    nameField(),
    field("Android storage (GB)", el("input", { name: "size", type: "number", min: 2, max: 512, value: Math.min(6, Math.max(2, h.max_fit_gb || 6)) }),
      `About ${h.max_fit_gb ?? "?"} GB fits on the disk now. Can't be changed after the first boot.`),
    coresField(4),
    profileField(),
  ], `Add ${type}`, (f) => doAction({ action: "add", type, name: f.get("name"), size: f.get("size"), cores: f.get("cores"), profile: f.get("profile"), android: f.get("android") }));
}

const STORE_UPDATES = "https://clients2.google.com/service/update2/crx";

function bookUpdateDialog(inst, what) {
  const go = () => doAction({ action: `update-${what}`, name: inst.name });
  if (what === "linux") {
    dialog(`Linux updates on ${inst.name}`, [
      el("p", {}, inst.linux_updates ? `${inst.linux_updates} update${inst.linux_updates === 1 ? " is" : "s are"} waiting.` : "None are waiting as far as it knows. This checks again."),
      el("p", { class: "hint" }, "Linux runs underneath ChromeOS. Its security updates install by themselves once a day; this installs all others too. If there are any, the Chromebook restarts, so save your work in it first."),
    ], inst.linux_updates ? "Update and restart" : "Check and update", go);
    return;
  }
  dialog(`ChromeOS on ${inst.name}`, inst.chromeos_new ? [
    el("p", {}, `${inst.name} has ${inst.chromeos}. ChromeOS ${inst.chromeos_new} was tested with this app.`),
    el("p", { class: "hint" }, "Its files, settings and extensions stay. Its windows close, and opening it takes about a minute longer the first time."),
  ] : [el("p", {}, `${inst.name} has ${inst.chromeos}, the newest one tested with this app. Newer ones come with updates of this app.`)],
  inst.chromeos_new ? "Update ChromeOS" : null, go);
}

// The user's own list of extensions, the same for every device, each installed with one click.
async function savedExtensions(inst, box, have) {
  const install = (x) => async () => {
    const other = x.url !== STORE_UPDATES, book = isChromebook(inst);
    $("#dlg").close();   // Android takes an extension from another address only locked
    await doAction({ action: book ? "book-extension" : "extension", name: inst.name, extension: x.id, url: other ? x.url : "", lock: other && !book });
  };
  try {
    const saved = await api("/api/saved-extensions");
    box.replaceChildren(...(saved.length ? [el("h3", {}, "Saved"), el("div", { class: "rows" }, saved.map((x) => el("div", { class: "row-btn row-fact" },
      el("span", { class: "row-text" }, x.name, el("span", { class: "small muted" }, x.url === STORE_UPDATES ? "Chrome Web Store" : `From ${new URL(x.url).host}`)),
      btn(have().has(x.id) ? "On this device" : "Install", install(x), "btn", { "aria-label": `Install ${x.name}`, disabled: have().has(x.id) || busy() }),
      btn("Forget", async () => {
        try { await api("/api/action", { action: "forget-extension", extension: x.id }); savedExtensions(inst, box, have); } catch (e) { toast(e.message); }
      }, "btn btn-danger", { "aria-label": `Forget ${x.name}` }))))] : []));
  } catch (e) { box.replaceChildren(el("p", { class: "error" }, e.message)); }
}
const saveField = () => field("Save as (optional)", el("input", { name: "save_as", autocomplete: "off", maxlength: 40, placeholder: "for example: Our extension" }),
  "Give it a name to keep it on this page, for your other devices and after a reset.");

async function extensionDialog(inst) {
  const saved = el("div", { class: "field" });
  let have = new Set();
  const locked = el("div", { class: "rows" }, el("p", { class: "hint" }, "Looking for locked extensions…"));
  const url = field("Update URL", el("input", { name: "url", autocomplete: "off", value: STORE_UPDATES }), "The Chrome Web Store's. Change it only for an extension that is hosted elsewhere.");
  url.hidden = true;
  const lock = el("input", { type: "checkbox", name: "lock", value: "1", onchange: () => { url.hidden = !lock.checked; } });
  dialog(`Chrome extensions on ${inst.name}`, [
    locked, saved,
    field("Add one: Web Store link, ID, or ID;update URL", el("input", { name: "extension", required: true, autocomplete: "off", placeholder: "https://chromewebstore.google.com/detail/…" })),
    el("label", { class: "check" }, lock, "Lock it: Chrome installs it by itself, and it can't be removed in Chrome"),
    url, saveField(),
    el("p", { class: "hint" }, "Installing accepts the permissions it asks for. Takes up to a minute; leave the desktop alone meanwhile. ",
      "The first lock puts Google's Test DPC app on this device, and Chrome then says it is managed. Do that before signing in to a Google account there."),
  ], "Install", (f) => doAction({ action: "extension", name: inst.name, extension: f.get("extension"), lock: f.get("lock") === "1", url: f.get("lock") === "1" ? f.get("url") : "", save_as: f.get("save_as") }));
  savedExtensions(inst, saved, () => have);
  try {
    const list = await api(`/api/extensions?name=${encodeURIComponent(inst.name)}`);
    have = new Set(list.map((x) => x.id));
    savedExtensions(inst, saved, () => have);
    locked.replaceChildren(...list.map((x) => el("div", { class: "row-btn row-fact" },
      el("span", { class: "row-text" }, el("span", { class: "mono small" }, x.id), el("span", { class: "small muted" }, `Locked${x.installed ? "" : ", not installed yet"}${x.store ? "" : `, from ${x.url}`}`)),
      btn("Unlock", () => { $("#dlg").close(); doAction({ action: "unlock-extension", name: inst.name, extension: x.id }); }, "btn btn-danger", { "aria-label": `Unlock and remove ${x.id}` }))));
  } catch (e) { locked.replaceChildren(el("p", { class: "error" }, e.message)); }
}

// A Chromebook lists its extensions by itself, also while it is off, and ChromeOS installs them when it opens.
async function bookExtensionDialog(inst) {
  const listed = el("div", { class: "rows" }, el("p", { class: "hint" }, "Looking for its extensions…")), up = inst.state === "active", saved = el("div", { class: "field" });
  let have = new Set();
  dialog(`Extensions on ${inst.name}`, [
    listed, saved,
    field("Add one: Web Store link, ID, or ID;update URL", el("input", { name: "extension", required: true, autocomplete: "off", placeholder: "https://chromewebstore.google.com/detail/…" })),
    field("Update URL", el("input", { name: "url", autocomplete: "off", placeholder: STORE_UPDATES }), "Leave empty for the Chrome Web Store. Fill it in for an extension that is hosted elsewhere."),
    saveField(),
    el("p", { class: "hint" }, up ? "Adding or removing one closes the Chromebook's windows and opens ChromeOS again. " : "It is installed when the Chromebook starts. ",
      "Adding accepts the permissions it asks for. Remove it here too, not in ChromeOS: once removed there, it only comes back after a reset."),
  ], "Add", (f) => doAction({ action: "book-extension", name: inst.name, extension: f.get("extension"), url: f.get("url"), save_as: f.get("save_as") }));
  savedExtensions(inst, saved, () => have);
  try {
    const list = await api(`/api/extensions?name=${encodeURIComponent(inst.name)}`);
    have = new Set(list.map((x) => x.id));
    savedExtensions(inst, saved, () => have);
    listed.replaceChildren(...list.map((x) => el("div", { class: "row-btn row-fact" },
      el("span", { class: "row-text" }, el("span", { class: "mono small" }, x.id),
        el("span", { class: "small muted" }, `${x.installed ? "Installed" : up ? "Not installed yet" : "Installed at the next start"}${x.store ? "" : `, from ${x.url}`}`)),
      btn("Remove", () => { $("#dlg").close(); doAction({ action: "remove-extension", name: inst.name, extension: x.id }); }, "btn btn-danger", { "aria-label": `Remove ${x.id}` }))));
  } catch (e) { listed.replaceChildren(el("p", { class: "error" }, e.message)); }
}

function resetDialog(inst) {
  const book = isChromebook(inst);
  dialog(`${book ? "Reset" : "Factory reset"} ${inst.name}`, [
    el("p", {}, book ? "Erases its files, settings and extensions, and installs ChromeOS again under the same name." : "Deletes its apps, Google sign-in and settings, then boots it fresh with the same name."),
    field(book ? "Storage (GB)" : "Android storage (GB)", el("input", { name: "size", type: "number", min: book ? 12 : 2, max: 512, value: inst.size_gb })),
    book ? androidField(inst.android_apps, "They need at least 16 GB of storage. Adding them raises the memory to 8 GB.") : null,
    field(`Type ${inst.name} to confirm`, el("input", { name: "confirm", autocomplete: "off", required: true })),
  ], book ? "Reset" : "Factory reset", (f) => {
    if (f.get("confirm") !== inst.name) throw new Error(`Type ${inst.name} exactly.`);
    return doAction({ action: "reset", name: inst.name, size: f.get("size"), confirm: f.get("confirm"), ...(book ? { android_apps: wantsAndroid(f) } : {}) });
  }, { danger: true });
}

function removeDialog(inst) {
  const purge = el("input", { type: "checkbox", name: "purge", value: "1" });
  dialog(`Remove ${inst.name}`, [
    el("p", {}, "Stops the device and removes it from the list. Its data folder is kept unless you tick the box."),
    el("label", { class: "check" }, purge, isChromebook(inst) ? "Also delete its data (files, settings, extensions)" : "Also delete its data (apps, Google sign-in)"),
    field(`Type ${inst.name} to confirm deleting data`, el("input", { name: "confirm", autocomplete: "off" }), "Only needed when deleting data."),
  ], "Remove", (f) => {
    const p = f.get("purge") === "1";
    if (p && f.get("confirm") !== inst.name) throw new Error(`Type ${inst.name} exactly to delete its data.`);
    return doAction({ action: "remove", name: inst.name, purge: p, confirm: f.get("confirm") });
  }, { danger: true });
}

function cleanupDialog() {
  const left = S.leftovers || [];
  dialog("Clean up leftovers", left.length ? [
    el("p", {}, "These are no longer used by any device:"),
    el("ul", { class: "list mono" }, left.map((l) => el("li", {}, `${l.path} (${l.size})`))),
  ] : [el("p", {}, "Nothing to clean up.")], left.length ? "Delete all of these" : null,
  () => doAction({ action: "cleanup" }), { danger: true });
}

function settingsDialog() {
  dialog("Settings", [
    ...settingsFields(),
    el("label", { class: "check" }, el("input", { type: "checkbox", checked: localStorage.getItem("aemu.plain") === "1",
      onchange: (e) => { localStorage.setItem("aemu.plain", e.target.checked ? "1" : "0"); applyPlain(); } }), "Plain background in this browser: no shapes, no robot"),
    el("hr"),
    S?.local ? el("p", { class: "small" }, "Address, port and troubleshooting are on ", el("a", { href: "/local" }, "this Mac's own page"), ".")
      : el("p", { class: "hint" }, "Address and port can be changed only on the Mac itself, at localhost, so a mistake can't cut you off."),
    el("div", { class: "row wrap" },
      btn("Copy diagnostics", () => diagnostics("copy")), btn("Download diagnostics", () => diagnostics("download")),
      btn("Clean up…", cleanupDialog),
      btn("Uninstall everything…", uninstallDialog, "btn btn-danger")),
    el("p", { class: "credit" }, CREDIT),
  ], "Save", saveSettings);
}

// ---------------------------------------------------------------- account
const accountApi = (op, data = {}) => api("/api/account", { op, ...data });
const pwField = (name, label, auto = "current-password") =>
  field(label, el("input", { name, type: "password", autocomplete: auto, required: true, minlength: name === "password" ? null : 12 }));

async function accountDialog() {
  let acct;
  try { acct = await api("/api/account"); } catch (e) { toast(e.message); return; }
  const day = (t) => new Date(t * 1000).toLocaleDateString();
  const devices = acct.devices.length
    ? el("ul", { class: "list" }, acct.devices.map((d) => el("li", {}, `${d.agent.split(" ")[0] || "browser"} from ${d.ip}, last used ${day(d.last_used)}`)))
    : el("p", { class: "hint" }, "No browsers are trusted for 30 days.");
  dialog("Account", [
    el("h3", {}, "Password"),
    el("div", {}, btn("Change password…", changePasswordDialog)),
    el("h3", {}, "Two-factor sign-in (2FA)"),
    acct.twofa
      ? el("p", {}, `On. ${acct.recovery_left} unused recovery code${acct.recovery_left === 1 ? "" : "s"} left.`)
      : el("p", {}, "Off. With 2FA, signing in also needs a code from an authenticator app on your phone."),
    el("div", { class: "row wrap" }, acct.twofa
      ? [btn("New recovery codes…", () => passwordThen("New recovery codes", "Get new codes", async (pw) => showCodes(await accountApi("recovery-codes", { password: pw }), "New recovery codes"))),
         btn("Turn off 2FA…", () => passwordThen("Turn off 2FA", "Turn off", async (pw) => { await accountApi("2fa-disable", { password: pw }); toast("2FA is off."); }, true), "btn btn-danger")]
      : [btn("Turn on 2FA…", () => passwordThen("Turn on 2FA", "Continue", async (pw) => enrol(await accountApi("2fa-begin", { password: pw }))), "btn btn-primary")]),
    el("h3", {}, "Trusted browsers"), devices,
    el("div", {}, btn("Sign out trusted browsers", revokeDevices)),
  ], null, async () => {});
}

// Asks for the current password, then runs fn(password).
function passwordThen(title, label, fn, danger = false) {
  dialog(title, [pwField("password", "Current password")], label, async (f) => fn(f.get("password")), { danger });
}

function changePasswordDialog() {
  dialog("Change password", [
    pwField("password", "Current password"),
    pwField("new", "New password (at least 12 characters)", "new-password"),
    pwField("confirm", "New password again", "new-password"),
    el("p", { class: "hint" }, "Every other browser, including trusted ones, will have to sign in again."),
  ], "Change password", async (f) => {
    await accountApi("password", { password: f.get("password"), new: f.get("new"), confirm: f.get("confirm") });
    toast("Password changed. Other browsers were signed out.");
  });
}

function enrol(r) {
  dialog("Turn on 2FA", [
    el("p", {}, "In an authenticator app (Google Authenticator, Aegis, 1Password…), add an account by hand with this key, time-based, then type the 6-digit code it shows."),
    el("pre", { class: "log codes" }, r.secret),
    el("div", { class: "row" }, btn("Copy key", () => copyText(r.secret, "Key"), "btn btn-quiet"), el("a", { href: r.uri }, "Open in an app on this device")),
    field("Code from the app", el("input", { name: "code", inputmode: "numeric", autocomplete: "one-time-code", pattern: "[0-9]{6}", required: true })),
  ], "Turn on", async (f) => {
    const res = await accountApi("2fa-confirm", { code: f.get("code") });
    setTimeout(() => showCodes(res, "2FA is on: your recovery codes"), 0);
  });
}

function showCodes(r, title) {
  const text = r.codes.join("\n");
  dialog(title, [
    el("p", {}, "Each code signs you in once if you lose your phone. They're shown only now: copy or download them and keep them somewhere safe."),
    el("pre", { class: "log codes" }, text),
    el("div", { class: "row" }, ...textTools(() => text, "android-emu-recovery-codes", "Recovery codes")),
  ], null, async () => {});
}

async function revokeDevices() {
  try { await api("/api/devices/revoke", {}); toast("Trusted browsers were signed out. They'll need a 2FA code next time."); }
  catch (e) { toast(e.message); }
}

function uninstallDialog() {
  dialog("Uninstall everything", [
    el("p", {}, "Deletes every device, snapshot and setting, the Android SDK, and this manager. This can't be undone."),
    field("Type uninstall to confirm", el("input", { name: "confirm", autocomplete: "off", required: true })),
  ], "Uninstall", (f) => {
    if (f.get("confirm") !== "uninstall") throw new Error("Type uninstall exactly.");
    return doAction({ action: "uninstall", confirm: "uninstall" });
  }, { danger: true });
}

// ---------------------------------------------------------------- start
$("#btn-add").addEventListener("click", typeDialog);
$(".rail-head").prepend(art("robot-home", "brand"));
$("#btn-updates").addEventListener("click", () => updatesDialog());
$("#btn-settings").addEventListener("click", settingsDialog);
$("#btn-account").addEventListener("click", () => accountDialog());
refresh();
setInterval(() => { if (!document.hidden) refresh(); }, 5000);
