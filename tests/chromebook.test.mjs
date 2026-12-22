// Keyboard and paste for a Chromebook's screen (src/viewer/chromebook-keys.js), with a stand-in for the page and noVNC.
import { attachKeys, keysymOf } from "../src/viewer/chromebook-keys.js";

globalThis.document = { fullscreenElement: null };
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
console.log(bad ? `${bad} failed` : "all passed");
process.exit(bad ? 1 : 0);
