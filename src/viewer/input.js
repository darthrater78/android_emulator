// Keyboard, mouse, touch and clipboard for the Video view.
// Phones and tablets get touch (a mouse drag scrolls). Desktops get a real mouse: hover,
// right-click, and dragging or resizing windows.
import {
  AndroidKeyCode,
  AndroidKeyEventAction,
  AndroidKeyEventMeta as Meta,
  AndroidMotionEventAction,
  ScrcpyPointerId,
} from "@yume-chan/scrcpy";

const ON_MAC = /Mac|iPhone|iPad/.test(globalThis.navigator?.platform || "");
const MODIFIERS = new Set(["ControlLeft", "ControlRight", "AltLeft", "AltRight", "ShiftLeft", "ShiftRight", "MetaLeft", "MetaRight"]);
// Browser MouseEvent.button -> Android button bit. MouseEvent.buttons already uses Android's bits.
const BUTTON_BITS = [1, 4, 2, 8, 16];
const WHEEL_STEP = 100;   // pixels of browser scroll per Android scroll step

export async function sendKey(controller, keyCode, metaState = 0) {
  await controller.injectKeyCode({ action: AndroidKeyEventAction.Down, keyCode, repeat: 0, metaState });
  await controller.injectKeyCode({ action: AndroidKeyEventAction.Up, keyCode, repeat: 0, metaState });
}

export function metaOf(e, metaAsCtrl = false) {
  const ctrl = e.ctrlKey || (metaAsCtrl && e.metaKey);
  return (e.shiftKey ? Meta.Shift | Meta.ShiftLeft : 0) | (ctrl ? Meta.Ctrl | Meta.CtrlLeft : 0) |
    (e.altKey ? Meta.Alt | Meta.AltLeft : 0) | (e.metaKey && !metaAsCtrl ? Meta.Meta | Meta.MetaLeft : 0);
}

function canvasPoint(canvas, size, e) {
  const r = canvas.getBoundingClientRect();
  const { w, h } = size();
  // The canvas is letterboxed with object-fit: contain.
  const scale = Math.min(r.width / w, r.height / h);
  const x = Math.round((e.clientX - r.left - (r.width - w * scale) / 2) / scale);
  const y = Math.round((e.clientY - r.top - (r.height - h * scale) / 2) / scale);
  return { pointerX: Math.max(0, Math.min(w, x)), pointerY: Math.max(0, Math.min(h, y)), videoWidth: w, videoHeight: h };
}

function attachTouch(canvas, controller, size) {
  const down = new Set();
  const touch = (action, e) => controller.injectTouch({
    action, pointerId: e.pointerType === "mouse" ? ScrcpyPointerId.Finger : BigInt(e.pointerId),
    ...canvasPoint(canvas, size, e), pressure: action === AndroidMotionEventAction.Up ? 0 : 1, actionButton: 0, buttons: 0,
  }).catch(() => {});
  canvas.addEventListener("pointerdown", (e) => {
    e.preventDefault();
    canvas.focus();
    canvas.setPointerCapture(e.pointerId);
    down.add(e.pointerId);
    touch(AndroidMotionEventAction.Down, e);
  });
  canvas.addEventListener("pointermove", (e) => {
    if (down.has(e.pointerId)) { e.preventDefault(); touch(AndroidMotionEventAction.Move, e); }
  });
  const up = (e) => {
    if (!down.delete(e.pointerId)) return;
    e.preventDefault();
    touch(AndroidMotionEventAction.Up, e);
  };
  canvas.addEventListener("pointerup", up);
  canvas.addEventListener("pointercancel", up);
}

// Pressing a second button while one is held arrives as a pointermove, so buttons are tracked by comparing e.buttons.
function attachMouse(canvas, controller, size) {
  let held = 0;
  const send = (action, e, actionButton, buttons) => controller.injectTouch({
    action, pointerId: ScrcpyPointerId.Mouse, ...canvasPoint(canvas, size, e), pressure: buttons ? 1 : 0, actionButton, buttons,
  }).catch(() => {});
  const sync = (e, now) => {
    for (const bit of BUTTON_BITS) {
      if ((now & bit) === (held & bit)) continue;
      held ^= bit;
      send(held & bit ? AndroidMotionEventAction.Down : AndroidMotionEventAction.Up, e, bit, held);
    }
  };
  canvas.addEventListener("pointerdown", (e) => {
    e.preventDefault();
    canvas.focus();
    canvas.setPointerCapture(e.pointerId);
    sync(e, e.buttons);
  });
  canvas.addEventListener("pointermove", (e) => {
    sync(e, e.buttons);
    send(held ? AndroidMotionEventAction.Move : AndroidMotionEventAction.HoverMove, e, 0, held);
  });
  canvas.addEventListener("pointerup", (e) => { e.preventDefault(); sync(e, e.buttons); });
  canvas.addEventListener("pointercancel", (e) => sync(e, 0));
}

