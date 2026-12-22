// Keyboard and paste for a Chromebook's screen, on top of what noVNC does itself. Codes are X11 keysyms.
const ON_MAC = /Mac|iPhone|iPad/.test(globalThis.navigator?.platform || "");
const PASTE_PAUSE = 100;   // ms. ChromeOS pastes the text before this one if the key arrives together with the new text
const CTRL = [0xffe3, "ControlLeft"], SHIFT = [0xffe1, "ShiftLeft"];
export const LAUNCHER = [0xffeb, "MetaLeft"], OVERVIEW = [0x1008ff4a, "LaunchApp1"];   // a Chromebook's own two keys
const SPECIAL = {
  Backspace: 0xff08, Tab: 0xff09, Enter: 0xff0d, Escape: 0xff1b, Delete: 0xffff, Home: 0xff50, End: 0xff57,
  ArrowLeft: 0xff51, ArrowUp: 0xff52, ArrowRight: 0xff53, ArrowDown: 0xff54, PageUp: 0xff55, PageDown: 0xff56,
};

export function keysymOf(key) {
  if (Object.hasOwn(SPECIAL, key)) return SPECIAL[key];
  const c = key.toLowerCase().codePointAt(0);
  if (key.length !== String.fromCodePoint(key.codePointAt(0)).length) return undefined;   // "F5", "Shift"
  return c < 0x100 ? c : 0x01000000 | c;
}

export function chord(rfb, keys) {
  for (const [sym, code] of keys) rfb.sendKey(sym, code, true);
  for (const [sym, code] of keys.toReversed()) rfb.sendKey(sym, code, false);
}

// An Android app in ChromeOS learns where the pointer is only from a move inside its window, not from the pointer's arrival:
// a finger, or a click on a window that has just opened, would press at an old place. So a move goes ahead of each press,
// and the press waits a moment, as ChromeOS makes one of moves that come together. (Measured: 10 ms is enough, 0 isn't.)
const HEAD_START = 40;   // ms
const POINTER = ["mousedown", "mousemove", "mouseup", "gesturestart", "gesturemove", "gestureend"];
export function attachPointer(container, page = globalThis.window) {
  let held = null, passing = false, timer = 0;
  const canvas = () => container.querySelector("canvas");
  const again = (e) => (e.type.startsWith("gesture") ? new CustomEvent(e.type, { detail: e.detail })
    : new MouseEvent(e.type, { clientX: e.clientX, clientY: e.clientY, button: e.button, buttons: e.buttons, bubbles: true, cancelable: true }));
  const release = () => {
    const all = held;
    held = null;
    passing = true;
    // While a mouse button is down, noVNC listens on the whole window, and only lets go when the release comes that way.
    const target = (e) => (document.captureElement && (e.type === "mousemove" || e.type === "mouseup") ? page : canvas());
    try { for (const e of all) target(e)?.dispatchEvent(again(e)); } finally { passing = false; }
  };
  const on = (e) => {
    const starts = e.type === "mousedown" || e.type === "gesturestart";
    if (passing || (starts && !container.contains(e.target))) return;
    if (e.type.startsWith("gesture") && typeof e.detail?.clientX !== "number") return;   // Safari's own, not noVNC's
    if (!held) {
      const press = e.type === "gesturestart" || (e.type === "mousedown" && !(e.buttons & (e.buttons - 1)));   // not a second button
      if (!press || !canvas()) return;
      const { clientX: x, clientY } = e.type === "gesturestart" ? e.detail : e, { left, width } = canvas().getBoundingClientRect();
      passing = true;
      try { canvas().dispatchEvent(new MouseEvent("mousemove", { clientX: x + (x > left + width / 2 ? -3 : 3), clientY, buttons: 0 })); } finally { passing = false; }
      held = [];
      timer = setTimeout(release, HEAD_START);
    }
    e.preventDefault();
    e.stopImmediatePropagation();
    held.push(e);   // whatever follows keeps its place behind the press
  };
  for (const name of POINTER) page.addEventListener(name, on, true);
  return () => { clearTimeout(timer); for (const name of POINTER) page.removeEventListener(name, on, true); };
}

// Runs before noVNC's own key handling. Leaving with Shift+Tab, Cmd as Ctrl, and pasting are the page's business.
export function attachKeys(container, rfb, onMac = ON_MAC) {
  const mine = (e) => { e.preventDefault(); e.stopPropagation(); };
  const down = (e) => {
    if (e.key === "Tab" && e.shiftKey && !document.fullscreenElement) return e.stopPropagation();
    if (e.code === "KeyV" && (onMac ? e.metaKey : e.ctrlKey) && !e.altKey) return e.stopPropagation();   // a paste event follows
    if (!onMac) return undefined;
    if (e.key === "Meta") return mine(e);          // Cmd only counts together with a key (Cmd+C = Ctrl+C)
    if (!e.metaKey) return undefined;
    mine(e);
    const sym = keysymOf(e.key);
    if (sym) chord(rfb, [CTRL, ...(e.shiftKey ? [SHIFT] : []), [sym, e.code]]);
    return undefined;
  };
  const up = (e) => { if (onMac && (e.key === "Meta" || e.metaKey)) mine(e); };
  const paste = (e) => {
    const text = e.clipboardData?.getData("text");
    if (!text) return;
    mine(e);
    rfb.clipboardPasteFrom(text);
    setTimeout(() => chord(rfb, [CTRL, [0x76, "KeyV"]]), PASTE_PAUSE);
  };
  const all = [["keydown", down], ["keyup", up], ["paste", paste]];
  for (const [name, f] of all) container.addEventListener(name, f, true);
  return () => { for (const [name, f] of all) container.removeEventListener(name, f, true); };
}
