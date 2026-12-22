// The page for this Mac only (/local): settings and troubleshooting without a sign-in. Screens, new devices and
// everything that deletes data stay on the manager page, behind the sign-in; the server refuses them here.
"use strict";

const RESCUE = '"$HOME/Library/Application Support/android-emu/bin/aemu" --break-glass';
let lastKey = "";

const part = (title, ...kids) => el("section", { class: "part local-part" }, el("h2", {}, title), ...kids);

// A form that stays on the page: its button is disabled while it saves.
function form(label, fields, onSubmit) {
  const f = el("form", { class: "local-form" }, ...fields, el("div", {}, el("button", { class: "btn", type: "submit", disabled: busy() }, label)));
  f.addEventListener("submit", async (e) => {
    e.preventDefault();
    const b = f.querySelector("[type=submit]");
    b.disabled = true;
    try { await onSubmit(new FormData(f)); } finally { b.disabled = busy(); }
  });
  return f;
}

function deviceRow(i) {
  const dis = busy(), up = i.state === "active" || i.state === "activating", act = (a, extra) => deviceAction(i, a, extra);
  const net = el("select", { "aria-label": `Network profile of ${i.name}`, disabled: dis, onchange: (e) => act("profile", { profile: e.target.value })() },
    NET_PROFILES.map(([id, label]) => el("option", { value: id, selected: id === profileOf(i)[0] }, label)));
  const book = isChromebook(i);
  return el("li", { class: "local-device" },
    el("div", { class: "device-text" }, el("strong", {}, i.name), el("span", { class: `small ${stClass(i.state)}` }, STATE_TEXT[i.state] || i.state),
      el("span", { class: "small muted" }, `${book ? i.chromeos : i.android}, ${i.cores ?? 4} cores, ${gb(i.data_mb)} of ${i.size_gb} GB`)),
    el("div", { class: "row wrap" }, net,
      up ? [btn("Restart", act("restart"), "btn", { disabled: dis }), btn("Stop", act("stop"), "btn", { disabled: dis })] : btn("Start", act("start"), "btn", { disabled: dis }),
      btn("Edit…", () => editDialog(i), "btn", { disabled: dis }),
      i.state === "active" && !book ? [btn("Display…", () => displayDialog(i)),
        btn(`Keyboard ${i.keyboard_hidden ? "off" : "on"}`, act("keyboard", { show: Boolean(i.keyboard_hidden) }), "btn btn-quiet"),
        btn(`Animations ${i.animations_off ? "off" : "on"}`, act("animations", { on: Boolean(i.animations_off) }), "btn btn-quiet")] : null,
      btn(`Starts ${i.autostart ? "with this Mac" : "by hand"}`, act("autostart", { on: !i.autostart }), "btn btn-quiet", { "aria-pressed": i.autostart ? "true" : "false" }),
      btn("Log…", () => logDialog(i), "btn btn-quiet")));
}

async function moveManager(f) {
  const ip = f.get("ip"), port = f.get("port");
  try { await api("/api/action", { action: "address", ip, port }); } catch (e) { toast(e.message); return; }
  reopen(port, `The manager moves to ${ip === "127.0.0.1" ? "this Mac only" : ip}, port ${port}. This page follows in a few seconds.`);
}

async function restartManager() {
  try { await api("/api/action", { action: "restart-manager" }); } catch (e) { toast(e.message); return; }
  reopen(location.port, "The manager restarts. Devices keep running; this page is back in a few seconds.");
}

function reopen(port, text) {
  toast(text);
  setTimeout(() => location.assign(`https://${location.hostname}:${port}/local`), 7000);
}

async function showDiagnostics() {
  let text = "";
  const pre = el("pre", { class: "log" }, "Collecting…");
  dialog("Diagnostics", [pre, el("div", { class: "row" }, ...textTools(() => text, "android-emu-diagnostics", "Diagnostics"))], null, null, { wide: true });
  try { text = (await api("/api/diagnostics")).output || ""; pre.textContent = text; }
  catch (e) { pre.textContent = `Couldn't collect diagnostics: ${e.message}`; }
}

// The page is shut while a device runs that could reach it (see unguarded_devices in server.py). Offers the way out.
function renderShut(e) {
  const names = e.status === 409 ? (e.data?.unguarded || []).join(", ") : "";
  if (!names || lastKey === `shut ${names}`) return;
  lastKey = `shut ${names}`;
  const b = btn(`Restart ${names}`, async () => {
    b.disabled = true;
    b.textContent = "Restarting…";
    try { await api("/api/unlock", {}); } catch (x) { toast(x.message); }
    lastKey = "";
    refresh();
  }, "btn btn-primary");
  $("#local").replaceChildren(part("One restart needed", el("p", {}, `Restart ${names} to open this page. Its apps and data stay; anything open in it closes.`), el("div", {}, b)));
}

