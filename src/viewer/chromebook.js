// A Chromebook's screen: its virtual display speaks RFB (VNC), which noVNC draws here. Like the Android video it only
// comes through the manager's own signed-in WebSocket relay (/ws/screen/<name>). Built into its own module, which the
// page loads the first time a Chromebook is opened.
import RFB from "@novnc/novnc";
import { attachKeys, chord, LAUNCHER } from "./chromebook-keys.js";
import { wsUrl } from "./common.js";

/** Shows the screen in `container`. Returns { stop(), press(name) }. opts: { path, onStatus(text), onError(err) } */
export function start(container, opts) {
  const status = opts.onStatus || (() => {});
  return new Promise((resolve, reject) => {
    status("Connecting to the Chromebook…");
    container.replaceChildren();
    const rfb = new RFB(container, wsUrl(opts.path), { shared: true, wsProtocols: ["binary"] });
    rfb.scaleViewport = true;
    rfb.background = "transparent";
    rfb.qualityLevel = 9;            // the connection is local: sharp text matters more than size
    rfb.compressionLevel = 1;
    const detach = attachKeys(container, rfb);
    let connected = false, stopped = false;
    const handle = {
      press(name) { if (name === "launcher") chord(rfb, [LAUNCHER]); },
      async stop() { stopped = true; detach(); rfb.disconnect(); container.replaceChildren(); },
    };
    rfb.addEventListener("connect", () => {
      connected = true;
      const canvas = container.querySelector("canvas");
      canvas?.setAttribute("role", "application");
      canvas?.setAttribute("aria-label", "Chromebook screen. Click to control; keyboard input goes to it while focused. Press Shift+Tab to leave.");
      status("");
      resolve(handle);
    });
    rfb.addEventListener("clipboard", async (e) => {
      if (!container.contains(document.activeElement)) return;
      try { await navigator.clipboard.writeText(e.detail.text); } catch { /* the browser refused: nothing to do */ }
    });
    rfb.addEventListener("disconnect", () => {
      detach();
      if (stopped) return;
      const err = new Error(connected ? "The Chromebook's screen closed." : "Couldn't reach the Chromebook's screen.");
      if (connected) opts.onError?.(err); else reject(err);
    });
  });
}
