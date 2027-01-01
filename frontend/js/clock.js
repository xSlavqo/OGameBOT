/* Wspólny czas panelu: jeden zegar, clock / dur / ago. */

function pad2(n) {
  return String(n).padStart(2, "0");
}

function warsawParts(ts) {
  const d = new Date(Number(ts) * 1000);
  const fmt = new Intl.DateTimeFormat("en-GB", {
    timeZone: "Europe/Warsaw",
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
    hour12: false,
  });
  const bag = {};
  for (const part of fmt.formatToParts(d)) {
    if (part.type !== "literal") bag[part.type] = part.value;
  }
  return bag;
}

function clock(ts, sec) {
  const n = Number(ts);
  if (!n) return "—";
  const now = warsawParts(Date.now() / 1000);
  const at = warsawParts(n);
  const hm = pad2(at.hour) + ":" + pad2(at.minute) + (sec ? ":" + pad2(at.second) : "");
  const today = now.year + "-" + now.month + "-" + now.day;
  const day = at.year + "-" + at.month + "-" + at.day;
  if (day === today) return hm;
  const noonUtc = Date.UTC(Number(now.year), Number(now.month) - 1, Number(now.day) + 1, 12, 0, 0);
  const tom = warsawParts(noonUtc / 1000);
  const tomorrow = tom.year + "-" + tom.month + "-" + tom.day;
  if (day === tomorrow) return "jutro " + hm;
  return at.day + "." + at.month + " " + hm;
}

function dur(s) {
  const n = Number(s);
  if (!Number.isFinite(n)) return "—";
  const total = Math.max(0, Math.round(n));
  if (total <= 0) return "0s";
  const h = Math.floor(total / 3600);
  const m = Math.floor((total % 3600) / 60);
  const x = total % 60;
  if (h > 0) return h + "h " + pad2(m) + "m";
  return m + "m " + pad2(x) + "s";
}

function ago(ts) {
  const n = Number(ts);
  if (!n) return "—";
  const s = Math.max(0, Math.floor(Date.now() / 1000 - n));
  if (s < 60) return "przed chwilą";
  const m = Math.floor(s / 60);
  if (m < 60) return m + " min temu";
  return Math.floor(m / 60) + "h " + pad2(m % 60) + "m temu";
}

function timebarHtml(start, end, color) {
  const s = Number(start) || 0;
  const e = Number(end) || 0;
  if (!(e > 0)) return "";
  const now = Date.now() / 1000;
  const span = e - (s > 0 ? s : now);
  const pct = span > 0 ? Math.max(0, Math.min(100, ((now - (s > 0 ? s : now)) / span) * 100)) : 100;
  const rem = e - now;
  const tone = color || "var(--crystal)";
  return (
    `<div class="timebar" data-tb-start="${s}" data-tb-end="${e}" data-tb-color="${tone}">` +
    `<span class="tb-start">${clock(s)}</span>` +
    `<div class="timebar-track"><div class="timebar-fill" style="width:${pct.toFixed(1)}%;background:${tone}"></div></div>` +
    `<span class="tb-end">${clock(e)}</span>` +
    `<b class="tb-rem" style="color:${rem > 0 ? tone : "var(--ok)"}">${rem > 0 ? "za " + dur(rem) : "gotowe"}</b>` +
    `</div>`
  );
}

function tickTimebars() {
  const now = Date.now() / 1000;
  document.querySelectorAll(".timebar[data-tb-end]").forEach((bar) => {
    const start = Number(bar.getAttribute("data-tb-start") || 0);
    const end = Number(bar.getAttribute("data-tb-end") || 0);
    const tone = bar.getAttribute("data-tb-color") || "var(--crystal)";
    const span = end - (start > 0 ? start : now);
    const pct = span > 0 ? Math.max(0, Math.min(100, ((now - (start > 0 ? start : now)) / span) * 100)) : 100;
    const rem = end - now;
    const fill = bar.querySelector(".timebar-fill");
    const label = bar.querySelector(".tb-rem");
    if (fill) fill.style.width = pct.toFixed(1) + "%";
    if (label) {
      label.textContent = rem > 0 ? "za " + dur(rem) : "gotowe";
      label.style.color = rem > 0 ? tone : "var(--ok)";
    }
  });
}

let pageClockTimer = 0;

function startPageClock() {
  if (pageClockTimer) return;
  pageClockTimer = setInterval(() => {
    if (typeof tickPageClock === "function") tickPageClock();
    else tickTimebars();
  }, 1000);
}
