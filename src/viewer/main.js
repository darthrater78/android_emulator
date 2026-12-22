// Browser player for the web manager's "Video" view: streams one emulator's
// screen with scrcpy (H.264, decoded by the browser's WebCodecs) and sends
// touch, scroll and keys back. ADB traffic goes through the manager's own
// authenticated WebSocket relay (/ws/adb), never straight to the adb server.
//
// Bundled by tools/build.sh (esbuild) into build/viewer.js, exposed as
// window.AemuVideo. Pinned to scrcpy server 3.3.3: the jar the installer
// fetches must be exactly that version.
import { AdbServerClient } from "@yume-chan/adb";
import { AdbScrcpyClient, AdbScrcpyOptions3_3_3 } from "@yume-chan/adb-scrcpy";
import {
  AndroidKeyCode,
  DefaultServerPath,
} from "@yume-chan/scrcpy";
import {
  BitmapVideoFrameRenderer,
  WebCodecsVideoDecoder,
  WebGLVideoFrameRenderer,
} from "@yume-chan/scrcpy-decoder-webcodecs";
import { MaybeConsumable, PushReadableStream } from "@yume-chan/stream-extra";
import { install, upload } from "./apk.js";
import { wsUrl } from "./common.js";
import { attachClipboard, attachKeyInput, attachPointerInput, sendKey } from "./input.js";

export const SCRCPY_VERSION = "3.3.3";

// One WebSocket per adb server connection (the adb protocol opens one per service).
class WebSocketConnector {
  constructor(path) {
    this.path = path;
  }

  connect() {
    return new Promise((resolve, reject) => {
      const ws = new WebSocket(wsUrl(this.path));
      ws.binaryType = "arraybuffer";
      let closedResolve;
      const closed = new Promise((r) => (closedResolve = r));
      let controller;
      const readable = new PushReadableStream((c) => {
        controller = c;
      });
      ws.onmessage = (e) => {
        controller?.enqueue(new Uint8Array(e.data)).catch(() => {});
      };
      ws.onclose = () => {
        try { controller?.close(); } catch { /* already closed */ }
        closedResolve(undefined);
      };
      ws.onerror = () => reject(new Error("adb relay connection failed"));
      const writable = new MaybeConsumable.WritableStream({
        async write(chunk) {
          // Simple backpressure: wait while the socket's buffer is large.
          while (ws.bufferedAmount > 4 * 1024 * 1024) {
            if (ws.readyState !== WebSocket.OPEN) throw new Error("adb relay closed");
            await new Promise((r) => setTimeout(r, 10));
          }
          if (ws.readyState !== WebSocket.OPEN) throw new Error("adb relay closed");
          ws.send(chunk);
        },
        close() { ws.close(); },
        abort() { ws.close(); },
      });
      ws.onopen = () => resolve({ readable, writable, closed, close: () => ws.close() });
    });
  }

  // Reverse tunnels need the browser to accept connections, which it can't:
  // scrcpy is started with tunnelForward instead.
  addReverseTunnel() { throw new Error("reverse tunnels are not supported"); }
  removeReverseTunnel() {}
  clearReverseTunnels() {}
}

export const NAV_KEYS = {
  back: AndroidKeyCode.AndroidBack,
  home: AndroidKeyCode.AndroidHome,
  recents: AndroidKeyCode.AndroidAppSwitch,
  menu: AndroidKeyCode.ContextMenu,
};

function scrcpyOptions(opts) {
  return new AdbScrcpyOptions3_3_3({
    audio: false,            // the emulators run with -no-audio
    control: true,
    tunnelForward: true,     // the browser can't accept reverse tunnels
    videoCodec: "h264",
    maxSize: opts.maxSize || 2560,
    videoBitRate: 10_000_000,
    maxFps: 60,
    stayAwake: true,
    clipboardAutosync: !opts.desktop,   // copied text comes back to the browser
    logLevel: "info",
  });
}

function createCanvas(container) {
  const canvas = document.createElement("canvas");
  canvas.className = "video-canvas";
  canvas.tabIndex = 0;
  canvas.setAttribute("role", "application");
  canvas.setAttribute("aria-label", "Device screen. Click to control; keyboard input goes to the device while focused. Press Shift+Tab to leave.");
  container.replaceChildren(canvas);
  return canvas;
}