const loginOffDialog = () => dialog("Don't start at login", [
  el("p", {}, "After the next restart of the Mac, this page isn't there, not from other computers either, until someone opens Android emulator manager on this Mac: from the Desktop shortcut, Spotlight, or the Applications folder of your home folder."),
  el("p", { class: "hint" }, "Nothing stops now."),
], "Don't start at login", () => doAction({ action: "login", on: false }));

// Rebuilt only when something it shows changed, and never under someone's typing.
function render() {
  renderJobBanner();
  const w = S.webui || {}, m = S.manager || {}, insts = S.instances || [];
  const key = JSON.stringify([insts.map((i) => ({ ...i, data_mb: 0, mem_mb: 0 })), S.settings, w, m, S.updates?.available, busy()]);
  if (key === lastKey || (lastKey && document.activeElement?.closest?.(".local-form"))) return;
  lastKey = key;
  const repo = safeGithubUrl(m.repo), notes = repo && safeGithubUrl(`${repo.replace(/\/$/, "")}/releases/tag/v${encodeURIComponent(m.version || "")}`);
  const ips = [...new Set(["127.0.0.1", ...(w.addresses || []), w.ip])];
  const avail = S.updates?.available || 0;
  $("#local").replaceChildren(
    part("Devices", insts.length ? el("ul", { class: "local-devices" }, insts.map(deviceRow)) : el("p", { class: "muted" }, "No devices yet. Add one on the devices page."),
      el("p", { class: "hint" }, "Screens, adding, snapshots, factory reset and removing are on the devices page, after sign-in.")),
    part("Settings", form("Save", settingsFields(), saveSettings)),
    part("Starting with this Mac", el("p", {}, w.login === false ? "This page and the program behind it don't start by themselves." : "This page and the program behind it start when you log in to this Mac."),
      el("div", { class: "row wrap" }, btn(w.login === false ? "Start at login" : "Don't start at login…", w.login === false ? () => doAction({ action: "login", on: true }) : loginOffDialog, "btn", { disabled: busy() }),
        btn(w.shortcut ? "Remove the Desktop shortcut" : "Put a shortcut on the Desktop", () => doAction({ action: "shortcut", on: !w.shortcut }), "btn", { disabled: busy() })),
      el("p", { class: "hint" }, "To start it yourself, open ", el("strong", {}, "Android emulator manager"), " from the Desktop, from Spotlight, or from the Applications folder of your home folder. It starts what isn't running and opens this page. Each device has its own setting for starting, in the list above.")),
    part("Address", form("Move the manager", [
      field("Reachable at", el("select", { name: "ip" }, ips.map((ip) => el("option", { value: ip, selected: ip === w.ip },
        ip === "127.0.0.1" ? "This Mac only" : (w.addresses || []).includes(ip) ? `${ip} and this Mac` : `${ip} (this Mac doesn't have this address now)`))),
      "On the network, the password and 2FA always apply. Reserve the address in your router so it doesn't change."),
      field("Port", el("input", { name: "port", type: "number", min: 1024, max: 65535, required: true, value: w.port })),
      el("p", { class: "hint" }, "Restarts the manager, which signs every browser out. Devices keep running.")], moveManager)),
    part("Updates", el("p", {}, avail ? `${avail} update${avail === 1 ? "" : "s"} available.` : "Nothing new at the last check."),
      el("div", {}, btn("Check and install…", () => updatesDialog()))),
    part("Troubleshooting", el("div", { class: "row wrap" }, btn("Show diagnostics…", showDiagnostics), btn("Restart the manager", restartManager, "btn", { disabled: busy() })),
      el("p", { class: "hint" }, "Diagnostics hold versions, states and recent logs, never passwords or keys.")),
    part("Locked out?", el("p", {}, "Forgot the password or lost the 2FA phone? Run this in Terminal, in the account that installed this. It opens a page that works once, for 15 minutes:"),
      el("pre", { class: "log" }, RESCUE), el("div", {}, btn("Copy command", () => copyText(RESCUE, "Command"), "btn btn-quiet"))),
    el("p", { class: "small muted row" }, repo ? el("a", { href: repo, target: "_blank", rel: "noopener" }, "GitHub") : null,
      notes ? el("a", { href: notes, target: "_blank", rel: "noopener" }, `Release notes v${m.version}`) : `v${m.version || "?"}`),
    el("p", { class: "credit" }, CREDIT));
}

refresh();
setInterval(() => { if (!document.hidden) refresh(); }, 5000);
