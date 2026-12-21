// The clock on the sign-in pages: this browser's own time.
"use strict";
function tick() {
  const now = new Date(), parts = new Intl.DateTimeFormat(undefined, { hour: "2-digit", minute: "2-digit" }).formatToParts(now);
  const part = (type) => parts.find((p) => p.type === type)?.value.padStart(2, "0") || "";   // 12 or 24 hours, as set here
  document.getElementById("clock-h").textContent = part("hour");
  document.getElementById("clock-m").textContent = part("minute");
  document.getElementById("clock-day").textContent = now.toLocaleDateString(undefined, { weekday: "long", month: "long", day: "numeric" });
  setTimeout(tick, 60_000 - (Date.now() % 60_000) + 50);
}
tick();