function createDecoder(canvas, video, onError) {
  let renderer;
  try { renderer = new WebGLVideoFrameRenderer(canvas); } catch { renderer = new BitmapVideoFrameRenderer(canvas); }
  const decoder = new WebCodecsVideoDecoder({ codec: video.metadata.codec, renderer });
  video.stream.pipeTo(decoder.writable).catch((e) => onError?.(e));
  return decoder;
}

function createHandle({ scrcpy, decoder, adb, container, onError }) {
  const controller = scrcpy.controller;
  let stopped = false;
  scrcpy.exited.then(() => { if (!stopped) onError?.(new Error("The video stream ended.")); }).catch(() => {});
  return {
    press(name) { if (Object.hasOwn(NAV_KEYS, name)) sendKey(controller, NAV_KEYS[name]).catch(() => {}); },
    expandSettings() { controller.expandSettingPanel().catch(() => {}); },
    openSettings() { controller.startApp("com.android.settings").catch(() => {}); },
    async stop() {
      stopped = true;
      try { await scrcpy.close(); } catch { /* ignore */ }
      try { decoder.dispose(); } catch { /* ignore */ }
      try { await adb.close(); } catch { /* ignore */ }
      container.replaceChildren();
    },
  };
}

/** The same on a running Chromebook with Android. opts: { name, onProgress(0 to 1), signal } */
export const uploadApk = (files, opts) => upload(opts.name, files, opts.onProgress, opts.signal);

/** Installs an app on a running device. opts: { serial, adbPath, onProgress(0 to 1), signal }. Works without its screen open. */
export async function installApk(files, opts) {
  const adb = await new AdbServerClient(new WebSocketConnector(opts.adbPath || "/ws/adb")).createAdb({ serial: opts.serial });
  try { await install(adb, files, opts.onProgress, opts.signal); } finally { await adb.close().catch(() => {}); }
}

/**
 * Start streaming into `container`. Returns { stop(), press(name) }.
 * opts: { serial, adbPath, serverUrl, maxSize, desktop (real mouse instead of touch), onStatus(text), onError(err) }
 */
export async function start(container, opts) {
  if (!WebCodecsVideoDecoder.isSupported) {
    throw new Error("This browser can't decode video here (WebCodecs needs a current browser and an HTTPS page).");
  }
  const status = opts.onStatus || (() => {});
  const client = new AdbServerClient(new WebSocketConnector(opts.adbPath || "/ws/adb"));

  status("Connecting to the device…");
  const adb = await client.createAdb({ serial: opts.serial });
  let scrcpy = null;
  let decoder = null;
  try {
    status("Installing the video helper…");
    const res = await fetch(opts.serverUrl, { credentials: "same-origin" });
    if (!res.ok || !res.body) throw new Error(`Couldn't load the scrcpy server (${res.status})`);
    await AdbScrcpyClient.pushServer(adb, res.body);

    status("Starting video…");
    scrcpy = await AdbScrcpyClient.start(adb, DefaultServerPath, scrcpyOptions(opts));
    scrcpy.output.pipeTo(new WritableStream({ write: (line) => console.debug("[scrcpy]", line) })).catch(() => {});

    const video = await scrcpy.videoStream;
    const canvas = createCanvas(container);
    decoder = createDecoder(canvas, video, opts.onError);
    status("");

    const size = () => ({ w: decoder.width || video.width, h: decoder.height || video.height });
    attachPointerInput(canvas, scrcpy.controller, size, opts.desktop);
    attachKeyInput(canvas, scrcpy.controller, opts.desktop);
    if (!opts.desktop) attachClipboard(canvas, scrcpy.clipboard);   // see typeText in input.js
    return createHandle({ scrcpy, decoder, adb, container, onError: opts.onError });
  } catch (e) {
    try { await scrcpy?.close(); } catch { /* ignore */ }
    try { decoder?.dispose(); } catch { /* ignore */ }
    try { await adb.close(); } catch { /* ignore */ }
    throw e;
  }
}
