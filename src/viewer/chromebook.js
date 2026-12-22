// A Chromebook's screen: its virtual display speaks RFB (VNC), which noVNC draws here. Like the Android video it only
// comes through the manager's own signed-in WebSocket relay (/ws/screen/<name>). Built into its own module, which the
// page loads the first time a Chromebook is opened.
/*! The Chromebook screen contains noVNC 1.7.0, Copyright (C) The noVNC authors, under the Mozilla Public License 2.0
 * (https://mozilla.org/MPL/2.0/), unchanged. Its source: https://github.com/novnc/noVNC/tree/v1.7.0
 *
 * noVNC contains pako, under this license:
 *
 * (The MIT License)
 *
 * Copyright (C) 2014-2016 by Vitaly Puzrin
 *
 * Permission is hereby granted, free of charge, to any person obtaining a copy
 * of this software and associated documentation files (the "Software"), to deal
 * in the Software without restriction, including without limitation the rights
 * to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
 * copies of the Software, and to permit persons to whom the Software is
 * furnished to do so, subject to the following conditions:
 *
 * The above copyright notice and this permission notice shall be included in
 * all copies or substantial portions of the Software.
 *
 * THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
 * IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
 * FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
 * AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
 * LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
 * OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN
 * THE SOFTWARE.
 */
import RFB from "@novnc/novnc";
import { attachKeys, attachPointer, chord, LAUNCHER, OVERVIEW } from "./chromebook-keys.js";
import { wsUrl } from "./common.js";

/** Shows the screen in `container`. Returns { stop(), press(name) }. opts: { path, android (has Android apps), onStatus(text), onError(err) } */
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
    const detachers = [attachKeys(container, rfb), ...(opts.android ? [attachPointer(container)] : [])], detach = () => { for (const off of detachers) off(); };
    let connected = false, stopped = false;
    const handle = {
      press(name) { chord(rfb, [name === "launcher" ? LAUNCHER : OVERVIEW]); rfb.focus(); },   // so that typing searches in the launcher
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
