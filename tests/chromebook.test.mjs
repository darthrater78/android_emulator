// Keyboard and paste for a Chromebook's screen (src/viewer/chromebook-keys.js), with a stand-in for the page and noVNC.
import { attachKeys, attachPointer, keysymOf } from "../src/viewer/chromebook-keys.js";

globalThis.document = { fullscreenElement: null, captureElement: null };
let bad = 0;
const ok = (name, good) => { console.log(good ? "ok  " : "FAIL", name); if (!good) bad++; };
function screen(onMac) {
  const on = {}, log = [];
  const container = { addEventListener: (t, f) => { on[t] = f; }, removeEventListener: (t) => { delete on[t]; } };
  const rfb = { sendKey: (sym, _code, down) => log.push((down ? "+" : "-") + sym.toString(16)), clipboardPasteFrom: (text) => log.push(text) };
  const detach = attachKeys(container, rfb, onMac);
  const fire = (type, e) => {
    const seen = { kept: false, stopped: false };   // kept: the browser won't act on it; stopped: noVNC won't see it
    on[type]({ ctrlKey: false, metaKey: false, altKey: false, shiftKey: false, preventDefault() { seen.kept = true; }, stopPropagation() { seen.stopped = true; }, ...e });
    return `${seen.kept ? "kept" : "browser"} ${seen.stopped ? "stopped" : "noVNC"}`;
  };
  return { on, log, fire, detach };
}

let s = screen(true);
ok("typing is noVNC's", s.fire("keydown", { key: "a", code: "KeyA" }) === "browser noVNC" && !s.log.length);
ok("Cmd alone does nothing", s.fire("keydown", { key: "Meta", code: "MetaLeft", metaKey: true }) === "kept stopped" && !s.log.length);
s.fire("keydown", { key: "c", code: "KeyC", metaKey: true });
ok("Cmd+C is Ctrl+C", s.log.join() === "+ffe3,+63,-63,-ffe3");
s.log.length = 0; s.fire("keydown", { key: "T", code: "KeyT", metaKey: true, shiftKey: true });
ok("Cmd+Shift+T is Ctrl+Shift+T", s.log.join() === "+ffe3,+ffe1,+74,-74,-ffe1,-ffe3");
s.log.length = 0;
ok("Cmd+V waits for the paste event", s.fire("keydown", { key: "v", code: "KeyV", metaKey: true }) === "browser stopped" && !s.log.length);
s.fire("paste", { clipboardData: { getData: () => "é 漢" } });
ok("the text goes first, without the key", s.log.join() === "é 漢");
await new Promise((r) => setTimeout(r, 200));
ok("then Ctrl+V", s.log.join() === "é 漢,+ffe3,+76,-76,-ffe3");
ok("Shift+Tab leaves the screen", s.fire("keydown", { key: "Tab", code: "Tab", shiftKey: true }) === "browser stopped");
document.fullscreenElement = {};
ok("but not in full screen", s.fire("keydown", { key: "Tab", code: "Tab", shiftKey: true }) === "browser noVNC");
document.fullscreenElement = null;
s.detach(); ok("nothing is left behind", !Object.keys(s.on).length);
s = screen(false);
ok("elsewhere Ctrl+C is noVNC's", s.fire("keydown", { key: "c", code: "KeyC", ctrlKey: true }) === "browser noVNC");
ok("and Ctrl+V waits too", s.fire("keydown", { key: "v", code: "KeyV", ctrlKey: true }) === "browser stopped" && !s.log.length);
ok("key codes", keysymOf("Enter") === 0xff0d && keysymOf("é") === 0xe9 && keysymOf("漢") === 0x01006f22 && keysymOf("F5") === undefined);

// With Android apps, a move goes ahead of each press, and everything after it waits and keeps its order.
class FakeEvent { constructor(type, init) { Object.assign(this, init, { type }); } preventDefault() {} stopImmediatePropagation() { this.stopped = true; } }
globalThis.MouseEvent = FakeEvent; globalThis.CustomEvent = FakeEvent;
const heard = {}, got = [], canvas = { getBoundingClientRect: () => ({ left: 0, width: 1000 }), dispatchEvent: (e) => { heard[e.type]?.(e); if (!e.stopped) got.push(`${e.type} ${(e.detail || e).clientX} ${e.buttons ?? ""}`.trim()); if (e.type === "mousedown") document.captureElement = canvas; } };   // as noVNC does
const page = { dispatchEvent: (e) => { heard[e.type]?.(e); if (!e.stopped) got.push(`window ${e.type} ${e.clientX}`); if (e.type === "mouseup") document.captureElement = null; }, addEventListener: (t, f, capture) => { heard[t] = capture && f; }, removeEventListener: (t) => { delete heard[t]; } };
const box = { querySelector: () => canvas, contains: (x) => x === canvas }, pause = () => new Promise((r) => { setTimeout(r, 80); });
const off = attachPointer(box, page);
const fire = (type, x, buttons, target = canvas) => { const e = new FakeEvent(type, type.startsWith("gesture") ? { detail: { clientX: x, clientY: 5 }, target } : { clientX: x, clientY: 5, buttons, target }); heard[type](e); return Boolean(e.stopped); };
ok("moving is left alone", !fire("mousemove", 50, 0) && !got.length);
ok("so is a press beside the screen", !fire("mousedown", 50, 1, {}) && !got.length);
ok("a press waits", fire("mousedown", 100, 1) && got.join() === "mousemove 103 0");
ok("and what follows waits too", fire("mousemove", 110, 1) && fire("mouseup", 110, 0, {}) && got.length === 1);
await pause();
ok("then all of it, in order, and noVNC lets go of the mouse", got.join() === "mousemove 103 0,mousedown 100 1,window mousemove 110,window mouseup 110" && !document.captureElement);
got.length = 0; fire("gesturestart", 999); fire("gestureend", 999); await pause();
ok("a tap at the right edge stays inside", got.join() === "mousemove 996 0,gesturestart 999,gestureend 999");
got.length = 0;
got.length = 0; { const e = new FakeEvent("gesturestart", { detail: 0, target: canvas }); heard.gesturestart(e); ok("Safari's own pinch is left alone", !e.stopped && !got.length); }
got.length = 0; fire("mousedown", 100, 1); fire("mousedown", 100, 3); ok("a click beside the screen isn't kept", !fire("mousedown", 5, 1, {})); fire("mouseup", 100, 0); await pause();
ok("two buttons at once: both presses reach the screen", got.join() === "mousemove 103 0,mousedown 100 1,mousedown 100 3,window mouseup 100"); got.length = 0;
ok("a second button joins at once", !fire("mousedown", 100, 3) && !got.length);
fire("mousedown", 100, 1); got.length = 0; off(); await pause();
ok("leaving in the middle leaves nothing behind", !got.length && !Object.keys(heard).length);
console.log(bad ? `${bad} failed` : "all passed");
process.exit(bad ? 1 : 0);