export function attachPointerInput(canvas, controller, size, desktop) {
  if (desktop) attachMouse(canvas, controller, size); else attachTouch(canvas, controller, size);
  canvas.addEventListener("contextmenu", (e) => e.preventDefault());
  const step = (delta, mode) => Math.max(-1, Math.min(1, -(mode === 1 ? delta * 40 : delta) / WHEEL_STEP));
  canvas.addEventListener("wheel", (e) => {
    e.preventDefault();
    controller.injectScroll({
      ...canvasPoint(canvas, size, e), scrollX: step(e.deltaX, e.deltaMode), scrollY: step(e.deltaY, e.deltaMode), buttons: desktop ? e.buttons : 0,
    }).catch(() => {});
  }, { passive: false });
}

// Google's desktop image signs in as Android user 10, but scrcpy only reaches user 0's clipboard: a paste is typed
// instead. scrcpy takes up to 300 bytes per message and skips characters Android's keyboard map doesn't have.
async function typeText(controller, text) {
  const chars = [...text.replace(/\r\n?/g, "\n")];
  for (let i = 0; i < chars.length; i += 70) await controller.injectText(chars.slice(i, i + 70).join(""));
}

export function attachKeyInput(canvas, controller, desktop, onMac = ON_MAC) {
  const held = new Map();   // KeyboardEvent.code -> Android key code, so everything is released on blur
  const key = (action, keyCode, metaState, repeat = 0) => controller.injectKeyCode({ action, keyCode, repeat, metaState }).catch(() => {});
  const releaseAll = () => {
    for (const code of held.values()) key(AndroidKeyEventAction.Up, code, 0);
    held.clear();
  };
  canvas.addEventListener("keydown", (e) => {
    if (e.isComposing) return;
    const full = Boolean(document.fullscreenElement);
    if (e.key === "Tab" && e.shiftKey && !full) return;      // lets keyboard users leave the screen
    if (e.code === "KeyV" && (onMac ? e.metaKey : e.ctrlKey) && !e.altKey) return;   // the browser's paste event follows
    const typed = e.key.length === 1 && !e.ctrlKey && !e.metaKey && (!e.altKey || e.getModifierState("AltGraph"));
    if (typed) {                                              // text, so every keyboard layout works
      e.preventDefault();
      controller.injectText(e.key).catch(() => {});
      return;
    }
    if (onMac && e.key === "Meta") return;                    // Cmd only counts together with a key (Cmd+C = Ctrl+C)
    const keyCode = e.key === "Escape" && !desktop ? AndroidKeyCode.AndroidBack : AndroidKeyCode[e.code];
    if (keyCode === undefined) return;
    e.preventDefault();
    if (onMac && e.metaKey) {                                 // macOS sends no keyup for keys pressed with Cmd
      sendKey(controller, keyCode, metaOf(e, true)).catch(() => {});
      return;
    }
    held.set(e.code, keyCode);
    key(AndroidKeyEventAction.Down, keyCode, metaOf(e), e.repeat && !MODIFIERS.has(e.code) ? 1 : 0);
  });
  canvas.addEventListener("keyup", (e) => {
    const keyCode = held.get(e.code);
    if (keyCode === undefined) return;
    e.preventDefault();
    held.delete(e.code);
    key(AndroidKeyEventAction.Up, keyCode, metaOf(e));
  });
  canvas.addEventListener("blur", releaseAll);
  canvas.addEventListener("paste", (e) => {
    const content = e.clipboardData?.getData("text");
    if (!content) return;
    e.preventDefault();
    if (desktop) typeText(controller, content).catch(() => {});
    else controller.setClipboard({ sequence: 0n, paste: true, content }).catch(() => {});
  });
}

// Text copied in Android goes to this computer's clipboard, only while the screen has keyboard focus.
export function attachClipboard(canvas, clipboard) {
  clipboard?.pipeTo(new WritableStream({
    async write(text) {
      if (document.activeElement !== canvas) return;
      try { await navigator.clipboard.writeText(text); } catch { /* the browser refused: nothing to do */ }
    },
  })).catch(() => {});
}
