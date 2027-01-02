async function post(path) {
  const res = await fetch(path, { method: "POST" });
  return res.json();
}

async function getJson(path) {
  const res = await fetch(path);
  return res.json();
}

function startSerialPoll(fn, everyMs) {
  let timer = 0;
  let stopped = false;
  async function tick() {
    if (stopped) return;
    const started = Date.now();
    try {
      await fn();
    } catch (_) {}
    if (stopped) return;
    const wait = Math.max(0, Number(everyMs) - (Date.now() - started));
    timer = setTimeout(tick, wait);
  }
  tick();
  return function stopSerialPoll() {
    stopped = true;
    if (timer) clearTimeout(timer);
  };
}

let updateBarHoldUntil = 0;
let updateBarHoldText = "";

function holdUpdateBar(text, ms) {
  updateBarHoldText = String(text || "");
  updateBarHoldUntil = Date.now() + (Number(ms) || 4000);
  const msgEl = document.getElementById("message");
  if (msgEl) msgEl.textContent = updateBarHoldText;
}

function updateBarHeld() {
  return Date.now() < updateBarHoldUntil && Boolean(updateBarHoldText);
}

function esc(text) {
  return String(text ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

const UI_TIP_DELAY_MS = 150;
let uiTipEl = null;
let uiTipTimer = 0;
let uiTipTarget = null;

function uiTipNode() {
  if (uiTipEl) return uiTipEl;
  uiTipEl = document.createElement("div");
  uiTipEl.className = "ui-tip";
  uiTipEl.setAttribute("role", "tooltip");
  uiTipEl.hidden = true;
  document.body.appendChild(uiTipEl);
  return uiTipEl;
}

function uiTipHost(node) {
  if (!(node instanceof Element)) return null;
  return node.closest("[data-tip]");
}

function hideUiTip() {
  if (uiTipTimer) {
    clearTimeout(uiTipTimer);
    uiTipTimer = 0;
  }
  uiTipTarget = null;
  if (uiTipEl) uiTipEl.hidden = true;
}

function placeUiTip(host) {
  const text = String((host && host.getAttribute("data-tip")) || "").trim();
  if (!text) {
    hideUiTip();
    return;
  }
  const tip = uiTipNode();
  tip.textContent = text;
  tip.hidden = false;
  const pad = 8;
  const rect = host.getBoundingClientRect();
  tip.style.left = "0px";
  tip.style.top = "0px";
  const tw = tip.offsetWidth;
  const th = tip.offsetHeight;
  let left = rect.right + 8;
  let top = rect.top + Math.max(0, (rect.height - th) / 2);
  if (left + tw > window.innerWidth - pad) left = rect.left - tw - 8;
  if (left < pad) left = pad;
  if (left + tw > window.innerWidth - pad) {
    left = Math.max(pad, window.innerWidth - tw - pad);
  }
  if (top + th > window.innerHeight - pad) top = window.innerHeight - th - pad;
  if (top < pad) top = pad;
  tip.style.left = `${Math.round(left)}px`;
  tip.style.top = `${Math.round(top)}px`;
}

function scheduleUiTip(host) {
  if (uiTipTarget === host && uiTipEl && !uiTipEl.hidden) return;
  if (uiTipTimer) clearTimeout(uiTipTimer);
  uiTipTarget = host;
  uiTipTimer = setTimeout(() => {
    uiTipTimer = 0;
    if (uiTipTarget === host) placeUiTip(host);
  }, UI_TIP_DELAY_MS);
}

function bindUiTips() {
  if (document.body.dataset.tipsBound === "1") return;
  document.body.dataset.tipsBound = "1";
  document.addEventListener("mouseover", (ev) => {
    const host = uiTipHost(ev.target);
    if (!host) return;
    scheduleUiTip(host);
  });
  document.addEventListener("mouseout", (ev) => {
    const host = uiTipHost(ev.target);
    if (!host) return;
    const next = uiTipHost(ev.relatedTarget);
    if (next === host) return;
    hideUiTip();
  });
  document.addEventListener("scroll", hideUiTip, true);
  window.addEventListener("resize", hideUiTip);
  document.addEventListener("keydown", (ev) => {
    if (ev.key === "Escape") hideUiTip();
  });
}

function formatCountdown(nextAt) {
  if (!nextAt) return null;
  const left = Math.max(0, Math.floor(Number(nextAt) - Date.now() / 1000));
  const m = Math.floor(left / 60);
  const s = left % 60;
  return `${m}:${String(s).padStart(2, "0")}`;
}

function formatExpoTimer(timer) {
  if (!timer || typeof timer !== "object") return "—";
  const phase = String(timer.phase || "idle");
  const labels = {
    flying: "w locie",
    wake: "start za",
    resend_pause: "następna fala za",
    return_confirm: "potwierdzam powrót",
    slots_blocked: "blokada slotów",
    no_astro: "brak slotów ekspo",
    sending: "wysyłka…",
    idle: "bezczynność",
  };
  const label = labels[phase] || phase;
  const cd = formatCountdown(timer.next_at);
  if (cd && (phase === "wake" || phase === "resend_pause" || phase === "return_confirm" || phase === "slots_blocked" || phase === "no_astro")) {
    return `${label} ${cd}`;
  }
  return label;
}

function formatEventboxTimer(eb) {
  if (!eb || typeof eb !== "object") return "—";
  const parts = [];
  if (eb.alert_mode) parts.push("atak");
  const cd = formatCountdown(eb.next_at);
  if (cd) parts.push(`za ${cd}`);
  const h = Number(eb.hostile || 0);
  const n = Number(eb.neutral || 0);
  const f = Number(eb.friendly || 0);
  const bits = [];
  if (h > 0) bits.push(`wrogie ${h}`);
  if (n > 0) bits.push(`neutralne ${n}`);
  if (f > 0) bits.push(`sojusznicze ${f}`);
  if (bits.length) parts.push(bits.join(", "));
  else if (!eb.alert_mode && !cd) parts.push("cisza");
  return parts.join(" · ") || "—";
}

function formatEventboxCompact(eb) {
  if (!eb || typeof eb !== "object") return "";
  const parts = [];
  if (eb.alert_mode) parts.push("atak");
  const cd = formatCountdown(eb.next_at);
  if (cd) parts.push(`za ${cd}`);
  const h = Number(eb.hostile || 0);
  const n = Number(eb.neutral || 0);
  const f = Number(eb.friendly || 0);
  const bits = [];
  if (h > 0) bits.push(`${h} wrog.`);
  if (n > 0) bits.push(`${n} neut.`);
  if (f > 0) bits.push(`${f} soj.`);
  if (bits.length) parts.push(bits.join(" / "));
  else if (!eb.alert_mode && !cd) parts.push("cisza");
  return parts.join(" · ");
}

function cleanNoticeText(text) {
  return String(text || "")
    .replace(/^\[USER\]\s*/i, "")
    .trim();
}

function noticeKindOf(data, note) {
  const kind = String((data && data.notice_kind) || "").toLowerCase();
  if (kind === "ok" || kind === "warn" || kind === "error") return kind;
  const raw = String((data && data.notice) || "");
  if (/^\[USER\]/i.test(raw)) return "ok";
  if (String((data && data.state) || "") === "error") return "error";
  return note ? "warn" : "";
}

function formatFleetLine(data) {
  const fleet = (data && data.fleet) || {};
  const bits = [];
  const slotsMax = Number(fleet.slots_max || 0);
  const slotsUsed = Number(fleet.slots_used || 0);
  if (slotsMax > 0) bits.push(`Sloty ${slotsUsed}/${slotsMax}`);
  const expoMax = Number(fleet.expo_max || 0);
  const expoUsed = Number(fleet.expo_used || 0);
  const phase = String(fleet.expo_phase || (data.expedition_timer && data.expedition_timer.phase) || "");
  if (expoMax > 0) bits.push(`Ekspo ${expoUsed}/${expoMax}`);
  else if (phase === "flying" || expoUsed > 0) bits.push("Ekspo w locie");
  if (fleet.lf_enabled) {
    const done = Number(fleet.lf_done || 0);
    const limit = Number(fleet.lf_limit || 0);
    bits.push(limit > 0 ? `FŻ ${done}/${limit}` : "FŻ");
  }
  const eb = formatEventboxCompact(data && data.eventbox);
  if (eb) bits.push(eb);
  return bits.join(" · ") || "—";
}

function formatUpcomingEta(at) {
  const left = Math.max(0, Math.round(Number(at) - Date.now() / 1000));
  if (left <= 0) return "teraz";
  if (left < 60) return `za ${left}s`;
  const h = Math.floor(left / 3600);
  const m = Math.floor((left % 3600) / 60);
  if (h > 0) return `za ${h}h ${String(m).padStart(2, "0")}m`;
  return `za ${m}m`;
}

let upcomingCache = [];
let upcomingSig = "";

function upcomingSignature(rows) {
  return (rows || [])
    .map((row) => `${row.kind}|${row.label}|${row.detail}|${row.at}`)
    .join(";");
}

function tickUpcomingEtas() {
  const list = document.getElementById("upcoming-list");
  if (!list || !upcomingCache.length) return;
  upcomingCache.forEach((row, i) => {
    const el = list.querySelector(`[data-up="${i}"] .ue`);
    if (!el) return;
    const at = Number(row.at) || 0;
    const left = at - Date.now() / 1000;
    el.textContent = left > 0 ? "za " + dur(left) : "gotowe";
  });
}

function renderUpcoming(rows) {
  const list = document.getElementById("upcoming-list");
  if (!list) return;
  const items = Array.isArray(rows) ? rows : [];
  upcomingCache = items;
  if (!items.length) {
    if (upcomingSig !== "empty") {
      list.innerHTML = `<li class="upcoming-empty">Brak zaplanowanych akcji</li>`;
      upcomingSig = "empty";
    }
    return;
  }
  const sig = upcomingSignature(items);
  if (sig !== upcomingSig) {
    list.innerHTML = items
      .map((row, i) => {
        const label = String(row.label || row.kind || "");
        const detail = String(row.what || row.detail || "—");
        const full = [label, detail, row.goal].filter(Boolean).join(" · ");
        const at = Number(row.at) || 0;
        const left = at - Date.now() / 1000;
        const eta = left > 0 ? "za " + dur(left) : "gotowe";
        return (
          `<li data-up="${i}" data-tip="${esc(full)}">` +
          `<span class="uk kind-${esc(row.kind || "")}" data-tip="${esc(label)}">${esc(clock(at))} ${esc(label)}</span>` +
          `<span class="ud" data-tip="${esc(detail)}">${esc(detail)}</span>` +
          `<span class="ue">${esc(eta)}</span>` +
          `</li>`
        );
      })
      .join("");
    upcomingSig = sig;
    return;
  }
  tickUpcomingEtas();
}

let powerClickLock = false;

function renderPowerButton(data) {
  const btn = document.getElementById("btn-power");
  if (!btn) return;
  const state = String((data && data.state) || "idle").toLowerCase();
  const alive = Boolean(data && data.alive);
  const starting = state === "starting" || (powerClickLock && !alive);
  const stopping = state === "stopping" || (powerClickLock && alive);
  btn.classList.remove("is-start", "is-stop", "is-busy");
  if (starting) {
    btn.disabled = true;
    btn.textContent = "Uruchamianie…";
    btn.classList.add("is-busy");
    return;
  }
  if (stopping) {
    btn.disabled = true;
    btn.textContent = "Zatrzymywanie…";
    btn.classList.add("is-busy");
    return;
  }
  btn.disabled = false;
  if (alive || state === "running") {
    btn.textContent = "Stop";
    btn.classList.add("is-stop");
    return;
  }
  btn.textContent = "Start";
  btn.classList.add("is-start");
}

function formatBotState(raw) {
  const key = String(raw || "idle").toLowerCase();
  const map = {
    idle: "bezczynny",
    starting: "uruchamianie",
    running: "działa",
    stopping: "zatrzymywanie",
    stopped: "zatrzymany",
    error: "błąd",
  };
  return { key: map[key] ? key : "idle", label: map[key] || key };
}

async function refreshStatus() {
  try {
    const data = await (await fetch("/api/status")).json();
    store.api.status = data;
    const stateEl = document.getElementById("state");
    const st = formatBotState(data.state);
    if (stateEl) {
      stateEl.textContent = st.label;
      stateEl.setAttribute("data-state", st.key);
    }
    const msg = String(data.message || "").trim();
    const msgEl = document.getElementById("message");
    if (msgEl) {
      if (updateBarHeld()) {
        if (msgEl.textContent !== updateBarHoldText) msgEl.textContent = updateBarHoldText;
      } else if (msgEl.textContent !== (msg || "—")) {
        msgEl.textContent = msg || "—";
      }
    }

    const notice = document.getElementById("notice");
    const note = cleanNoticeText(data.notice);
    // Bez duplikatu komunikatu / pustego wiersza.
    const showNotice =
      Boolean(note) &&
      note !== msg &&
      !note.toLowerCase().includes(msg.toLowerCase().slice(0, 24));
    if (notice) {
      notice.hidden = !showNotice;
      const nextNote = showNotice ? note : "";
      if (notice.textContent !== nextNote) notice.textContent = nextNote;
      const kind = showNotice ? noticeKindOf(data, note) : "";
      notice.classList.toggle("ok", kind === "ok");
      notice.classList.toggle("warn", kind === "warn");
      notice.classList.toggle("error", kind === "error");
      notice.classList.toggle("alert", kind === "error");
    }

    const fleetEl = document.getElementById("fleet-line");
    if (fleetEl) {
      const line = formatFleetLine(data);
      if (fleetEl.textContent !== line) fleetEl.textContent = line;
      fleetEl.classList.toggle("alert", Boolean(data.eventbox && data.eventbox.alert_mode));
    }

    renderUpcoming(data.upcoming);
    renderPowerButton(data);
    renderExpoNeed(data.expo_need);

    const verEl = document.getElementById("app-version");
    if (verEl && data.version) {
      verEl.textContent = `v${String(data.version).replace(/^v/i, "")}`;
    }
  } catch (err) {
    const stateEl = document.getElementById("state");
    if (stateEl) {
      stateEl.textContent = "brak połączenia";
      stateEl.setAttribute("data-state", "error");
    }
    document.getElementById("message").textContent = "Panel nie odpowiada";
  }
}

let logsPollTimer = null;
let logsStickBottom = true;
let logsMode = "events";
const TAB_STORAGE_KEY = "ogamebot_active_tab";
const KNOWN_TABS = [
  "pulpit",
  "planets",
  "research",
  "fs",
  "expo",
  "dispatch",
  "stats",
  "settings",
];
const TAB_ALIASES = {
  overview: "pulpit",
  fleets: "fs",
  charts: "planets",
  calc: "fs",
  logs: "pulpit",
  quick: "pulpit",
};
let activeTab = "pulpit";
let planetsObjectsSelectedId = "";
let planetsObjectsMoonId = "";
const PLANET_SUBTAB_KEY = "ogame-planet-subtab";
const PLANET_SUBTABS = ["overview", "build", "lf", "lf-research"];
let planetSubtab = "overview";
try {
  const savedSub = String(localStorage.getItem(PLANET_SUBTAB_KEY) || "");
  if (PLANET_SUBTABS.includes(savedSub)) planetSubtab = savedSub;
} catch (_) {}

function readSavedTab() {
  try {
    const raw = String(localStorage.getItem(TAB_STORAGE_KEY) || "");
    const mapped = TAB_ALIASES[raw] || raw;
    if (KNOWN_TABS.includes(mapped)) return mapped;
  } catch (_) {}
  return "pulpit";
}

function saveActiveTab(id) {
  try {
    localStorage.setItem(TAB_STORAGE_KEY, String(id || "pulpit"));
  } catch (_) {}
}

function isChartsTab() {
  return activeTab === "planets";
}

function isPlanetsTab() {
  return activeTab === "planets";
}

function isResearchTab() {
  return activeTab === "research";
}

function isPlanetDataTab() {
  return isChartsTab() || isPlanetsTab() || isResearchTab();
}

function isOverviewTab() {
  return activeTab === "pulpit";
}

let logsDrawerOpen = false;
let logsSeenErrorCount = 0;
try {
  logsSeenErrorCount = Number(localStorage.getItem("ogameLogsSeenErrors") || 0) || 0;
} catch (_) {}

function openLogs() {
  logsDrawerOpen = true;
  const drawer = document.getElementById("logs-drawer");
  const btn = document.getElementById("btn-logs");
  if (drawer) drawer.hidden = false;
  if (btn) btn.setAttribute("aria-expanded", "true");
  logsStickBottom = true;
  refreshLogs();
  markLogsErrorsSeen();
  if (logsPollTimer) logsPollTimer();
  logsPollTimer = startSerialPoll(refreshLogs, 1500);
}

function closeLogs() {
  logsDrawerOpen = false;
  const drawer = document.getElementById("logs-drawer");
  const btn = document.getElementById("btn-logs");
  if (drawer) drawer.hidden = true;
  if (btn) btn.setAttribute("aria-expanded", "false");
  if (logsPollTimer) {
    logsPollTimer();
    logsPollTimer = null;
  }
}

async function refreshLogsBadge() {
  const badge = document.getElementById("logs-error-count");
  if (!badge) return;
  try {
    const data = await (await fetch("/api/logs?tail=2000&mode=errors")).json();
    const lines = Array.isArray(data && data.lines) ? data.lines.filter(Boolean) : [];
    const n = lines.length;
    let seenRaw = null;
    try {
      seenRaw = localStorage.getItem("ogameLogsSeenErrors");
    } catch (_) {}
    if (logsDrawerOpen || seenRaw == null) {
      logsSeenErrorCount = n;
      try {
        localStorage.setItem("ogameLogsSeenErrors", String(n));
      } catch (_) {}
    }
    const fresh = Math.max(0, n - logsSeenErrorCount);
    badge.hidden = fresh <= 0;
    badge.textContent = String(fresh);
  } catch (_) {}
}

function markLogsErrorsSeen() {
  refreshLogsBadge();
}

function logLineClass(line) {
  const text = String(line || "");
  if (/\bERROR\b/.test(text)) return "log-error";
  if (/\bWARNING\b/.test(text)) return "log-warning";
  if (text.includes("[USER]")) return "log-user";
  if (/\bDEBUG\b/.test(text)) return "log-debug";
  return "log-info";
}

function renderLogLines(lines) {
  return (lines || [])
    .map((line) => `<span class="log-line ${logLineClass(line)}">${esc(line)}</span>`)
    .join("\n");
}

function setLogsMode(mode) {
  const next = String(mode || "events");
  logsMode = next === "errors" || next === "debug" ? next : "events";
  document.querySelectorAll(".logs-mode-btn").forEach((btn) => {
    btn.classList.toggle("is-active", btn.getAttribute("data-logs-mode") === logsMode);
  });
  logsStickBottom = true;
  refreshLogs();
}

async function refreshLogs() {
  const body = document.getElementById("logs-body");
  if (!body) return;
  try {
    const data = await (await fetch(`/api/logs?tail=500&mode=${encodeURIComponent(logsMode)}`)).json();
    const lines = Array.isArray(data && data.lines)
      ? data.lines
      : String((data && data.text) || "").split("\n");
    const html = renderLogLines(lines);
    const nearBottom =
      body.scrollHeight - body.scrollTop - body.clientHeight < 40;
    if (logsStickBottom || nearBottom) {
      body.innerHTML = html;
      body.scrollTop = body.scrollHeight;
      logsStickBottom = true;
    } else {
      body.innerHTML = html;
    }
  } catch (err) {
    body.textContent = "Nie udało się wczytać logów.";
  }
}

function shipsLine(ships, total) {
  if (ships && typeof ships === "object") {
    const parts = Object.entries(ships).map(([k, v]) => `${k}: ${v}`);
    if (parts.length) return parts.join(" · ");
  }
  return total ? `Statki: ${total}` : "";
}

function cargoLine(cargo) {
  if (!cargo || typeof cargo !== "object") return "";
  const parts = Object.entries(cargo)
    .filter(([, v]) => Number(v) > 0)
    .map(([k, v]) => `${k}: ${Number(v).toLocaleString("pl-PL")}`);
  return parts.length ? parts.join(" · ") : "";
}

function fmtDelta(n) {
  const v = Number(n) || 0;
  if (v > 0) return `+${v}`;
  return String(v);
}

function flightShipsHtml(t) {
  const sent = t.ships_sent || {};
  const ret = t.ships_return || {};
  const delta = t.ships_delta || {};
  const keys = [
    ...new Set([...Object.keys(sent), ...Object.keys(ret), ...Object.keys(delta)]),
  ];
  if (!keys.length) {
    const fallback = shipsLine(t.ships, t.ships_total);
    return fallback ? `<div class="fleet-ships">${esc(fallback)}</div>` : "";
  }
  const showCompare =
    Object.keys(ret).length > 0 || Object.keys(delta).length > 0;
  const parts = keys.map((k) => {
    const a = Number(sent[k]) || 0;
    const dRaw = delta[k];
    const b =
      Object.keys(ret).length > 0
        ? Number(ret[k]) || 0
        : dRaw != null
          ? Math.max(0, a + Number(dRaw))
          : Number((t.ships || {})[k]) || a;
    const d = dRaw != null ? Number(dRaw) : b - a;
    if (showCompare) {
      const cls = d > 0 ? "gain" : d < 0 ? "loss" : "";
      const dHtml = d
        ? ` <span class="ship-delta ${cls}">${esc(fmtDelta(d))}</span>`
        : "";
      return `<span class="ship-pair">${esc(k)} ${a}→${b}${dHtml}</span>`;
    }
    return `<span class="ship-pair">${esc(k)} ${a || b}</span>`;
  });
  return `<div class="fleet-ships flight-ships">${parts.join(" · ")}</div>`;
}

function flightMetaHtml(t) {
  const id = t.flight_id ? `<span class="flight-id">${esc(t.flight_id)}</span>` : "";
  const outcome = String(t.flight_outcome || "");
  let badge = "";
  if (outcome === "total_loss" || t.flight_status === "lost") {
    badge = `<span class="flight-badge lost">utrata</span>`;
  } else if (outcome === "ship_loss") {
    badge = `<span class="flight-badge loss">strata</span>`;
  } else if (outcome === "ship_gain") {
    badge = `<span class="flight-badge gain">statki+</span>`;
  } else if (outcome === "resources") {
    badge = `<span class="flight-badge loot">łup</span>`;
  }
  if (!id && !badge) return "";
  return `<div class="flight-meta">${id}${badge}</div>`;
}

let _statsDays = 7;
let _statsCharts = {};

const RESULT_LABELS = {
  nothing: "Nic",
  ressources: "Surowce",
  resources: "Surowce",
  darkmatter: "Antymateria",
  shipwrecks: "Statki",
  navigation: "Nawigacja",
  pirates: "Piraci",
  aliens: "Obcy",
  item: "Przedmiot",
};

const SHIP_SHORT = {
  202: "MT",
  203: "DT",
  204: "LM",
  205: "CM",
  206: "Krążownik",
  207: "OW",
  208: "Kolonizator",
  209: "Recykler",
  210: "Sonda",
  211: "Bombowiec",
  213: "Niszczyciel",
  214: "GS",
  215: "Pancernik",
  218: "Rozpruwacz",
  219: "Pionier",
};

function resultLabel(r) {
  const key = String(r || "").toLowerCase();
  return RESULT_LABELS[key] || key || "?";
}

function shipLabel(sid, names) {
  const key = String(sid);
  if (SHIP_SHORT[key]) return SHIP_SHORT[key];
  if (names && names[key]) return names[key];
  return `#${key}`;
}

function fmtNum(n) {
  return (Number(n) || 0).toLocaleString("pl-PL");
}

function fmtShortRes(n) {
  const v = Number(n) || 0;
  const abs = Math.abs(v);
  if (abs >= 1e9) {
    return (v / 1e9).toLocaleString("pl-PL", { maximumFractionDigits: 1 }) + "G";
  }
  if (abs >= 1e6) {
    return (v / 1e6).toLocaleString("pl-PL", { maximumFractionDigits: 1 }) + "M";
  }
  if (abs >= 1e3) {
    return (v / 1e3).toLocaleString("pl-PL", { maximumFractionDigits: 1 }) + "k";
  }
  return fmtNum(v);
}

function periodBounds(period, now = new Date()) {
  const startToday = new Date(now);
  startToday.setHours(0, 0, 0, 0);
  const endToday = new Date(startToday);
  endToday.setDate(endToday.getDate() + 1);
  const p = String(period || "today");
  if (p === "all") return null;
  if (p === "today") return { start: startToday.getTime(), end: endToday.getTime() };
  if (p === "yesterday") {
    const start = new Date(startToday);
    start.setDate(start.getDate() - 1);
    return { start: start.getTime(), end: startToday.getTime() };
  }
  if (p === "days2") {
    const start = new Date(startToday);
    start.setDate(start.getDate() - 2);
    return { start: start.getTime(), end: endToday.getTime() };
  }
  if (p === "week") {
    const start = new Date(startToday);
    start.setDate(start.getDate() - 7);
    return { start: start.getTime(), end: endToday.getTime() };
  }
  if (p === "month") {
    const start = new Date(startToday);
    start.setDate(start.getDate() - 30);
    return { start: start.getTime(), end: endToday.getTime() };
  }
  return null;
}

function filterReportsByPeriod(reports, period) {
  const bounds = periodBounds(period);
  if (!bounds) return Array.isArray(reports) ? reports.slice() : [];
  return (reports || []).filter((r) => {
    const ts = (Number(r.ts) || 0) * 1000;
    return ts >= bounds.start && ts < bounds.end;
  });
}

function aggregateReports(reports) {
  const byResult = {};
  let metal = 0;
  let crystal = 0;
  let deuterium = 0;
  let darkMatter = 0;
  const ships = {};
  let withLoot = 0;
  let navFaster = 0;
  let navSlower = 0;
  for (const r of reports || []) {
    const result = String(r.result || "unknown");
    byResult[result] = (byResult[result] || 0) + 1;
    const res = r.resources || {};
    const m = Number(res.metal) || 0;
    const c = Number(res.crystal) || 0;
    const d = Number(res.deuterium) || 0;
    const dm = Number(r.dark_matter) || 0;
    metal += m;
    crystal += c;
    deuterium += d;
    darkMatter += dm;
    let gained = false;
    for (const [sid, amount] of Object.entries(r.ships || {})) {
      const n = Number(amount) || 0;
      if (n <= 0) continue;
      gained = true;
      ships[sid] = (ships[sid] || 0) + n;
    }
    if (m || c || d || dm || gained) withLoot += 1;
    const nav = r.navigation;
    if (nav && typeof nav === "object") {
      const mult = Number(nav.returnTimeMultiplier);
      const hours = Number(nav.returnTimeAbsoluteIncreaseHours) || 0;
      if (hours > 0 || (Number.isFinite(mult) && mult > 1)) navSlower += 1;
      else if (Number.isFinite(mult) && mult < 1) navFaster += 1;
    }
  }
  return {
    reports: (reports || []).length,
    with_loot: withLoot,
    by_result: byResult,
    resources: { metal, crystal, deuterium },
    dark_matter: darkMatter,
    ships,
    navigation: { faster: navFaster, slower: navSlower },
  };
}

function formatReportDate(ts) {
  const n = Number(ts) || 0;
  if (!n) return "—";
  const d = new Date(n * 1000);
  if (Number.isNaN(d.getTime())) return "—";
  return d.toLocaleString("pl-PL", {
    day: "2-digit",
    month: "2-digit",
    year: "numeric",
    hour: "2-digit",
    minute: "2-digit",
    hour12: false,
  });
}

function pctBar(n, max) {
  const v = Number(n) || 0;
  const m = Math.max(1, Number(max) || 1);
  return Math.max(0, Math.min(100, Math.round((v / m) * 100)));
}

const LF_RACE_ORDER = ["Ludzie", "Rock'talowie", "Mechy", "Kaeleshowie"];
const LF_SIZE_LABELS = { normal: "normal", big: "big", huge: "huge" };

function aggregateLfReports(reports) {
  const byResult = { artifacts: 0, lifeform_xp: 0, ship_lost: 0, nothing: 0 };
  const artifactsBySize = { normal: 0, big: 0, huge: 0 };
  const xpByRace = {};
  let artifactsTotal = 0;
  let xpTotal = 0;
  let shipsLost = 0;
  for (const r of reports || []) {
    const result = String(r.result || "nothing");
    byResult[result] = (byResult[result] || 0) + 1;
    const found = Number(r.artifacts_found) || 0;
    if (found > 0 || result === "artifacts") {
      artifactsTotal += found;
      const size = String(r.artifacts_size || "normal").toLowerCase();
      artifactsBySize[size] = (artifactsBySize[size] || 0) + found;
    }
    const xp = Number(r.xp_gained) || 0;
    const race = String(r.lifeform_name || "").trim();
    if (result === "lifeform_xp" || xp > 0 || race) {
      xpTotal += xp;
      const key = race || "?";
      if (!xpByRace[key]) xpByRace[key] = { xp: 0, hits: 0 };
      xpByRace[key].xp += xp;
      xpByRace[key].hits += 1;
    }
    shipsLost += Number(r.ships_lost) || 0;
  }
  return {
    total_runs: (reports || []).length,
    by_result: byResult,
    artifacts_total: artifactsTotal,
    artifacts_by_size: artifactsBySize,
    xp_total: xpTotal,
    xp_by_race: xpByRace,
    ships_lost: shipsLost,
  };
}

function lfRaceRows(xpByRace) {
  const rows = [];
  const seen = new Set();
  for (const name of LF_RACE_ORDER) {
    const slot = xpByRace[name] || { xp: 0, hits: 0 };
    rows.push({ name, xp: Number(slot.xp) || 0, hits: Number(slot.hits) || 0 });
    seen.add(name);
  }
  for (const [name, slot] of Object.entries(xpByRace || {})) {
    if (seen.has(name)) continue;
    rows.push({
      name,
      xp: Number((slot && slot.xp) || 0),
      hits: Number((slot && slot.hits) || 0),
    });
  }
  return rows;
}

function renderLfStatsCard(reports) {
  const filtered = filterReportsByPeriod(reports, _statsPeriod);
  const stats = aggregateLfReports(filtered);
  const sizeRows = ["normal", "big", "huge"]
    .map((size) => {
      const n = Number((stats.artifacts_by_size || {})[size]) || 0;
      return `<span class="stats-chip kind-lf-art"><span class="stats-chip-label">${esc(LF_SIZE_LABELS[size] || size)}</span><span class="stats-chip-val">${esc(fmtNum(n))}</span></span>`;
    })
    .join("");
  const raceMax = Math.max(1, ...lfRaceRows(stats.xp_by_race).map((r) => r.xp));
  const raceBlocks = lfRaceRows(stats.xp_by_race)
    .map((row) => {
      const p = pctBar(row.xp, raceMax);
      return `
        <div class="stats-meter kind-lf-xp">
          <div class="stats-meter-head">
            <span class="stats-dot"></span>
            <span class="stats-meter-label">${esc(row.name)}</span>
            <span class="stats-meter-val">${esc(fmtNum(row.xp))} XP · ${esc(row.hits)}</span>
          </div>
          <div class="stats-meter-track"><div class="stats-meter-fill" style="width:${p}%"></div></div>
        </div>`;
    })
    .join("");
  const emptyRuns = Number((stats.by_result || {}).nothing) || 0;
  return `
    <section class="stats-card stats-lf">
      <div class="stats-card-head">
        <h3>Odkrycia Form Życia</h3>
        <span class="stats-card-tag">loty 61</span>
      </div>
      <div class="stats-lf-kpis">
        <div class="stats-lf-kpi">
          <div class="stats-hero-num">${esc(stats.total_runs)}</div>
          <div class="stats-hero-cap">lotów</div>
        </div>
        <div class="stats-lf-kpi">
          <div class="stats-hero-num">${esc(fmtNum(stats.artifacts_total))}</div>
          <div class="stats-hero-cap">Artefakty</div>
        </div>
        <div class="stats-lf-kpi">
          <div class="stats-hero-num">${esc(fmtNum(stats.xp_total))}</div>
          <div class="stats-hero-cap">XP ras</div>
        </div>
        <div class="stats-lf-kpi">
          <div class="stats-hero-num">${esc(emptyRuns)}</div>
          <div class="stats-hero-cap">puste loty</div>
        </div>
        <div class="stats-lf-kpi warn">
          <div class="stats-hero-num">${esc(stats.ships_lost)}</div>
          <div class="stats-hero-cap">Pioniery utracone</div>
        </div>
      </div>
      <div class="stats-lf-sizes">${sizeRows}</div>
      <div class="stats-meters">${raceBlocks}</div>
    </section>`;
}

function statsChart(id) {
  const el = document.getElementById(id);
  if (!el || typeof echarts === "undefined") return null;
  if (_statsCharts[id]) return _statsCharts[id];
  _statsCharts[id] = echarts.init(el);
  return _statsCharts[id];
}

function renderStatsCharts(data) {
  const loot = Array.isArray(data.loot_days) ? data.loot_days : [];
  const ships = Array.isArray(data.ships_days) ? data.ships_days : [];
  const labels = loot.map((row) => row.label);
  const lootChart = statsChart("stats-loot-chart");
  if (lootChart) {
    lootChart.setOption({
      backgroundColor: "transparent",
      tooltip: { trigger: "axis" },
      legend: { data: ["Metal", "Kryształ", "Deuter"], textStyle: { color: "#c5d0df" } },
      grid: { left: 48, right: 16, top: 36, bottom: 28 },
      xAxis: { type: "category", data: labels, axisLabel: { color: "#9aabc0" } },
      yAxis: { type: "value", axisLabel: { color: "#9aabc0" } },
      series: [
        { name: "Metal", type: "bar", stack: "loot", data: loot.map((row) => row.metal), itemStyle: { color: "#aab6c6" } },
        { name: "Kryształ", type: "bar", stack: "loot", data: loot.map((row) => row.crystal), itemStyle: { color: "#4fb3ff" } },
        { name: "Deuter", type: "bar", stack: "loot", data: loot.map((row) => row.deuterium), itemStyle: { color: "#2fe0b4" } },
      ],
    });
  }
  const shipChart = statsChart("stats-ships-chart");
  if (shipChart) {
    shipChart.setOption({
      backgroundColor: "transparent",
      tooltip: {
        trigger: "axis",
        formatter(items) {
          const idx = items && items[0] ? items[0].dataIndex : 0;
          const row = ships[idx] || {};
          const bits = [`${row.label || ""}`, `Pancerniki: ${fmtNum(row.pancernik || 0)}`, `reszta: ${fmtNum(row.other || 0)}`];
          const extra = row.other_by || {};
          Object.keys(extra)
            .sort()
            .forEach((name) => bits.push(`${name}: ${fmtNum(extra[name])}`));
          return bits.join("<br>");
        },
      },
      legend: { data: ["Pancerniki", "reszta"], textStyle: { color: "#c5d0df" } },
      grid: { left: 48, right: 16, top: 36, bottom: 28 },
      xAxis: { type: "category", data: ships.map((row) => row.label), axisLabel: { color: "#9aabc0" } },
      yAxis: { type: "value", axisLabel: { color: "#9aabc0" } },
      series: [
        { name: "Pancerniki", type: "bar", data: ships.map((row) => row.pancernik), itemStyle: { color: "#b48cff" } },
        { name: "reszta", type: "bar", data: ships.map((row) => row.other), itemStyle: { color: "#5b6472" } },
      ],
    });
  }
  const fsChart = statsChart("stats-fs-chart");
  if (fsChart) {
    const pts = Array.isArray(data.fs_points) ? data.fs_points : [];
    fsChart.setOption({
      backgroundColor: "transparent",
      tooltip: { trigger: "axis" },
      grid: { left: 64, right: 16, top: 24, bottom: 28 },
      xAxis: {
        type: "category",
        data: pts.map((row) => clock(row.arr_at, true)),
        axisLabel: { color: "#9aabc0" },
      },
      yAxis: { type: "value", axisLabel: { color: "#9aabc0" } },
      series: [
        {
          name: "metal_eq",
          type: "line",
          data: pts.map((row) => Math.round(row.metal_eq || 0)),
          itemStyle: { color: "#b48cff" },
          lineStyle: { color: "#b48cff" },
          symbolSize: 8,
        },
      ],
    });
  }
}

async function refreshStats() {
  const box = document.getElementById("stats-body");
  if (!box) return;
  try {
    const data = await (await fetch(`/api/stats?days=${_statsDays}`, { cache: "no-store" })).json();
    const gap = String(data.gap_note || "");
    const fromTxt = data.history_from_label ? `dane od ${data.history_from_label}` : "brak historii";
    const lootSum = data.loot_sum || {};
    const lootAvg = data.loot_avg || {};
    const outcomes = (data.outcomes || [])
      .map(
        (row) =>
          `<div class="stats-outcome"><b>${esc(row.name)}</b> ${esc(fmtNum(row.count))} · ${esc(String(row.pct).replace(".", ","))}%</div>`
      )
      .join("");
    box.innerHTML = `
      <p class="hint">${esc(fromTxt)}${gap ? " · " + esc(gap) : ""} · raportów w okresie: ${esc(fmtNum(data.reports || 0))}</p>
      <section class="stats-card">
        <div class="stats-card-head"><h3>Łup z wypraw na dobę</h3></div>
        <div id="stats-loot-chart" class="stats-chart"></div>
        <p class="stats-foot">Suma: M ${esc(fmtNum(lootSum.metal))} · K ${esc(fmtNum(lootSum.crystal))} · D ${esc(fmtNum(lootSum.deuterium))}
          · średnio na dobę: M ${esc(fmtNum(Math.round(lootAvg.metal || 0)))} · K ${esc(fmtNum(Math.round(lootAvg.crystal || 0)))} · D ${esc(fmtNum(Math.round(lootAvg.deuterium || 0)))}</p>
      </section>
      <section class="stats-card">
        <div class="stats-card-head"><h3>Znalezione statki na dobę</h3><span class="stats-card-tag">Pancerniki ${esc(fmtNum(data.pancernik_sum || 0))}</span></div>
        <div id="stats-ships-chart" class="stats-chart"></div>
      </section>
      <section class="stats-card">
        <div class="stats-card-head"><h3>Wyniki wypraw</h3></div>
        <div class="stats-outcomes">${outcomes}</div>
      </section>
      <section class="stats-card">
        <div class="stats-card-head"><h3>Wartość floty FS</h3><span class="stats-card-tag">${esc(data.fs_note || "")}</span></div>
        <div id="stats-fs-chart" class="stats-chart"></div>
      </section>`;
    _statsCharts = {};
    renderStatsCharts(data);
  } catch (_) {
    box.innerHTML = `<p class="fleets-empty">Nie udało się wczytać statystyk.</p>`;
  }
}

function renderStatsSummary(reports) {
  const box = document.getElementById("stats-summary-body");
  if (!box) return;
  const filtered = filterReportsByPeriod(reports, "all");
  const stats = aggregateReports(filtered);
  const lfCard = "";
  if (!stats.reports) {
    box.innerHTML = `<div class="stats-summary"><p class="fleets-empty">Brak raportów w tym okresie.</p>${lfCard}</div>`;
    return;
  }

  const resultChips = Object.entries(stats.by_result)
    .sort((a, b) => b[1] - a[1])
    .map(([k, v]) => {
      const key = String(k || "unknown").toLowerCase();
      return `<span class="stats-pill result-${esc(key)}"><b>${esc(v)}</b>${esc(resultLabel(k))}</span>`;
    })
    .join("");

  const foundRows = [
    { label: "Metal", n: stats.resources.metal, kind: "metal" },
    { label: "Kryształ", n: stats.resources.crystal, kind: "crystal" },
    { label: "Deuter", n: stats.resources.deuterium, kind: "deuterium" },
    { label: "Antymateria", n: stats.dark_matter, kind: "am" },
  ];
  const foundMax = Math.max(1, ...foundRows.map((r) => Number(r.n) || 0));
  const nav = stats.navigation || {};
  const foundBlocks = foundRows
    .map((row) => {
      const p = pctBar(row.n, foundMax);
      return `
        <div class="stats-meter kind-${esc(row.kind)}">
          <div class="stats-meter-head">
            <span class="stats-dot"></span>
            <span class="stats-meter-label">${esc(row.label)}</span>
            <span class="stats-meter-val">${esc(fmtNum(row.n))}</span>
          </div>
          <div class="stats-meter-track"><div class="stats-meter-fill" style="width:${p}%"></div></div>
        </div>`;
    })
    .join("");
  const navBlock =
    nav.faster || nav.slower
      ? `<div class="stats-nav-row">
          <span class="stats-nav-pill up">↑ szybciej <b>${esc(nav.faster || 0)}</b></span>
          <span class="stats-nav-pill down">↓ wolniej <b>${esc(nav.slower || 0)}</b></span>
        </div>`
      : "";

  const nameMap = {};
  for (const r of filtered) {
    for (const [sid, name] of Object.entries(r.ship_names || {})) {
      if (name) nameMap[sid] = name;
    }
  }
  const shipEntries = Object.entries(stats.ships || {})
    .filter(([, v]) => Number(v) > 0)
    .sort((a, b) => Number(b[1]) - Number(a[1]));
  const shipMax = Math.max(1, ...shipEntries.map(([, n]) => Number(n) || 0));
  const shipBlocks = shipEntries.length
    ? shipEntries
        .map(([sid, n]) => {
          const p = pctBar(n, shipMax);
          return `
            <div class="stats-meter kind-ship">
              <div class="stats-meter-head">
                <span class="stats-dot"></span>
                <span class="stats-meter-label">${esc(shipLabel(sid, nameMap))}</span>
                <span class="stats-meter-val gain">+${esc(fmtNum(n))}</span>
              </div>
              <div class="stats-meter-track"><div class="stats-meter-fill" style="width:${p}%"></div></div>
            </div>`;
        })
        .join("")
    : `<p class="stats-empty-card">Brak znalezionych statków</p>`;

  const lootPct = Math.round(((Number(stats.with_loot) || 0) / Math.max(1, stats.reports)) * 100);

  box.innerHTML = `
    <div class="stats-summary">
      <div class="stats-hero">
        <div class="stats-hero-kpi">
          <div class="stats-hero-num">${esc(stats.reports)}</div>
          <div class="stats-hero-cap">raportów</div>
        </div>
        <div class="stats-hero-kpi accent">
          <div class="stats-hero-num">${esc(stats.with_loot)}</div>
          <div class="stats-hero-cap">z łupem · ${esc(lootPct)}%</div>
        </div>
        <div class="stats-hero-pills">${resultChips}</div>
      </div>
      <div class="stats-cols">
        <section class="stats-card">
          <div class="stats-card-head">
            <h3>Znaleziono</h3>
            <span class="stats-card-tag">surowce / AM</span>
          </div>
          <div class="stats-meters">${foundBlocks}${navBlock}</div>
        </section>
        <section class="stats-card">
          <div class="stats-card-head">
            <h3>Statki</h3>
            <span class="stats-card-tag">łup floty</span>
          </div>
          <div class="stats-meters">${shipBlocks}</div>
        </section>
      </div>
      ${lfCard}
    </div>`;
}

function renderStatsPanel() {
  refreshStats();
}

function openStats() {
  refreshStats();
}

function closeStats() {}

function formatClock(ts) {
  const n = Number(ts);
  if (!n) return "";
  const d = new Date(n * 1000);
  if (Number.isNaN(d.getTime())) return "";
  return d.toLocaleTimeString("pl-PL", {
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
    hour12: false,
  });
}

function legTs(leg, field) {
  if (!leg) return 0;
  return Number(leg[field]) || 0;
}

function shortPlace(name, coords) {
  const n = String(name || "").trim();
  const c = String(coords || "").trim();
  if (n && n !== c && n !== "?") return n;
  return c ? `[${c}]` : "?";
}

/** Punkty trasy + odcinki między nimi (dolot → B, powrót → A, …). */
function tripRouteModel(t, aName, aCoords, bName, bCoords) {
  const oneWay = t.layout === "one_way";
  const expo = t.layout === "expedition";
  const out = t.outbound || null;
  const hold = t.hold || null;
  const ret = t.return || null;

  const start =
    legTs(out, "start_at") ||
    (legTs(out, "arrival_time") && legTs(out, "duration_s")
      ? legTs(out, "arrival_time") - legTs(out, "duration_s")
      : 0) ||
    legTs(hold, "start_at") ||
    legTs(ret, "start_at");

  let outAt = legTs(out, "arrival_time");
  const holdAt = legTs(hold, "arrival_time");
  const retAt = legTs(ret, "arrival_time");

  // zły pomiar: out≈hold → etykiety i stopy siedzą w tym samym miejscu
  const minHold = 900;
  let startAt = start;
  if (expo && holdAt > 0 && outAt > 0 && holdAt - outAt < minHold) {
    const flight =
      (retAt > holdAt ? retAt - holdAt : 0) ||
      legTs(out, "duration_s") ||
      legTs(ret, "duration_s") ||
      0;
    outAt = holdAt - Math.max(minHold, 3600);
    if (flight > 0) startAt = outAt - flight;
  }

  const stops = [];
  if (startAt > 0) {
    stops.push({
      at: startAt,
      kind: "start",
      place: aName,
      coords: aCoords,
    });
  }
  if (outAt > 0) {
    stops.push({
      at: outAt,
      kind: "out",
      place: bName,
      coords: bCoords,
    });
  }
  if (expo && holdAt > 0) {
    stops.push({
      at: holdAt,
      kind: "hold",
      place: bName,
      coords: bCoords,
    });
  }
  if (!oneWay && retAt > 0) {
    stops.push({
      at: retAt,
      kind: "ret",
      place: aName,
      coords: aCoords,
    });
  }

  const segs = [];
  for (let i = 0; i < stops.length - 1; i++) {
    const from = stops[i];
    const to = stops[i + 1];
    let action = "lot";
    if (from.kind === "start" && to.kind === "out") action = "dolot";
    else if (from.kind === "out" && to.kind === "hold") action = "eksplo";
    else if (from.kind === "hold" && to.kind === "ret") action = "powrót";
    else if (from.kind === "out" && to.kind === "ret") action = "powrót";
    else if (from.kind === "start" && to.kind === "ret") action = "powrót";
    segs.push({
      fromAt: from.at,
      toAt: to.at,
      action,
      toward: to.place,
      towardCoords: to.coords,
    });
  }

  const t0 = stops.length ? stops[0].at : 0;
  const t1 = stops.length ? stops[stops.length - 1].at : 0;
  return { stops, segs, start: t0, end: t1 };
}

function tripTimelineHtml(t, aName, aCoords, bName, bCoords) {
  const { stops, segs, start, end } = tripRouteModel(
    t,
    aName,
    aCoords,
    bName,
    bCoords
  );
  const span = Math.max(1, end - start);
  const nowSec = Math.floor(Date.now() / 1000);
  let nowPct = 0;
  if (start > 0 && end > start) {
    if (nowSec <= start) nowPct = 0;
    else if (nowSec >= end) nowPct = 100;
    else nowPct = ((nowSec - start) / span) * 100;
  } else {
    const active = t.outbound || t.hold || t.return || {};
    nowPct = Boolean(active.done)
      ? 100
      : Math.round((Number(active.progress) || 0) * 100);
  }
  nowPct = Math.max(0, Math.min(100, nowPct));
  const done = nowPct >= 100 || t.phase === "done";

  const pctOf = (at) => {
    if (!(start > 0 && end > start)) return 0;
    return Math.max(0, Math.min(100, ((at - start) / span) * 100));
  };

  const segHtml = segs
    .map((s) => {
      const left = pctOf(s.fromAt);
      const right = pctOf(s.toAt);
      const width = Math.max(0, right - left);
      const dst = shortPlace(s.toward, s.towardCoords);
      const active =
        !done && nowPct >= left && nowPct < right + 0.01 ? " active" : "";
      const past = nowPct >= right ? " past" : "";
      // bardzo krótki odcinek (zły hold) — bez etykiety, żeby nie siedziała na stopach
      const lab =
        width < 2.5
          ? ""
          : `<span class="fleet-route-seg-lab">
            <span class="act">${esc(s.action)}</span>
            <span class="arrow">→</span>
            <span class="dst" title="${esc(s.toward)}">${esc(dst)}</span>
          </span>`;
      return `
        <div class="fleet-route-seg${active}${past}" style="left:${left}%;width:${width}%">
          ${lab}
        </div>`;
    })
    .join("");

  const stopHtml = stops
    .map((p, i) => {
      const pct = pctOf(p.at);
      const clock = formatClock(p.at);
      const label = shortPlace(p.place, p.coords);
      const edge =
        i === 0 ? " edge-start" : i === stops.length - 1 ? " edge-end" : "";
      const pastStop = nowPct >= pct - 0.05 ? " past" : "";
      return `
        <div class="fleet-route-stop ${esc(p.kind)}${edge}${pastStop}" style="left:${pct}%">
          <span class="fleet-route-dot"></span>
          <span class="fleet-route-stop-clock">${esc(clock || "—")}</span>
          <span class="fleet-route-stop-name" title="${esc(p.place)}">${esc(
            label
          )}</span>
        </div>`;
    })
    .join("");

  if (!stops.length) {
    return `<p class="fleets-empty" style="margin:0.3rem 0">Brak osi czasu</p>`;
  }

  return `
    <div class="fleet-route${done ? " done" : ""}">
      <div class="fleet-route-rail">
        <div class="fleet-route-fill" style="width:${nowPct}%"></div>
        ${segHtml}
        ${stopHtml}
        ${
          done
            ? ""
            : `<div class="fleet-route-now" style="left:${nowPct}%" title="teraz"></div>`
        }
      </div>
    </div>`;
}

function ownMissionKinds(trips, counts) {
  const c = counts || {};
  const fromApi = {
    attack: Number(c.own_attack),
    transport: Number(c.own_transport),
    spy: Number(c.own_spy),
    expo: Number(c.own_expo),
  };
  if (
    Number.isFinite(fromApi.attack) &&
    Number.isFinite(fromApi.transport) &&
    Number.isFinite(fromApi.spy) &&
    Number.isFinite(fromApi.expo)
  ) {
    return fromApi;
  }
  const k = { attack: 0, transport: 0, spy: 0, expo: 0 };
  for (const t of trips || []) {
    if (t.is_own === false) continue;
    if (String(t.phase || "") === "done") continue;
    const m = Number(t.mission_type) || 0;
    if (m === 1 || m === 2 || m === 9) k.attack += 1;
    else if (m === 3) k.transport += 1;
    else if (m === 6) k.spy += 1;
    else if (m === 15) k.expo += 1;
  }
  return k;
}

function renderFleetKinds(trips, counts) {
  const box = document.getElementById("fleets-kinds");
  if (!box) return;
  const k = ownMissionKinds(trips, counts);
  // tylko rodzaje, które teraz robimy
  const parts = [];
  if (k.attack > 0) parts.push(`ataki ${k.attack}`);
  if (k.transport > 0) parts.push(`transport ${k.transport}`);
  if (k.spy > 0) parts.push(`szpieg ${k.spy}`);
  if (k.expo > 0) parts.push(`ekspo ${k.expo}`);
  box.textContent = parts.join(" · ");
  box.hidden = parts.length === 0;
}

const FLEETS_SORT_KEY = "ogamebot.fleetsSort";
let calcMeta = null;
let calcTab = "flight";
let calcTimer = null;
let calcParamsFilled = false;

function fmtDuration(totalS) {
  let s = Math.max(0, Math.round(Number(totalS) || 0));
  const d = Math.floor(s / 86400);
  s %= 86400;
  const hms = [Math.floor(s / 3600), Math.floor((s % 3600) / 60), s % 60]
    .map((n) => String(n).padStart(2, "0"))
    .join(":");
  return d ? `${d} d ${hms}` : hms;
}

function calcBody(selectId) {
  const id = document.getElementById(selectId).value;
  return ((calcMeta && calcMeta.bodies) || []).find((b) => b.id === id) || null;
}

async function openCalc() {
  try {
    calcMeta = await (await fetch("/api/calc/meta")).json();
  } catch (err) {
    document.getElementById("calc-account").textContent = "brak połączenia";
    return;
  }
  if (!calcParamsFilled) fillCalcParams();
  renderCalcForms();
  if (calcTab === "universe") renderUniversePane();
  else runCalc();
}

function fillCalcParams() {
  const params = calcMeta.params || {};
  document.querySelectorAll("#calc-overlay [data-param]").forEach((el) => {
    const value = params[el.dataset.param];
    if (el.type === "checkbox") el.checked = Boolean(value);
    else el.value = value ?? "";
  });
  calcParamsFilled = true;
}

function readCalcFields(attr) {
  const out = {};
  document.querySelectorAll(`#calc-overlay [data-${attr}]`).forEach((el) => {
    out[el.dataset[attr]] = el.type === "checkbox" ? el.checked : el.value;
  });
  return out;
}

function syncCalcFacilities() {
  const body = calcBody("calc-build-body");
  const fac = (body && body.facilities) || {};
  document.querySelectorAll("#calc-overlay [data-fac]").forEach((el) => {
    el.value = fac[el.dataset.fac] ?? 0;
  });
}

function closeCalc() {}

function universeRowValue(row) {
  if (row && row.on === true) return { text: "tak", cls: " is-on" };
  if (row && row.on === false) return { text: "nie", cls: " is-off" };
  if (row && row.value != null && row.value !== "") return { text: String(row.value), cls: "" };
  return { text: "—", cls: "" };
}

function renderUniversePane() {
  const uni = (calcMeta && calcMeta.universe) || {};
  const meta = document.getElementById("universe-scan-meta");
  const titleEl = document.getElementById("universe-scan-title");
  const grid = document.getElementById("universe-scan-rows");
  if (meta) {
    const at = Number(uni.scanned_at || 0);
    meta.textContent = at ? `ostatni skan: ${formatReportDate(at)}` : "jeszcze nie skanowano";
  }
  if (titleEl) {
    const title = String(uni.title || "").trim();
    titleEl.hidden = !title;
    titleEl.textContent = title;
  }
  if (grid) {
    const rows = Array.isArray(uni.rows) ? uni.rows : [];
    if (!rows.length) {
      grid.innerHTML = '<p class="muted object-empty">Kliknij skan — bot otworzy okno ustawień serwera, odczyta i zamknie.</p>';
    } else {
      grid.innerHTML = rows
        .map((row) => {
          const val = universeRowValue(row);
          return (
            `<article class="research-card">` +
            `<div class="research-card-head">` +
            `<span class="research-card-name">${esc(row.text || row.key || "?")}</span>` +
            `<span class="research-card-lvl${val.cls}">${esc(val.text)}</span>` +
            `</div></article>`
          );
        })
        .join("");
    }
  }
  syncUniverseScanButtons(store.api.account);
}

function setCalcTab(name) {
  calcTab = ["build", "research", "universe"].includes(name) ? name : "flight";
  document.querySelectorAll(".calc-tab").forEach((btn) => {
    const on = btn.getAttribute("data-calc-tab") === calcTab;
    btn.classList.toggle("is-active", on);
    btn.classList.toggle("active", on);
    btn.setAttribute("aria-selected", on ? "true" : "false");
  });
  document.querySelectorAll(".calc-pane").forEach((pane) => {
    const key = pane.getAttribute("data-calc-pane");
    const show = calcTab === "research" ? key === "build" : key === calcTab;
    pane.hidden = !show;
  });
  if (calcTab === "universe") {
    renderUniversePane();
    return;
  }
  if (calcMeta) {
    fillCalcItems();
    syncCalcFormMode();
    syncCalcLevels();
  }
  runCalc();
}

function syncCalcFormMode() {
  const research = calcTab === "research";
  document.querySelectorAll(".calc-fac-build").forEach((el) => {
    el.hidden = research;
  });
  document.querySelectorAll(".calc-fac-research").forEach((el) => {
    el.hidden = !research;
  });
}

function fillCalcItems() {
  const items = (calcMeta && calcMeta.items) || {};
  const itemSel = document.getElementById("calc-item");
  if (!itemSel) return;
  const group = (label, list) =>
    `<optgroup label="${label}">${(list || []).map((it) => `<option value="${it.id}">${esc(it.name)}</option>`).join("")}</optgroup>`;
  const prevItem = itemSel.value;
  if (calcTab === "research") {
    itemSel.innerHTML = group("Badania", items.research);
  } else {
    itemSel.innerHTML =
      group("Budynki", items.buildings) + group("Statki i obrona", items.units);
  }
  if (prevItem && [...itemSel.options].some((o) => o.value === prevItem)) itemSel.value = prevItem;
}

function renderCalcForms() {
  document.getElementById("calc-account").textContent = calcMeta.updated_at
    ? `dane z konta: ${formatReportDate(calcMeta.updated_at)}`
    : "brak danych konta — uruchom bota (skan) albo wpisz parametry ręcznie";

  const options = (calcMeta.bodies || [])
    .map((b) => `<option value="${esc(b.id)}">${esc(b.name)} [${esc(b.coords)}]${b.moon ? " (k)" : ""}</option>`)
    .join("");
  ["calc-from-body", "calc-build-body", "calc-to-body"].forEach((id) => {
    const sel = document.getElementById(id);
    if (!sel) return;
    const prev = sel.value;
    sel.innerHTML = options;
    if (prev) sel.value = prev;
  });
  const from = calcBody("calc-from-body");
  const fromInput = document.getElementById("calc-from");
  const toInput = document.getElementById("calc-to");
  if (from && !fromInput.value) fromInput.value = from.coords;
  if (from && !toInput.value) toInput.value = from.coords.replace(/:\d+$/, ":16");

  const ships = document.getElementById("calc-ships");
  const kept = {};
  ships.querySelectorAll("input[data-ship]").forEach((inp) => (kept[inp.dataset.ship] = inp.value));
  ships.innerHTML = (calcMeta.ships || [])
    .map(
      (s) => `<label class="calc-ship">
        <span>${esc(s.name)} <span class="calc-have" data-have="${s.id}" title="Wstaw wszystkie z planety"></span></span>
        <span class="calc-speed" data-speed="${s.id}">—</span>
        <input type="number" min="0" data-ship="${s.id}" value="${esc(kept[s.id] || "")}" placeholder="0" />
      </label>`
    )
    .join("");
  updateCalcHave();

  fillCalcItems();
  syncCalcFormMode();
  syncCalcLevels();
  syncCalcFacilities();
}

function updateCalcHave() {
  const body = calcBody("calc-from-body");
  document.querySelectorAll(".calc-have").forEach((el) => {
    const n = body ? Number(body.ships[el.dataset.have] || 0) : 0;
    el.textContent = n ? `(${fmtNum(n)})` : "";
  });
}

function isCalcUnit(itemId) {
  return ((calcMeta && calcMeta.items.units) || []).some((u) => String(u.id) === String(itemId));
}

function syncCalcLevels() {
  const itemId = document.getElementById("calc-item").value;
  const unit = isCalcUnit(itemId);
  document.querySelectorAll(".calc-levels").forEach((el) => (el.hidden = unit));
  document.querySelector(".calc-qty").hidden = !unit;
  if (unit) return;
  const body = calcBody("calc-build-body");
  const current = body ? Number(body.levels[itemId] || 0) : 0;
  document.getElementById("calc-from-level").value = current;
  document.getElementById("calc-to-level").value = current + 1;
}

function scheduleCalc() {
  if (calcTimer) clearTimeout(calcTimer);
  calcTimer = setTimeout(runCalc, 250);
}

async function postJson(path, body) {
  const res = await fetch(path, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  return res.json();
}

async function runCalc() {
  if (!calcMeta) return;
  if (calcTab === "flight") {
    const ships = {};
    document.querySelectorAll("#calc-ships input[data-ship]").forEach((inp) => {
      const n = Number(inp.value) || 0;
      if (n > 0) ships[inp.dataset.ship] = n;
    });
    const data = await postJson("/api/calc/flight", {
      from: document.getElementById("calc-from").value,
      to: document.getElementById("calc-to").value,
      mission: document.getElementById("calc-mission").value,
      ships,
      params: readCalcFields("param"),
    });
    Object.entries((data && data.speeds) || {}).forEach(([sid, speed]) => {
      const el = document.querySelector(`#calc-ships [data-speed="${sid}"]`);
      if (el) el.textContent = fmtNum(speed);
    });
    renderCalcFlight(data);
  } else {
    const data = await postJson("/api/calc/build", {
      body_id: document.getElementById("calc-build-body").value,
      item_id: document.getElementById("calc-item").value,
      from_level: document.getElementById("calc-from-level").value,
      to_level: document.getElementById("calc-to-level").value,
      quantity: document.getElementById("calc-qty").value,
      technocrat: document.getElementById("calc-technocrat").checked,
      params: readCalcFields("param"),
      facilities: readCalcFields("fac"),
    });
    renderCalcBuild(data);
  }
}

function renderCalcFlight(data) {
  const box = document.getElementById("calc-flight-result");
  if (!data || !data.ok) {
    box.innerHTML = `<p class="calc-error">${esc((data && data.message) || "błąd")}</p>`;
    return;
  }
  const first = data.rows[0];
  const rows = data.rows
    .map(
      (r) => `<tr>
        <td>${r.percent}%</td>
        <td>${fmtDuration(r.seconds)}</td>
        <td>${fmtDuration(r.seconds * 2)}</td>
        <td>${fmtNum(r.deuterium)}</td>
      </tr>`
    )
    .join("");
  const now = Date.now() / 1000;
  const sec = Number(first.seconds) || 0;
  box.innerHTML = `
    <div class="calc-summary">
      <span><span class="muted">Odległość</span> ${fmtNum(first.distance)}</span>
      <span><span class="muted">Czas lotu</span> ${esc(dur(sec))}</span>
      <span><span class="muted">Przylot</span> ${esc(clock(now + sec, true))}</span>
      <span><span class="muted">Powrót</span> ${esc(clock(now + sec * 2, true))}</span>
      <span><span class="muted">Deuter</span> ${fmtNum(first.deuterium)}</span>
    </div>
    <table>
      <thead><tr><th>Prędkość</th><th>W jedną stronę</th><th>Tam i z powrotem</th><th>Deuter</th></tr></thead>
      <tbody>${rows}</tbody>
    </table>`;
}

function renderCalcBuild(data) {
  const box = document.getElementById("calc-build-result");
  if (!data || !data.ok) {
    box.innerHTML = `<p class="calc-error">${esc((data && data.message) || "błąd")}</p>`;
    return;
  }
  const cell = (label, n) => (n ? `<span><span class="muted">${label}</span> ${fmtNum(n)}</span>` : "");
  const capFrom = Number(data.capacity_from);
  const capTo = Number(data.capacity_to);
  const capHtml =
    Number.isFinite(capFrom) && Number.isFinite(capTo) && (capFrom > 0 || capTo > 0)
      ? `<span><span class="muted">Pojemność</span> ${fmtNum(capFrom)} → ${fmtNum(capTo)}</span>`
      : "";
  box.innerHTML = `
    <div class="calc-summary">
      ${cell("Metal", data.metal)}${cell("Kryształ", data.crystal)}${cell("Deuter", data.deuterium)}${cell("Energia", data.energy)}
      <span><span class="muted">Czas</span> ${fmtDuration(data.seconds)}</span>
      ${capHtml}
    </div>
    <p class="muted">${esc(data.facilities || "")}</p>`;
}

function loadSavedFleetsSort() {
  try {
    const saved = localStorage.getItem(FLEETS_SORT_KEY) || "";
    if (saved === "kind" || saved === "return" || saved === "action") {
      return saved;
    }
  } catch (_) {}
  return "action";
}

function readFleetsSort() {
  const sel = document.getElementById("fleets-sort");
  const raw = sel ? sel.value : "";
  if (raw === "kind" || raw === "return" || raw === "action") return raw;
  return loadSavedFleetsSort();
}

function tripActionAt(t) {
  // dolot do celu (cel pośredni: B / :16 przy ekspo)
  return (
    Number((t.outbound || {}).arrival_time) ||
    Number((t.hold || {}).arrival_time) ||
    Number((t.return || {}).arrival_time) ||
    0
  );
}

function tripReturnAt(t) {
  const ret = Number((t.return || {}).arrival_time) || 0;
  if (ret > 0) return ret;
  // lot w jedną stronę — „powrót” = koniec tej misji
  return tripActionAt(t);
}

function missionKindRank(t) {
  const m = Number(t.mission_type) || 0;
  const order = {
    1: 10,
    2: 11,
    9: 12,
    6: 20,
    3: 30,
    4: 40,
    5: 41,
    7: 50,
    8: 60,
    15: 70,
  };
  return order[m] != null ? order[m] : 100 + m;
}

function sortFleetsTrips(trips, mode) {
  const list = [...(trips || [])];
  list.sort((a, b) => {
    // wrogie zawsze na górze
    const ha = String(a.relation || "") === "hostile" ? 0 : 1;
    const hb = String(b.relation || "") === "hostile" ? 0 : 1;
    if (ha !== hb) return ha - hb;

    if (mode === "kind") {
      const ka = missionKindRank(a);
      const kb = missionKindRank(b);
      if (ka !== kb) return ka - kb;
      return tripActionAt(a) - tripActionAt(b);
    }
    if (mode === "return") {
      const ra = tripReturnAt(a);
      const rb = tripReturnAt(b);
      if (ra !== rb) return ra - rb;
      return missionKindRank(a) - missionKindRank(b);
    }
    // action — czas dolotu / wykonania akcji
    const aa = tripActionAt(a);
    const ab = tripActionAt(b);
    if (aa !== ab) return aa - ab;
    return missionKindRank(a) - missionKindRank(b);
  });
  return list;
}

let fleetsActivitySig = null;
let fleetsActivityReady = false;

/** Sygnatura ruchu (bez ETA) — nowa/zmieniona flota → fokus karty Floty. */
function fleetTripsActivitySig(trips) {
  return (trips || [])
    .map((t) =>
      [
        t.flight_id || t.id || "",
        t.mission_type || "",
        t.mission_label || "",
        t.origin_coords || "",
        t.dest_coords || "",
        t.phase || "",
        t.relation || "",
        t.is_own === false ? "0" : "1",
      ].join(":")
    )
    .sort()
    .join("|");
}

let titleBlinkTimer = null;
let titleBlinkOrig = "";
let notifPermissionAsked = false;

function ensureNotifyPermission() {
  if (typeof Notification === "undefined") return;
  if (Notification.permission !== "default") return;
  if (notifPermissionAsked) return;
  notifPermissionAsked = true;
  try {
    Notification.requestPermission();
  } catch (_) {}
}

/** Mruganie tytułu + powiadomienie + próba focus (Windows często mruga Chrome). */
function nudgeBrowserAttention(msg) {
  const text = String(msg || "ruch floty");
  try {
    window.focus();
  } catch (_) {}

  if (!titleBlinkTimer) {
    titleBlinkOrig = document.title || "OGameBOT";
    let on = false;
    let n = 0;
    titleBlinkTimer = setInterval(() => {
      document.title = on ? titleBlinkOrig : `⚠ ${text} · ${titleBlinkOrig}`;
      on = !on;
      if (++n >= 16) {
        clearInterval(titleBlinkTimer);
        titleBlinkTimer = null;
        document.title = titleBlinkOrig;
      }
    }, 700);
  }

  if (typeof Notification === "undefined") return;
  if (Notification.permission === "granted") {
    try {
      const note = new Notification("OGameBOT — obca flota", {
        body: text,
        tag: "ogamebot-fleet",
        renotify: true,
      });
      note.onclick = () => {
        try {
          window.focus();
        } catch (_) {}
        note.close();
      };
    } catch (_) {}
  } else if (Notification.permission === "default") {
    ensureNotifyPermission();
  }
}

function maybeFocusFleetsOnActivity(trips) {
  const sig = fleetTripsActivitySig(trips);
  if (!fleetsActivityReady) {
    fleetsActivityReady = true;
    fleetsActivitySig = sig;
    return;
  }
  if (sig === fleetsActivitySig) return;
  fleetsActivitySig = sig;
  if (!sig) return;
  // Tylko obce floty — własne ekspo / kolonizacja / transport nie mrugają tytułem.
  const hostileTrips = (trips || []).filter(
    (t) => String(t.relation || "") === "hostile"
  );
  if (!hostileTrips.length) return;
  const n = hostileTrips.length;
  const label = n === 1 ? "obca flota" : `obca flota (${n})`;
  if (activeTab !== "fs") showTab("fs");
  nudgeBrowserAttention(label);
}

function fmtAgo(ts) {
  const at = Number(ts) || 0;
  if (at <= 0) return "brak skanu";
  const s = Math.max(0, Math.floor(Date.now() / 1000 - at));
  if (s < 60) return `skan ${s} s temu`;
  if (s < 3600) return `skan ${Math.floor(s / 60)} min temu`;
  return `skan ${Math.floor(s / 3600)} h temu`;
}

function renderFleetsHub(hub) {
  const box = document.getElementById("fleets-hub");
  if (!box) return;
  if (!hub || !hub.id) {
    box.hidden = true;
    box.innerHTML = "";
    return;
  }
  const kind = hub.is_moon ? "księżyc" : "planeta";
  const coords = String(hub.coords || "").trim();
  const where = coords ? ` [${coords}]` : "";
  const stock = `${fmtNum(hub.metal)} / ${fmtNum(hub.crystal)} / ${fmtNum(hub.deuterium)}`;
  const capM = Number(hub.storage_metal) || 0;
  const capK = Number(hub.storage_crystal) || 0;
  const capD = Number(hub.storage_deuterium) || 0;
  const cap =
    capM || capK || capD
      ? ` mag ${fmtNum(capM)} / ${fmtNum(capK)} / ${fmtNum(capD)}`
      : "";
  const inN = Number(hub.incoming_n) || 0;
  const inLine =
    inN > 0
      ? `w drodze ${inN} trans. +${fmtNum(hub.incoming_metal)} / +${fmtNum(
          hub.incoming_crystal
        )} / +${fmtNum(hub.incoming_deuterium)}` +
        (hub.incoming_next_at
          ? ` · najbliższy ${fmtDuration(
              Math.max(0, Number(hub.incoming_next_at) - Date.now() / 1000)
            )}`
          : "")
      : "";
  const expoN = Number(hub.expo_n) || 0;
  const expoLine =
    expoN > 0
      ? `ekspo ${expoN} (łup po zejściu na pasek)` +
        (hub.expo_next_at
          ? ` · powrót ${fmtDuration(
              Math.max(0, Number(hub.expo_next_at) - Date.now() / 1000)
            )}`
          : "")
      : "";
  box.hidden = false;
  box.innerHTML =
    `<div class="fleets-hub-top">` +
    `<span class="fleets-hub-name">Hub ${esc(kind)} ${esc(hub.name || "")}${esc(
      where
    )}</span>` +
    `<span class="fleets-hub-age">${esc(fmtAgo(hub.scanned_at))}</span>` +
    `</div>` +
    `<div class="fleets-hub-res">kupka ${esc(stock)}${esc(cap)}</div>` +
    (inLine ? `<div class="fleets-hub-in">${esc(inLine)}</div>` : "") +
    (expoLine ? `<div class="fleets-hub-in">${esc(expoLine)}</div>` : "") +
    `<div class="fleets-hub-note">${esc(hub.note || "")}</div>`;
}

function renderFleets(data) {
  store.api.fleets = data || null;
  const list = document.getElementById("fleets-list");
  const sourceEl = document.getElementById("fleets-source");
  const countsEl = document.getElementById("fleets-counts");
  renderFleetsHub(data && data.hub);
  renderLfDiscoveryCard(data);

  const source = data.source || "empty";
  sourceEl.textContent =
    source === "live" ? "live" : source === "memory" ? "pamięć" : source;
  sourceEl.className =
    "pill" +
    (source === "live" ? " live" : source === "memory" ? " memory" : "");

  const c = data.counts || {};
  const slotsEl = document.getElementById("fleets-slots");
  if (slotsEl) {
    const fMax = Number(c.fleet_max) || 0;
    const eMax = Number(c.expedition_max) || 0;
    if (fMax > 0 || eMax > 0) {
      const fUsed = Number(c.fleet_used) || 0;
      const eUsed = Number(c.expedition_used) || 0;
      const fPart = fMax > 0 ? `floty ${fUsed}/${fMax}` : "floty —";
      const ePart = eMax > 0 ? `ekspo ${eUsed}/${eMax}` : "ekspo —";
      slotsEl.textContent = `${fPart} · ${ePart}`;
    } else {
      slotsEl.textContent = "sloty —";
    }
  }
  countsEl.textContent = `${c.trips || 0} tras`;

  const trips = Array.isArray(data.trips) ? data.trips : [];
  maybeFocusFleetsOnActivity(trips);
  renderFleetKinds(trips, c);
  if (!trips.length) {
    list.innerHTML =
      '<p class="fleets-empty">Brak danych — uruchom bota na świecie z eventlistą.</p>';
    return;
  }

  const ordered = sortFleetsTrips(trips, readFleetsSort());

  list.innerHTML = ordered
    .map((t) => {
      const ships = shipsLine(t.ships, t.ships_total);
      const cargo = cargoLine(t.cargo);
      const aCoords = t.origin_coords || "?";
      const bCoords = t.dest_coords || "?";
      const aName = t.origin_name || aCoords;
      const bName =
        t.dest_name ||
        (String(bCoords).endsWith(":16") ? "Bezgraniczna dal" : bCoords);
      const oneWay = t.layout === "one_way";
      const relation = t.relation || (oneWay ? "friendly" : "own");
      const tripHtml = tripTimelineHtml(t, aName, aCoords, bName, bCoords);
      const shipsBlock = t.flight_id ? flightShipsHtml(t) : ships
        ? `<div class="fleet-ships">${esc(ships)}</div>`
        : "";
      const hostileRoute =
        relation === "hostile"
          ? `<div class="fleet-hostile-route">${esc(aName)} [${esc(
              aCoords
            )}] → ${esc(bName)} [${esc(bCoords)}]</div>`
          : "";
      return `
        <article class="fleet-card status-${esc(t.phase || "outbound")} relation-${esc(relation)}">
          <div class="fleet-top">
            <span class="fleet-mission">${esc(t.mission_label || "Flota")}</span>
            <span class="fleet-eta">${esc(t.active_eta_label || "—")}</span>
          </div>
          ${hostileRoute}
          ${flightMetaHtml(t)}
          ${tripHtml}
          ${shipsBlock}
          ${cargo ? `<div class="fleet-cargo">${esc(cargo)}</div>` : ""}
        </article>`;
    })
    .join("");
}

async function refreshFleets() {
  try {
    const data = await (await fetch("/api/fleets")).json();
    renderFleets(data);
    if (typeof activeTab !== "undefined" && activeTab === "stats") refreshStats();
  } catch (err) {
    /* panel może jeszcze nie mieć danych */
  }
}

function fillPlanetMoonSelect(selId, currentId, planets) {
  const sel = document.getElementById(selId);
  if (!sel) return;
  const prev = String(currentId || sel.value || "");
  const opts = ['<option value="">— wybierz —</option>'];
  for (const p of planets || []) {
    if (p.is_moon) continue;
    const pid = String(p.planet_id || "");
    if (!pid) continue;
    const label = `${p.name || "?"} [${p.coords || "?"}]`;
    const selected = pid === prev ? " selected" : "";
    opts.push(`<option value="${esc(pid)}"${selected}>${esc(label)}</option>`);
    const moon = p.moon;
    const mid = moon ? String(moon.planet_id || "") : "";
    if (mid) {
      const moonSel = mid === prev ? " selected" : "";
      opts.push(
        `<option value="${esc(mid)}"${moonSel}>${esc(label)} (k)</option>`
      );
    }
  }
  sel.innerHTML = opts.join("");
  if (prev && [...sel.options].some((o) => o.value === prev)) {
    sel.value = prev;
  }
}

function fillExpoHomeSelect(planets) {
  const sel = document.getElementById("expo-home-select");
  if (sel && document.activeElement === sel) return;
  fillPlanetMoonSelect("expo-home-select", (store.settings.expedition_home_planet_id || ""), planets);
}

function fillMoonOnlySelect(selId, currentId, planets) {
  const sel = document.getElementById(selId);
  if (!sel || document.activeElement === sel) return;
  const prev = String(currentId || sel.value || "");
  const opts = ['<option value="">— wybierz —</option>'];
  for (const p of planets || []) {
    const moon = p.moon;
    const mid = moon ? String(moon.planet_id || "") : "";
    if (!mid) continue;
    const label = `${p.name || "?"} [${p.coords || "?"}] (k)`;
    const selected = mid === prev ? " selected" : "";
    opts.push(`<option value="${esc(mid)}"${selected}>${esc(label)}</option>`);
  }
  sel.innerHTML = opts.join("");
  if (prev && [...sel.options].some((o) => o.value === prev)) {
    sel.value = prev;
  }
}

function accountMoonSelectRows(account) {
  const planets = (account && account.planets) || {};
  const moons = (account && account.moons) || {};
  const rows = [];
  for (const moon of Object.values(moons)) {
    if (!moon) continue;
    const mid = String(moon.planet_id || moon.id || "");
    if (!mid) continue;
    const parent = planets[String(moon.parent_planet_id || "")] || {};
    rows.push({
      name: parent.name || moon.name || "?",
      coords: moon.coords || parent.coords || "?",
      moon: { planet_id: mid },
    });
  }
  return rows;
}

function fillContinuousFsMoonSelects(planets) {
  const want = String(
    (store.settings && store.settings.continuous_fs_expo_moon_id) || ""
  );
  let rows = Array.isArray(planets) ? planets : [];
  const hasMoon = rows.some((p) => p && p.moon && p.moon.planet_id);
  if (!hasMoon) {
    rows = accountMoonSelectRows(store.api.account);
  }
  fillMoonOnlySelect("continuous-fs-moon-card", want, rows);
}

function syncContinuousFsUi() {
  const on = Boolean(store.settings && store.settings.continuous_fs_enabled);
  document.querySelectorAll('[data-setting="alarm_fs_enabled"]').forEach((box) => {
    box.disabled = on;
    const row = box.closest(".side-task, .quick-toggle, label");
    if (row) row.classList.toggle("is-disabled", on);
  });
}

function dispatchHubUiLabel() {
  const hub = store.api.dispatch && store.api.dispatch.hub;
  if (hub && hub.select_label) return String(hub.select_label);
  if (hub && hub.flying) return "ruchomy (FS)";
  if (hub && hub.name) return String(hub.name);
  return "ruchomy (FS)";
}

function syncContinuousFsHubUi() {
  const label = dispatchHubUiLabel();
  const hubLab = document.getElementById("dispatch-hub-label");
  if (hubLab) hubLab.textContent = label;
}

function syncDispatchHubSelect() {
  syncContinuousFsHubUi();
}

function fillDispatchHubSelect(_planets) {
  syncContinuousFsHubUi();
}

function fillLfDiscoveryOriginSelect(planets) {
  const sel = document.getElementById("lf-discovery-origin-select");
  if (!sel) return;
  const prev = String((store.settings.lf_discovery_origin_id || "auto") || sel.value || "auto");
  const opts = ['<option value="auto">Auto — szukaj Pionierów</option>'];
  for (const p of planets || []) {
    if (p.is_moon) continue;
    const pid = String(p.planet_id || "");
    if (!pid) continue;
    const label = `${p.name || "?"} [${p.coords || "?"}]`;
    opts.push(`<option value="${esc(pid)}">${esc(label)}</option>`);
    const moon = p.moon;
    const mid = moon ? String(moon.planet_id || "") : "";
    if (mid) {
      opts.push(`<option value="${esc(mid)}">${esc(label)} (k)</option>`);
    }
  }
  sel.innerHTML = opts.join("");
  if (prev && [...sel.options].some((o) => o.value === prev)) {
    sel.value = prev;
  } else {
    sel.value = "auto";
  }
}

function renderLfDiscoveryCard(data) {
  const live = document.getElementById("lf-discovery-live");
  const statusEl = document.getElementById("lf-discovery-status");
  if (!live) return;
  const row = (data && data.lf_discovery) || {};
  const done = Number(row.done_count) || 0;
  const limit = Number(row.limit_count) || 0;
  const count = limit > 0 ? `${done} / ${limit}` : "—";
  const flying = Number(row.flying) || 0;
  const origin = String(row.origin_label || "—");
  const arrow = String(row.next_arrow || "▶");
  const right = Number(row.right_system) || 0;
  const left = Number(row.left_system) || 0;
  const pf = Number(row.pathfinders) || 0;
  const status = String(row.status || "—");
  live.textContent =
    `Odkrycia: ${count} · loty 18: ${flying} · ${origin} · ${arrow} L${left}/P${right} · Pioniery ${pf} · ${status}`;
  if (statusEl) statusEl.textContent = status;
}

function bindLfDiscoveryResetCursors() {
  const btn = document.getElementById("lf-discovery-reset-cursors");
  if (!btn || btn.dataset.bound === "1") return;
  btn.dataset.bound = "1";
  btn.addEventListener("click", async () => {
    btn.disabled = true;
    try {
      const res = await fetch("/api/lf-discovery/reset-cursors", { method: "POST" });
      const data = await res.json();
      if (!data || data.ok === false) {
        window.alert((data && data.message) || "Nie udało się zresetować kursorów");
      }
      await refreshFleets();
    } catch (err) {
      window.alert("Nie udało się zresetować kursorów");
    } finally {
      btn.disabled = false;
    }
  });
}

function fmtSendWhen(row) {
  if (!row || row.is_hub) return "—";
  const code = String(row.skip_code || row.skip || "");
  if (code === "tam_w_locie" || code === "TAM w locie") return "po dolocie";
  if (
    code === "autobudowa" ||
    code === "brak_zadan" ||
    code === "brak_paczki" ||
    code === "brak_huba" ||
    code === "wylaczona" ||
    code === "malo_statkow" ||
    code === "pula" ||
    code === "needs_sync" ||
    code === "dolot_hold"
  )
    return "—";
  if (code === "hub_w_drodze" || code === "po_ladowaniu") {
    const atHub = Number(row.send_at) || 0;
    return atHub ? formatClock(atHub) : "po lądowaniu";
  }
  const at = Number(row.send_at) || 0;
  if (!at) return row.can_send ? "teraz" : "—";
  if (at <= Date.now() / 1000 + 2) return "teraz";
  return formatClock(at);
}

function fmtMKD(m, k, d) {
  return `${fmtNum(m)} / ${fmtNum(k)} / ${fmtNum(d)}`;
}

function dispatchLabSplit(row) {
  const rLab = String(row.research_label || "").trim();
  const bM = Number(row.build_need_metal) || 0;
  const bK = Number(row.build_need_crystal) || 0;
  const bD = Number(row.build_need_deuterium) || 0;
  if (!rLab && bM + bK + bD <= 0) return "";
  const rNeed = fmtMKD(row.research_metal, row.research_crystal, row.research_deuterium);
  const bNeed = fmtMKD(bM, bK, bD);
  const together = fmtMKD(row.metal, row.crystal, row.deuterium);
  const who = rLab ? `Badanie ${rLab}: ${rNeed}` : "Badanie: —";
  return `${who} · budowa ${bNeed} · razem ${together}`;
}

function dispatchOrderName(order) {
  const id = Number(order && order.item_id) || 0;
  const named = id ? gameItemName(id) : "";
  if (named && named !== `#${id}`) {
    const qty = Math.max(1, Number(order.quantity) || 1);
    if (id === 212 || String((order && order.role) || "") === "sat") {
      return `${named} ×${qty}`;
    }
    if (id >= 200) return named;
    const toLevel = Number(order.to_level) || 0;
    let name = toLevel ? `${named} ${toLevel}` : named;
    const satQty = Number(order.sat_qty) || 0;
    if (satQty > 0) name += ` + Satelita słoneczny ×${satQty}`;
    return name;
  }
  return String((order && order.label) || "").trim();
}

function dispatchPackNames(row) {
  if (!row) return "";
  const orders = Array.isArray(row.orders) ? row.orders : [];
  const names = orders.map((o) => dispatchOrderName(o)).filter(Boolean);
  if (names.length) return names.join(" → ");
  return String(row.next_label || "").trim();
}

function budN(n) {
  const v = Number(n) || 0;
  if (v === 1) return "1 budynek";
  if (v >= 2 && v <= 4) return `${v} budynki`;
  return `${v} budynków`;
}

function fmtDispatchRes(n) {
  const v = Number(n) || 0;
  const abs = Math.abs(v);
  if (abs >= 1e9) {
    return (v / 1e9).toLocaleString("pl-PL", { minimumFractionDigits: 1, maximumFractionDigits: 2 }) + "G";
  }
  if (abs >= 1e6) {
    return (v / 1e6).toLocaleString("pl-PL", { minimumFractionDigits: 1, maximumFractionDigits: 1 }) + "M";
  }
  if (abs >= 1e3) {
    return (v / 1e3).toLocaleString("pl-PL", { minimumFractionDigits: 1, maximumFractionDigits: 1 }) + "k";
  }
  return fmtNum(v);
}

function fmtDispatchMkd(m, k, d) {
  return `${fmtDispatchRes(m)} / ${fmtDispatchRes(k)} / ${fmtDispatchRes(d)}`;
}

function fmtDispatchCargo(m, k, d) {
  const bits = [];
  if (Number(m)) bits.push(`${fmtDispatchRes(m)} M`);
  if (Number(k)) bits.push(`${fmtDispatchRes(k)} K`);
  if (Number(d)) bits.push(`${fmtDispatchRes(d)} D`);
  return bits.join(" · ") || "—";
}

function formatClockHm(ts) {
  const n = Number(ts);
  if (!n) return "";
  const d = new Date(n * 1000);
  if (Number.isNaN(d.getTime())) return "";
  return d.toLocaleTimeString("pl-PL", {
    hour: "2-digit",
    minute: "2-digit",
    hour12: false,
  });
}

function fmtDispatchDur(sec) {
  const s = Math.max(0, Math.round(Number(sec) || 0));
  const h = Math.floor(s / 3600);
  const m = Math.floor((s % 3600) / 60);
  const r = s % 60;
  if (h > 0) return `${h}h ${String(m).padStart(2, "0")}m`;
  if (m > 0) return r ? `${m}m ${r}s` : `${m}m`;
  return `${r}s`;
}

function fmtDispatchWait(ts) {
  const left = Math.max(0, Math.round(Number(ts) - Date.now() / 1000));
  if (left < 60) return `za ${left}s`;
  const h = Math.floor(left / 3600);
  const m = Math.floor((left % 3600) / 60);
  if (h > 0) return `za ${h}h ${String(m).padStart(2, "0")}m`;
  return `za ${m}m`;
}

function dispatchPrioRank(row) {
  const p = String(row.priority || "");
  if (p === "pilne") return 0;
  if (p === "wysokie") return 1;
  return 2;
}

function dispatchNeedAt(row) {
  const need = Number(row && row.need_at) || 0;
  if (need > 0) return need;
  return Number(row && row.send_at) || 0;
}

function dispatchGroupSort(a, b) {
  return (
    dispatchPrioRank(a) - dispatchPrioRank(b) ||
    dispatchNeedAt(a) - dispatchNeedAt(b) ||
    String(a.name || "").localeCompare(String(b.name || ""), "pl")
  );
}

function dispatchPackKind(row) {
  const kind = String((row && row.pack_kind) || "");
  if (kind === "research" || kind === "both" || kind === "build" || kind === "lf") return kind;
  if (String((row && row.purpose) || "") === "research" && String((row && row.research_label) || "").trim()) {
    return Array.isArray(row.orders) && row.orders.length ? "both" : "research";
  }
  if (String((row && row.purpose) || "") === "lf") return "lf";
  return "build";
}

function dispatchSourceHint(row) {
  const buildOn = row && row.build_on !== false && row.build_on !== 0;
  const lfOn = !!(row && row.lf_on);
  const researchOn = !!(row && row.research_on);
  if (row && row.build_on === false && !lfOn && !researchOn) return "";
  if (!buildOn && lfOn && !researchOn) return "Tylko FŻ";
  if (!buildOn && researchOn && !lfOn) return "Tylko badania";
  if (!buildOn && lfOn && researchOn) return "FŻ + badania";
  return "";
}

function dispatchPrioPill(row) {
  const kind = dispatchPackKind(row);
  const p = String(row.priority || "");
  const bits = [];
  if (kind === "research" || kind === "both") {
    bits.push(`<span class="dispatch-pill is-badania">BADANIA</span>`);
  }
  if (kind === "lf" || String(row.lf_label || "").trim()) {
    bits.push(`<span class="dispatch-pill is-fz">FŻ</span>`);
  }
  if (p === "pilne") bits.push(`<span class="dispatch-pill is-pilne">PILNE</span>`);
  else if (p === "wysokie") bits.push(`<span class="dispatch-pill is-goni">GONI</span>`);
  else bits.push(`<span class="dispatch-pill is-zwykly">ZWYKŁY</span>`);
  return bits.join("");
}

function dispatchPrioWord(row) {
  const kind = dispatchPackKind(row);
  if (kind === "research" || kind === "both" || String(row.priority || "") === "pilne") return "BADANIA";
  if (String(row.priority || "") === "wysokie") return "GONI";
  return "ZWYKŁY";
}

function dispatchSectionTitle(row) {
  const sec = dispatchSectionOf(row);
  if (sec === "fly") return "Lecą";
  if (sec === "now") return "Wysyłka po lądowaniu";
  if (sec === "queue") return "Zaplanowane";
  if (sec === "hold" && String(row.skip_code || row.skip || "") === "pula") return "Brak w hubie";
  if (sec === "hold") return "Wstrzymane";
  return "";
}

function fmtDispatchWords(m, k, d) {
  return `${fmtDispatchRes(m)} metalu · ${fmtDispatchRes(k)} kryształu · ${fmtDispatchRes(d)} deuteru`;
}

function fmtDispatchHumanDur(sec) {
  const s = Math.max(0, Math.round(Number(sec) || 0));
  if (s < 120) return `${s} s`;
  const h = Math.floor(s / 3600);
  const m = Math.round((s % 3600) / 60);
  if (h > 0) return m ? `${h} h ${m} min` : `${h} h`;
  return `${Math.max(1, Math.round(s / 60))} min`;
}

function dispatchArriveAt(row) {
  const sendAt = Number(row && row.send_at) || 0;
  const eta = Number(row && row.eta_s) || 0;
  if (sendAt > 0 && eta > 0) return sendAt + eta;
  if (eta > 0) return Date.now() / 1000 + eta;
  return 0;
}

function dispatchLiveResearch() {
  const acc = store.api.account;
  const rows = (acc && Array.isArray(acc.research_queue) ? acc.research_queue : []) || [];
  return rows[0] || null;
}

function dispatchQueueTitle(queue) {
  if (queue === "lf_buildings") return "Budynki FŻ";
  if (queue === "lf_research") return "Badania FŻ";
  if (queue === "research") return "Badania";
  return "Budowa";
}

function dispatchStepQueue(order) {
  const q = String((order && order.queue) || "");
  if (q === "research" || q === "lf_research" || q === "lf_buildings") return q;
  return "buildings";
}

function dispatchSatParentName(orders, index) {
  for (let i = index + 1; i < orders.length; i += 1) {
    if (!dispatchIsSat(orders[i])) return dispatchOrderName(orders[i]);
  }
  for (let i = index - 1; i >= 0; i -= 1) {
    if (!dispatchIsSat(orders[i])) return dispatchOrderName(orders[i]);
  }
  return "";
}

function dispatchStepStart(row, orders, index, arriveAt) {
  const now = Date.now() / 1000;
  const kind = dispatchPackKind(row);
  let t = arriveAt > 0 ? arriveAt : now;
  if (kind === "research" || dispatchStepQueue(orders[index]) === "research") {
    const endAt = Number(row.research_end_at) || 0;
    if (!row.lab_idle && endAt > t) t = endAt;
  } else if (row.queue_running && Number(row.remain_s) > 0) {
    const endAt = now + Number(row.remain_s);
    if (endAt > t) t = endAt;
  }
  for (let i = 0; i < index; i += 1) {
    if (dispatchIsSat(orders[i])) continue;
    t += Math.max(0, Number(orders[i].seconds) || 0);
  }
  if (dispatchIsSat(orders[index])) {
    for (let i = index + 1; i < orders.length; i += 1) {
      if (!dispatchIsSat(orders[i])) break;
    }
  }
  return t;
}

function dispatchWhyHtml(row) {
  const orders = Array.isArray(row.orders) ? row.orders.slice() : [];
  if (!orders.length && String(row.research_label || "").trim()) {
    orders.push({
      label: row.research_label,
      item_id: 0,
      to_level: 0,
      metal: row.research_metal || row.cost_metal,
      crystal: row.research_crystal || row.cost_crystal,
      deuterium: row.research_deuterium || row.cost_deuterium,
      seconds: 0,
      queue: "research",
    });
  }
  if (!orders.length) return "";
  const arriveAt = dispatchArriveAt(row);
  const groups = [];
  const byQueue = {};
  orders.forEach((order, index) => {
    const queue = dispatchStepQueue(order);
    if (!byQueue[queue]) {
      byQueue[queue] = [];
      groups.push(queue);
    }
    byQueue[queue].push({ order, index });
  });
  const blocks = groups.map((queue) => {
    const items = byQueue[queue]
      .map(({ order, index }) => {
        const sat = dispatchIsSat(order);
        let name = dispatchOrderName(order);
        if (sat) {
          const parent = dispatchSatParentName(orders, index);
          name = parent ? `${name} (pod ${parent})` : name;
        }
        const start = formatClockHm(dispatchStepStart(row, orders, index, arriveAt));
        const dur = fmtDispatchHumanDur(order.seconds);
        const cost = `${fmtDispatchRes(order.metal)} / ${fmtDispatchRes(order.crystal)} / ${fmtDispatchRes(order.deuterium)}`;
        const kindWord = queue === "research" || queue === "lf_research" ? "badanie" : sat ? "budowa" : "budowa";
        return `<li>${esc(name)} · start ${esc(start || "—")} · ${esc(kindWord)} ${esc(dur)} · koszt ${esc(cost)}</li>`;
      })
      .join("");
    return `<div class="dispatch-queue"><div class="dispatch-queue-title">${esc(dispatchQueueTitle(queue))}</div><ol>${items}</ol></div>`;
  });
  return `<div class="dispatch-why"><div class="dispatch-why-title">Na co:</div>${blocks.join("")}</div>`;
}

function dispatchTakenHtml(row) {
  const orders = Array.isArray(row.orders) ? row.orders : [];
  let costM = 0;
  let costK = 0;
  let costD = 0;
  for (const order of orders) {
    costM += Number(order.metal) || 0;
    costK += Number(order.crystal) || 0;
    costD += Number(order.deuterium) || 0;
  }
  if (!orders.length) {
    costM = Number(row.cost_metal) || 0;
    costK = Number(row.cost_crystal) || 0;
    costD = Number(row.cost_deuterium) || 0;
  }
  const subM = Math.max(0, costM - (Number(row.metal) || 0));
  const subK = Math.max(0, costK - (Number(row.crystal) || 0));
  const subD = Math.max(0, costD - (Number(row.deuterium) || 0));
  if (subM + subK + subD <= 0) {
    return `<div class="dispatch-taken">Odjęte: nic — paczka pokrywa cały koszt.</div>`;
  }
  const stockM = Math.min(subM, Math.max(0, Number(row.stock_metal) || 0));
  const stockK = Math.min(subK, Math.max(0, Number(row.stock_crystal) || 0));
  const stockD = Math.min(subD, Math.max(0, Number(row.stock_deuterium) || 0));
  const mineM = Math.max(0, subM - stockM);
  const mineK = Math.max(0, subK - stockK);
  const mineD = Math.max(0, subD - stockD);
  return (
    `<div class="dispatch-taken">Odjęte: z zapasu na planecie ${esc(fmtDispatchWords(stockM, stockK, stockD))}` +
    ` · kopalnie dorobią do startu ${esc(fmtDispatchWords(mineM, mineK, mineD))}.</div>`
  );
}

function dispatchWaitHtml(row, hub, poolLeft) {
  const sec = dispatchSectionOf(row);
  const sendAt = Number(row.send_at) || 0;
  const arriveAt = dispatchArriveAt(row);
  if (sec === "queue") {
    const kind = dispatchPackKind(row);
    let name = "";
    let endAt = 0;
    if (kind === "research" || kind === "both") {
      const live = dispatchLiveResearch();
      if (live) {
        const to = Number(live.to || live.to_level) || 0;
        name = `${live.name || "badanie"}${to ? ` ${to}` : ""}`;
        endAt = Number(live.end || live.end_at) || Number(row.research_end_at) || 0;
      } else if (Number(row.research_end_at) > 0) {
        name = "obecne badanie";
        endAt = Number(row.research_end_at);
      }
    }
    if (!name && row.queue_running) {
      name = String(row.slot1_label || "obecna budowa");
      endAt = Date.now() / 1000 + (Number(row.remain_s) || 0);
    }
    if (!name) name = "poprzedni krok";
    const endClk = endAt ? formatClockHm(endAt) : "—";
    const sendClk = sendAt ? formatClockHm(sendAt) : "—";
    const arrClk = arriveAt ? formatClockHm(arriveAt) : "—";
    return `<div class="dispatch-wait">Czeka, bo: trwa ${esc(name)} do ${esc(endClk)}. Wysyłka ${esc(sendClk)}, przylot ${esc(arrClk)}.</div>`;
  }
  if (sec === "hold" && String(row.skip_code || row.skip || "") === "pula") {
    const left = poolLeft || {
      metal: Number(hub && hub.pool_metal) || 0,
      crystal: Number(hub && hub.pool_crystal) || 0,
      deuterium: Number(hub && hub.pool_deuterium) || 0,
    };
    const missM = Math.max(0, (Number(row.metal) || 0) - (Number(left.metal) || 0));
    const missK = Math.max(0, (Number(row.crystal) || 0) - (Number(left.crystal) || 0));
    const missD = Math.max(0, (Number(row.deuterium) || 0) - (Number(left.deuterium) || 0));
    if (missM + missK + missD <= 0) {
      return `<div class="dispatch-wait">Czeka, bo: w hubie brakuje surowców po wcześniejszych paczkach.</div>`;
    }
    return `<div class="dispatch-wait">Czeka, bo: w hubie brakuje ${esc(fmtDispatchWords(missM, missK, missD))}.</div>`;
  }
  return "";
}

function dispatchFlightHuman(row) {
  const sec = dispatchSectionOf(row);
  if (sec === "queue" || sec === "hold") return "";
  const sendAt = Number(row.send_at) || Date.now() / 1000;
  const eta = Number(row.eta_s) || 0;
  const arriveAt = dispatchArriveAt(row);
  if (!arriveAt && !eta) return "";
  const mins = Math.max(1, Math.round(eta / 60));
  if (sec === "fly") {
    const arr = dispatchFlyingArrive(row) || arriveAt;
    return `<div class="dispatch-flight">W locie → przylot ${esc(formatClockHm(arr) || "—")} (lot ${mins} min)</div>`;
  }
  return `<div class="dispatch-flight">Wylot ${esc(formatClockHm(sendAt))} → przylot ${esc(formatClockHm(arriveAt))} (lot ${mins} min)</div>`;
}

function dispatchCardTip(row) {
  const bits = [
    `id ${row.planet_id || ""}`,
    `need_at ${row.need_at || 0}`,
    `skip ${row.skip_code || row.skip || ""}`,
    `pack ${row.pack_kind || ""}`,
  ];
  return bits.join(" · ");
}

function dispatchShortBuild(order) {
  const id = Number(order && order.item_id) || 0;
  const raw = String((order && order.label) || "").trim();
  const lvl = (raw.match(/(\d+)\s*$/) || [])[1] || "";
  const names = {
    1: "Kopalnia M",
    2: "Kopalnia K",
    3: "Ekstraktor D",
    4: "Elektrownia",
    12: "Fuzyjna",
    14: "Roboty",
    15: "Nanity",
    21: "Stocznia",
    22: "Magazyn M",
    23: "Magazyn K",
    24: "Zbiornik D",
    31: "Lab",
    33: "Terraformer",
    34: "Depozyt",
    41: "Baza K",
    42: "Falanga",
    43: "Teleporter",
    44: "Silos",
  };
  if (names[id]) return lvl ? `${names[id]} ${lvl}` : names[id];
  return raw
    .replace("Kopalnia metalu", "Kopalnia M")
    .replace("Kopalnia kryształu", "Kopalnia K")
    .replace("Ekstraktor deuteru", "Ekstraktor D")
    .replace("Laboratorium badawcze", "Lab");
}

function dispatchIsSat(order) {
  const id = Number(order && order.item_id) || 0;
  const role = String((order && order.role) || "");
  const label = String((order && order.label) || "");
  return id === 212 || role === "sat" || /^satelit/i.test(label);
}

function dispatchResearchLine(row) {
  const label = String(row.research_label || "").trim();
  if (!label) return "";
  const cost = fmtDispatchMkd(row.research_metal, row.research_crystal, row.research_deuterium);
  const endAt = Number(row.research_end_at) || 0;
  const idle = !!row.lab_idle;
  let when = "";
  if (idle) when = "lab wolny";
  else if (endAt) when = `koniec badania ${formatClockHm(endAt)}`;
  else if (Number(row.research_remain_s) > 0) when = `koniec badania za ${fmtDispatchDur(row.research_remain_s)}`;
  const bits = [`Badania: ${label}`, cost];
  if (when) bits.push(when);
  return `<div class="dispatch-research">${esc(bits.join(" · "))}</div>`;
}

function dispatchBuildLine(row) {
  const orders = Array.isArray(row.orders) ? row.orders : [];
  const builds = [];
  let sats = 0;
  for (const order of orders) {
    if (dispatchIsSat(order)) {
      sats += Math.max(1, Number(order.quantity) || 1);
      continue;
    }
    const name = dispatchShortBuild(order);
    if (name) builds.push(name);
  }
  const n = Number(row.n) || builds.length;
  const work = Number(row.seconds) || 0;
  const list = builds.length ? builds.join(" → ") : dispatchShortBuild({ label: row.next_label });
  const satTxt = sats ? ` <span class="sat">[+${sats} sat.]</span>` : "";
  if (!list && !sats) return "";
  const head = n
    ? `Budowy: Paczka (${n} bud.${work ? ` · ${fmtDispatchDur(work)}` : ""}): `
    : "Budowy: ";
  const cost = fmtDispatchMkd(
    row.build_need_metal || row.cost_metal,
    row.build_need_crystal || row.cost_crystal,
    row.build_need_deuterium || row.cost_deuterium
  );
  return `<div class="dispatch-pack">${esc(head + (list || "—"))}${satTxt} · ${esc(cost)}</div>`;
}

function dispatchLfLine(row) {
  const label = String(row.lf_label || "").trim();
  if (!label && dispatchPackKind(row) !== "lf") return "";
  const cost = fmtDispatchMkd(row.lf_metal, row.lf_crystal, row.lf_deuterium);
  return `<div class="dispatch-lf">${esc(`FŻ: ${label || "kolejka"} · ${cost}`)}</div>`;
}

function dispatchPackLine(row) {
  const kind = dispatchPackKind(row);
  const parts = [];
  if (kind === "research" || kind === "both") {
    const line = dispatchResearchLine(row);
    if (line) parts.push(line);
  }
  if (kind !== "research" && kind !== "lf" && row.build_on !== false) {
    const line = dispatchBuildLine(row);
    if (line) parts.push(line);
  }
  const lf = dispatchLfLine(row);
  if (lf) parts.push(lf);
  return parts.join("");
}

function dispatchFlyingArrive(row) {
  const fleets = (store.api.fleets && (store.api.fleets.fleets || store.api.fleets.trips)) || [];
  const dest = `${row.galaxy}:${row.system}:${row.position}`;
  for (const t of fleets) {
    if (!t || t.return_flight) continue;
    if (Number(t.mission_type) !== 3) continue;
    const coords = String(t.dest_coords || "").replace(/[\[\]\s]/g, "");
    if (coords === dest) return Number(t.arrival_time) || 0;
  }
  return 0;
}

function dispatchMissingHub(row, hub) {
  if (!hub) return "Brak surowca w hubie";
  const miss = [];
  if ((Number(row.metal) || 0) > (Number(hub.pool_metal) || 0)) miss.push("metalu");
  if ((Number(row.crystal) || 0) > (Number(hub.pool_crystal) || 0)) miss.push("kryształu");
  if ((Number(row.deuterium) || 0) > (Number(hub.pool_deuterium) || 0)) miss.push("deuteru");
  if (miss.length === 1) return `Brak ${miss[0]} w hubie`;
  if (miss.length === 2) return `Brak ${miss[0]} i ${miss[1]} w hubie`;
  if (miss.length > 2) return "Brak surowców w hubie";
  return "Brak surowca w hubie";
}

function dispatchIdleWhy(row) {
  const code = String((row && (row.skip_code || row.skip)) || "");
  if (code === "brak_zadan" || code === "brak zadan") return "Brak aktywnych zadań";
  const hint = dispatchSourceHint(row);
  if (hint && (code === "brak_paczki" || code === "brak paczki" || !code)) return hint;
  const next = dispatchShortBuild({
    label: row.next_label,
    item_id: (Array.isArray(row.orders) && row.orders[0] && row.orders[0].item_id) || 0,
  });
  if (row.self_paid) {
    const lab = next || String(row.self_paid_label || "").trim();
    return lab ? `Sama opłaci (${lab})` : "Sama opłaci";
  }
  if (code === "brak_paczki" || code === "brak paczki") {
    return "Zapas i kopalnie pokryją plan (120 min)";
  }
  return "Po locie starczy z kopalń";
}

function dispatchHoldLabel(code, row) {
  const c = String(code || "");
  const sat = Number((row && row.lf_sat_qty) || 0);
  if (c === "pula") return "Brak w hubie";
  if (c === "hub_w_drodze" || c === "po_ladowaniu") {
    const at = Number((row && row.send_at) || 0);
    return at ? `Wysyłka po lądowaniu · ${formatClockHm(at)}` : "Wysyłka po lądowaniu";
  }
  if (c === "malo_statkow") return "Mało DT/MT";
  if (c === "limit_fz" || c === "lf_hold") return "Limit FŻ %";
  if (c === "wylaczona") return "Pauza dosyłu";
  if (c === "needs_sync") return "Czeka na sync";
  if (c === "dolot_hold") return "Czeka na dolot";
  if (c === "no_race") return "Brak rasy FŻ";
  if (c === "energia") return sat > 0 ? `Brak energii (+${sat} sat.)` : "Brak energii";
  if (c === "brak_huba" || c === "brak huba") return "Brak huba";
  return "";
}

function dispatchIncoming(row) {
  const account = store.api.account;
  if (!account || !row) return null;
  const coords = [row.galaxy, row.system, row.position].filter((v) => v != null && v !== "").join(":");
  return pendingHubFlight(account, row.planet_id, coords);
}

function dispatchStatus(row, hub) {
  const code = String(row.skip_code || row.skip || "");
  const sendAt = Number(row.send_at) || 0;
  const eta = Number(row.eta_s) || 0;
  const step = dispatchPackNames(row) || String(row.lf_label || row.next_label || "").trim();
  const incoming = dispatchIncoming(row);
  if (incoming) {
    const left = shortRailEta(incoming.eta || incoming.at);
    return { text: left ? `Dolot w drodze · ${left}` : "Dolot w drodze", kind: "fly" };
  }
  if (code === "tam_w_locie" || code === "TAM w locie") {
    const arr = dispatchFlyingArrive(row);
    const left = arr ? shortRailEta(arr) : "";
    return {
      text: left ? `Dolot w drodze · ${left}` : "Dolot w drodze",
      kind: "fly",
    };
  }
  if (row.can_send) {
    const hint = dispatchSourceHint(row);
    return {
      text: hint ? `${hint} · Wysyłka po lądowaniu` : "Wysyłka po lądowaniu",
      kind: "sched",
    };
  }
  if (code === "za_wczesnie" || code === "za wcześnie") {
    const clk = sendAt ? formatClockHm(sendAt) : "";
    return {
      text: clk ? `Zaplanowane ${clk}${step ? ` → ${step}` : ""}` : "Zaplanowane",
      kind: "sched",
    };
  }
  if (code === "hub_w_drodze" || code === "po_ladowaniu") {
    const clk = sendAt ? formatClockHm(sendAt) : "";
    return {
      text: clk ? `Wysyłka po lądowaniu · ${clk}` : "Wysyłka po lądowaniu",
      kind: "sched",
    };
  }
  const hold = dispatchHoldLabel(code, row);
  if (hold) {
    return { text: hold, kind: "hold" };
  }
  if (String((row && row.lf_hold) || "") === "limit_fz" && (code === "brak_paczki" || !code)) {
    return { text: "Limit FŻ %", kind: "hold" };
  }
  if (code === "brak_zadan" || code === "brak zadan") {
    return { text: "Brak aktywnych zadań", kind: "idle" };
  }
  if (code === "autobudowa" || code === "autobudowa wyłączona") {
    return { text: "Brak aktywnych zadań", kind: "idle" };
  }
  if (code === "brak_paczki" || code === "brak paczki") {
    const hint = dispatchSourceHint(row);
    if (hint) return { text: hint, kind: "idle" };
    return { text: dispatchIdleWhy(row), kind: "idle" };
  }
  if (eta > 0 && sendAt) {
    return { text: `Dosył start ${formatClockHm(sendAt)}`, kind: "sched" };
  }
  return { text: code || "—", kind: "hold" };
}

function dispatchFlightLine(row) {
  const code = String(row.skip_code || row.skip || "");
  const eta = Number(row.eta_s) || 0;
  const sendAt = Number(row.send_at) || 0;
  if (code === "brak_paczki" || row.is_hub) return "";
  if (eta <= 0 && code !== "tam_w_locie") return "";
  const bits = [];
  if (eta > 0) bits.push(`Lot ${fmtDispatchDur(eta)}`);
  if (code === "tam_w_locie") {
    const arr = dispatchFlyingArrive(row);
    if (arr) bits.push(`dolot ${formatClockHm(arr)}`);
  } else if (sendAt && eta) {
    bits.push(`dolot ${formatClockHm(sendAt + eta)}`);
  } else if (row.can_send && eta) {
    bits.push(`dolot ${formatClockHm(Date.now() / 1000 + eta)}`);
  }
  const kind = dispatchPackKind(row);
  if (kind === "research") {
    if (row.lab_idle) bits.push("lab wolny");
    else bits.push("minutę przed końcem obecnego badania");
  } else if (kind === "both") {
    if (row.lab_idle) bits.push("badania: lab wolny");
    else bits.push("badania: minutę przed końcem obecnego badania");
    if (row.queue_running && Number(row.remain_s) > 0) bits.push("budowy w tej samej paczce");
  } else if (row.queue_running && Number(row.remain_s) > 0) {
    bits.push("minutę przed końcem obecnej budowy");
  } else if (row.can_send || code === "za_wczesnie") {
    bits.push("kolejka pusta");
  }
  if (!bits.length) return "";
  return `<div class="dispatch-flight">${esc(bits.join(" · "))}</div>`;
}

function dispatchTickHtml(row) {
  const on = planetDispatchOn(row.planet_id);
  return `<label class="on"><input type="checkbox" data-planet-dispatch="${esc(String(row.planet_id || ""))}"${on ? " checked" : ""} /></label>`;
}

function dispatchCardHtml(row, hub, poolLeft) {
  const on = planetDispatchOn(row.planet_id);
  const coords = `[${row.galaxy}:${row.system}:${row.position}]`;
  const prio = dispatchPrioWord(row);
  const section = dispatchSectionTitle(row);
  const pack = fmtDispatchWords(row.metal, row.crystal, row.deuterium);
  return (
    `<article class="dispatch-card${on ? "" : " is-off"}" title="${esc(dispatchCardTip(row))}">` +
    `<div class="dispatch-card-main">` +
    dispatchTickHtml(row) +
    `<span class="dispatch-name">${esc(row.name || "?")} ${esc(coords)}</span>` +
    `<span class="dispatch-head-sep">·</span>` +
    `<span class="dispatch-pill ${prio === "BADANIA" ? "is-badania" : prio === "GONI" ? "is-goni" : "is-zwykly"}">${esc(prio)}</span>` +
    `<span class="dispatch-head-sep">·</span>` +
    `<span class="dispatch-section">${esc(section)}</span>` +
    `</div>` +
    `<div class="dispatch-pack-sum"><strong>Paczka: ${esc(pack)}</strong></div>` +
    dispatchWaitHtml(row, hub, poolLeft) +
    dispatchFlightHuman(row) +
    dispatchWhyHtml(row) +
    dispatchTakenHtml(row) +
    `</article>`
  );
}

function dispatchIdleHtml(row) {
  const on = planetDispatchOn(row.planet_id);
  const coords = `[${row.galaxy}:${row.system}:${row.position}]`;
  return (
    `<div class="dispatch-idle${on ? "" : " is-off"}">` +
    dispatchTickHtml(row) +
    `<span>${esc(row.name || "?")} <span class="muted">${esc(coords)}</span> · ${esc(dispatchIdleWhy(row))}</span>` +
    `</div>`
  );
}

function dispatchSectionOf(row) {
  if (!row || row.is_hub) return "";
  const code = String(row.skip_code || row.skip || "");
  if (dispatchIncoming(row)) return "now";
  if (code === "tam_w_locie" || code === "TAM w locie") return "fly";
  const group = Number(row.group) || 0;
  if (group === 1 || row.can_send || code === "hub_w_drodze" || code === "po_ladowaniu") return "now";
  if (group === 2 || code === "pula") return "hold";
  if (group === 3 || code === "za_wczesnie" || code === "za wcześnie") return "queue";
  if (String((row && row.lf_hold) || "") === "limit_fz") return "hold";
  if (code === "brak_paczki" || code === "brak paczki" || code === "brak_zadan") return "idle";
  return "hold";
}

function fillDispatchHubStock(_hub) {
  syncContinuousFsHubUi();
}

function dispatchConfigBusy() {
  const pane = document.getElementById("pane-dispatch");
  const el = document.activeElement;
  if (!pane || !el || !pane.contains(el)) return false;
  if (el.closest(".dispatch-toolbar") || el.closest(".dispatch-summary")) return true;
  return el.matches("select, input[data-setting]");
}

function dispatchBoardBusy() {
  const box = document.getElementById("dispatch-board");
  const el = document.activeElement;
  return !!(box && el && box.contains(el));
}

function captureDispatchScroll() {
  const pane = document.getElementById("pane-dispatch");
  return pane ? pane.scrollTop : 0;
}

function restoreDispatchScroll(top) {
  const pane = document.getElementById("pane-dispatch");
  if (pane) pane.scrollTop = top;
}

function fillDispatchFsStart(data) {
  const el = document.getElementById("dispatch-fs-start");
  if (!el) return;
  const msg = String((data && data.fs_start && data.fs_start.message) || "").trim();
  if (!msg) {
    el.hidden = true;
    el.textContent = "";
    return;
  }
  el.hidden = false;
  el.textContent = msg;
}

function renderDispatchBoard(data) {
  const box = document.getElementById("dispatch-board");
  if (!box) return;
  const hub = data && data.hub;
  fillDispatchHubStock(hub);
  fillDispatchFsStart(data);
  renderDispatchTab(data);
}

function formatClockPl(ts) {
  const n = Number(ts);
  if (!n) return "—";
  const d = new Date(n * 1000);
  if (Number.isNaN(d.getTime())) return "—";
  return d.toLocaleString("pl-PL", { hour12: false });
}

function fsShipsText(ships) {
  const raw = ships && typeof ships === "object" ? ships : {};
  const parts = Object.keys(raw)
    .sort((a, b) => Number(a) - Number(b))
    .map((sid) => `${shipLabel(sid)} ${fmtNum(raw[sid])}`);
  return parts.length ? parts.join(" · ") : "—";
}

function renderFsLead(data) {
  const box = document.getElementById("fs-lead-card");
  const pill = document.getElementById("fs-card-status");
  if (!box) return;
  if (!data || data.lead_missing || !data.lead) {
    const search = (data && data.lead_search) || {};
    const miss = String((data && data.lead_missing_text) || "brak wiodącego – szukam");
    const cands = Array.isArray(data && data.lead_candidates) ? data.lead_candidates : (search.candidates || []);
    const candHtml = cands.length
      ? `<ul class="fs-cands">${cands
          .slice(0, 8)
          .map((row) => `<li>${esc(row.name || row.place_id || "—")} · ${esc(row.kind || "")} · ${esc(fmtNum(Math.round(row.value || 0)))}</li>`)
          .join("")}</ul>`
      : "";
    const scan = search.total ? ` · skan ${esc(String(search.done || 0))}/${esc(String(search.total || 0))}` : "";
    box.innerHTML = `<h3>Wiodący FS</h3><p class="fleets-empty">${esc(miss)}${scan}</p>${candHtml}`;
    if (pill) pill.textContent = miss;
    return;
  }
  const lead = data.lead;
  const flying = String(lead.status || "") === "flying";
  const phase = flying ? "w locie" : "stoi";
  if (pill) pill.textContent = flying ? "w locie" : "stoi";
  const eta = Number(lead.eta) || 0;
  const sent = Number(lead.sent_at) || 0;
  const left = flying && eta > 0 ? Math.max(0, eta - Date.now() / 1000) : 0;
  const pct = Number(data.lead_value_pct) || 0;
  box.innerHTML = `
    <h3>Wiodący FS</h3>
    <div class="fs-kv">
      <div><span class="k">Faza</span><span class="v">${esc(phase)}</span></div>
      <div><span class="k">Trasa</span><span class="v">${esc(lead.origin_name || "—")} → ${esc(lead.dest_name || "—")}</span></div>
      <div><span class="k">Wylot</span><span class="v">${esc(formatClockPl(sent))}</span></div>
      <div><span class="k">ETA</span><span class="v" data-fs-eta="${eta}">${
        flying && eta > 0 ? `${esc(formatClockPl(eta))} · ${esc(fmtDuration(left))}` : "—"
      }</span></div>
      <div><span class="k">fleet_id</span><span class="v">${esc(lead.fleet_id || "—")}</span></div>
      <div class="fs-span"><span class="k">Skład</span><span class="v">${esc(fsShipsText(lead.ships))}</span></div>
      <div><span class="k">Ładunek M/K/D</span><span class="v">${esc(fmtMKD(lead.cargo_metal, lead.cargo_crystal, lead.cargo_deuterium))}</span></div>
      <div><span class="k">Wartość statki</span><span class="v">${esc(fmtNum(Math.round(lead.value_ships || 0)))}</span></div>
      <div><span class="k">Wartość towar</span><span class="v">${esc(fmtNum(Math.round(lead.value_cargo || 0)))}</span></div>
      <div><span class="k">Wartość razem</span><span class="v">${esc(fmtNum(Math.round(lead.value_total || 0)))} metal_eq · ${pct.toLocaleString("pl-PL", { maximumFractionDigits: 1 })}% konta</span></div>
      ${
        data.lead_pick_reason
          ? `<div class="fs-span"><span class="k">Wybór</span><span class="v">${esc(data.lead_pick_reason)}</span></div>`
          : ""
      }
    </div>`;
}


function fsScanAgeText(ageS) {
  if (ageS == null || ageS === "") return "nigdy";
  const s = Math.max(0, Math.round(Number(ageS) || 0));
  if (s < 90) return `${s} s temu`;
  if (s < 3600) return `${Math.round(s / 60)} min temu`;
  return `${(s / 3600).toLocaleString("pl-PL", { maximumFractionDigits: 1 })} h temu`;
}

function renderFsScan(data) {
  const box = document.getElementById("fs-scan-card");
  if (!box) return;
  const scan = (data && data.fleet_scan) || {};
  const text = String(scan.text || "brak skanu");
  box.innerHTML = `
    <h3>Skan flot</h3>
    <p class="hint">Żywy odczyt statków i deuteru z zakładki Flota. Bot nic nie wysyła. W ciszy FS albo przy wysyłce wypraw/dosyłu skan czeka.</p>
    <div class="fs-scan-row">
      <button type="button" class="btn" id="fs-scan-btn">Szukaj porzuconych flot</button>
      <span class="pill" id="fs-scan-status">${esc(text)}</span>
    </div>`;
  const btn = document.getElementById("fs-scan-btn");
  if (btn && btn.dataset.bound !== "1") {
    btn.dataset.bound = "1";
    btn.addEventListener("click", async () => {
      btn.disabled = true;
      try {
        await fetch("/api/fs/scan", { method: "POST", cache: "no-store" });
        await refreshFsCard();
      } catch (_) {
        const pill = document.getElementById("fs-scan-status");
        if (pill) pill.textContent = "nie udało się zlecić skanu";
      }
      btn.disabled = false;
    });
  }
}

function renderFsGather(data) {
  const box = document.getElementById("fs-gather-card");
  if (!box) return;
  const plan = (data && data.gather_plan) || {};
  const slots = plan.slots || {};
  const rows = Array.isArray(plan.rows) ? plan.rows : [];
  const autoOn = data && data.fs_gather_auto !== false;
  const waits = Array.isArray(data && data.gather_waits) ? data.gather_waits : (plan.waits || []);
  const waitHtml = waits
    .map((w) => `<div class="fs-warn">${esc(w.text || w)}</div>`)
    .join("");
  const autoHtml = `<label class="dispatch-check" data-tip="Włączone: bot wysyła odcinki zbiórki. Wyłączone: plan się liczy, nic nie leci.">
      <input type="checkbox" ${autoOn ? "checked" : ""} />
      Zbiórka auto
    </label>`;
  const slotLine = `Sloty zbiórki: szczyt ${slots.peak || slots.needed || 0}, teraz ${slots.now || 0}, później ${slots.later || 0}, wolne ${slots.free || 0} (zajęte ${slots.fleet_used || 0}/${slots.fleet_max || 0}, niewysłane ekspo ${slots.unsent_expo || 0}, rezerwa dosyłu ${slots.dispatch_reserve || 0})`;
  const dryHint = autoOn
    ? "Wysyłka: planeta od razu, księżyc o czasie z planu."
    : "Zbiórka auto wyłączona — plan się liczy, nic nie leci.";
  if (!rows.length) {
    box.innerHTML = `<h3>Plan zbiórki</h3>${autoHtml}<p class="hint">${esc(slotLine)}. ${esc(dryHint)}</p>${waitHtml}<p class="fleets-empty">Brak miejsc z flotą ponad rezerwę. Najpierw zrób skan.</p>`;
    bindGatherAuto();
    return;
  }
  const items = rows
    .map((row) => {
      const legs = Array.isArray(row.legs) ? row.legs : [];
      const legHtml = legs
        .map((leg, idx) => {
          const arrive = leg.arrive_at || leg.land_at || 0;
          const before =
            idx === legs.length - 1
              ? ` · ${esc(String(leg.before_lead_min || row.before_lead_min || 0))} min przed wiodącym`
              : "";
          return `<div>Odcinek ${idx + 1}: ${esc(leg.from_name || "—")} → ${esc(leg.to_name || "—")} · ${esc(String(leg.speed || leg.speed_percent || 0))}% · wylot ${esc(formatClockPl(leg.depart_at))} · lądowanie ${esc(formatClockPl(arrive))}${before} · D ${esc(fmtNum(leg.fuel || leg.deuterium || 0))}</div>`;
        })
        .join("");
      const stop =
        Number(row.stop_s || 0) > 0
          ? `<div>Postój na księżycu: ${esc(String(row.stop_min || 0))} min</div>`
          : "";
      const fuel = row.fuel || {};
      const warn = (row.warnings || []).join(", ");
      const wait = row.wait ? `<div class="fs-warn">${esc(row.wait)}</div>` : "";
      const sources = row.sources_text
        ? `<div>skąd statki: ${esc(row.sources_text)}</div>`
        : "";
      return `<div class="fs-gather-row">
        <div><b>${esc(row.place_name || "—")}</b></div>
        ${wait}
        ${legHtml || "<div>—</div>"}
        ${stop}
        ${sources}
        <div>stoi: ${esc(row.ships_standing_text || "—")}</div>
        <div>rezerwa: ${esc(row.ships_reserve_text || "—")}</div>
        <div>leci: ${esc(row.ships_fly_text || "—")}</div>
        <div>paliwo D: trzeba ${esc(fmtNum(fuel.need || 0))} (odc.1 ${esc(fmtNum(fuel.leg1 || 0))} + odc.2 ${esc(fmtNum(fuel.leg2 || 0))} + 5%) · z planety ${esc(fmtNum(fuel.from_planet || 0))} · z księżyca ${esc(fmtNum(fuel.from_moon || 0))}${
          fuel.missing ? ` · brak ${esc(fmtNum(fuel.missing))}` : ""
        }</div>
        ${warn ? `<div class="fs-warn">${esc(warn)}</div>` : ""}
      </div>`;
    })
    .join("");
  box.innerHTML = `<h3>Plan zbiórki</h3>${autoHtml}<p class="hint">${esc(slotLine)}. ${esc(dryHint)}</p>${waitHtml}${items}`;
  bindGatherAuto();
}

function bindGatherAuto() {
  const inp = document.querySelector('#fs-gather-card [data-setting="fs_gather_auto"]');
  if (!inp) return;
  store.bindEl(inp);
  store.writeEl(inp, store.settings.fs_gather_auto !== false);
}

function renderFsPlaces(data) {
  const box = document.getElementById("fs-places-card");
  if (!box) return;
  const plan = (data && data.gather_plan) || {};
  const places = Array.isArray(plan.places) ? plan.places : [];
  const reserves = Array.isArray(data && data.gather_reserves) ? data.gather_reserves : [];
  const shipIds = Array.isArray(data && data.gather_ship_ids) ? data.gather_ship_ids : [];
  const labels = (data && data.gather_ship_labels) || {};
  const placeLines = places
    .map((row) => {
      const age = row.scan_age_s == null ? "nigdy" : fsScanAgeText(row.scan_age_s);
      const note = row.note ? ` · ${row.note}` : "";
      return `<div class="fs-place-row"><b>${esc(row.name || row.id)}</b> · ${esc(row.status || "—")}${esc(note)} · skan ${esc(age)}</div>`;
    })
    .join("");
  const head = shipIds.map((sid) => `<th>${esc(labels[String(sid)] || sid)}</th>`).join("");
  const body = reserves
    .map((row) => {
      const cells = shipIds
        .map((sid) => {
          const val = Number((row.reserve || {})[String(sid)] || 0);
          return `<td><input type="number" min="0" step="1" data-reserve-place="${esc(row.id)}" data-reserve-ship="${esc(String(sid))}" value="${esc(String(val))}" /></td>`;
        })
        .join("");
      return `<tr><th>${esc(row.name || row.id)}</th>${cells}</tr>`;
    })
    .join("");
  box.innerHTML = `
    <h3>Miejsca i rezerwy</h3>
    <p class="hint">Domyślnie 200 sond na każdym miejscu. Satelity, pełzacze i kolonizatory zostają zawsze. Księżyc wypraw nie bierze udziału.</p>
    ${placeLines || `<p class="fleets-empty">Brak miejsc.</p>`}
    <div class="fs-reserve-wrap">
      <table class="fs-reserve-table"><thead><tr><th>Miejsce</th>${head}</tr></thead><tbody>${body}</tbody></table>
    </div>
    <button type="button" class="btn" id="fs-reserve-save">Zapisz rezerwy</button>`;
  const saveBtn = document.getElementById("fs-reserve-save");
  if (saveBtn && saveBtn.dataset.bound !== "1") {
    saveBtn.dataset.bound = "1";
    saveBtn.addEventListener("click", saveFsReserves);
  }
}

async function saveFsReserves() {
  const reserves = {};
  document.querySelectorAll("#fs-gather-card [data-reserve-place], #fs-places-card [data-reserve-place]").forEach((inp) => {
    const pid = String(inp.getAttribute("data-reserve-place") || "");
    const sid = String(inp.getAttribute("data-reserve-ship") || "");
    if (!pid || !sid) return;
    if (!reserves[pid]) reserves[pid] = {};
    reserves[pid][sid] = Math.max(0, parseInt(inp.value, 10) || 0);
  });
  try {
    await fetch("/api/fs/reserves", {
      method: "POST",
      cache: "no-store",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ reserves }),
    });
    await refreshFsCard();
  } catch (_) {}
}

function tickFsCardEtas() {
  if (typeof tickTimebars === "function") tickTimebars();
  if (activeTab !== "fs" || !store.api.fs) return;
  const lead = store.api.fs.lead;
  const etaEl = document.querySelector("#fs-lead-card [data-fs-eta]");
  if (etaEl && lead && String(lead.status || "") === "flying") {
    const eta = Number(lead.eta) || 0;
    if (eta > 0) {
      const left = Math.max(0, eta - Date.now() / 1000);
      etaEl.textContent = `${formatClockPl(eta)} · ${fmtDuration(left)}`;
    }
  }
  const hubEl = document.querySelector("#fs-plan-card [data-fs-hub-eta]");
  const hub = store.api.fs.hub || {};
  if (hubEl && hub.flying) {
    const landAt = Number(hub.land_at) || 0;
    const dest = String(hub.dest_name || "").trim();
    if (landAt > 0) {
      const left = Math.max(0, landAt - Date.now() / 1000);
      hubEl.textContent = `${fmtDuration(left)} (lądowanie ${formatClockHm(landAt)}, ${dest || "—"})`;
    }
  }
}

let fsCardSig = "";

function fsCardSignature(data) {
  try {
    const copy = Object.assign({}, data || {});
    delete copy.at;
    delete copy.now;
    return JSON.stringify(copy);
  } catch (_) {
    return String(Date.now());
  }
}

async function refreshFsCard() {
  const pane = document.getElementById("pane-fs");
  if (!pane) return;
  try {
    const data = await (await fetch("/api/fs", { cache: "no-store" })).json();
    store.api.fs = data || {};
    const sig = fsCardSignature(store.api.fs);
    const placesBox = document.getElementById("fs-places-card");
    const editingReserves =
      placesBox &&
      placesBox.contains(document.activeElement) &&
      document.activeElement &&
      document.activeElement.matches("input");
    const gatherBox = document.getElementById("fs-gather-card");
    const editingGather =
      gatherBox &&
      gatherBox.contains(document.activeElement);
    if (editingGather || editingReserves) {
      tickFsCardEtas();
      return;
    }
    if (sig === fsCardSig && pane.querySelector("#fs-lead-card h3, #fs-lead-card .card-title, #fs-lead-card .fleets-empty")) {
      tickFsCardEtas();
      return;
    }
    fsCardSig = sig;
    renderFsTab(store.api.fs);
    fillContinuousFsMoonSelects();
  } catch (_) {
    const box = document.getElementById("fs-lead-card");
    if (box) box.innerHTML = `<p class="fleets-empty">Nie udało się wczytać karty FS.</p>`;
  }
}

async function refreshDispatch() {
  const scroll = captureDispatchScroll();
  try {
    const data = await (await fetch("/api/account/dispatch")).json();
    store.api.dispatch = data;
    const flying =
      Array.isArray(data && data.rows) &&
      data.rows.some((row) => String((row && row.skip_code) || "") === "tam_w_locie");
    try {
      const extra = await Promise.all([
        flying || !store.api.fleets
          ? fetch("/api/fleets", { cache: "no-store" }).then((r) => r.json())
          : Promise.resolve(store.api.fleets),
        fetch("/api/account", { cache: "no-store" }).then((r) => r.json()),
      ]);
      store.api.fleets = extra[0];
      if (extra[1]) store.api.account = extra[1];
    } catch (_) {
      /* nazwy kolejek weźmiemy z ostatniego konta */
    }
    renderDispatchBoard(data);
    restoreDispatchScroll(scroll);
  } catch (_) {
    /* ignore */
  }
}

function renderPlanets(data) {
  const list = document.getElementById("planets-list");
  const limitEl = document.getElementById("planets-limit");
  const sourceEl = document.getElementById("planets-source");
  if (!limitEl || !sourceEl) return;

  const used = data.used || 0;
  const max = data.max || 0;
  limitEl.textContent = `${used}/${max}`;

  const source = data.source || "empty";
  sourceEl.textContent =
    source === "live" ? "live" : source === "memory" ? "pamięć" : source;
  sourceEl.className =
    "pill" +
    (source === "live" ? " live" : source === "memory" ? " memory" : "");

  const planets = Array.isArray(data.planets) ? data.planets : [];
  fillExpoHomeSelect(planets);
  fillContinuousFsMoonSelects(planets);
  fillDispatchHubSelect(planets);
  fillLfDiscoveryOriginSelect(planets);

  if (!planets.length) {
    if (list) list.innerHTML = '<p class="fleets-empty">Brak planet</p>';
    return;
  }

  const active =
    planets.find((p) => p.active) ||
    planets.find((p) => p.moon && p.moon.active) ||
    planets[0];
  const activeId = String(active.planet_id || active.id || "");
  if (activeId) planetsActiveId = activeId;
  if (!planetsObjectsSelectedId && activeId) {
    planetsObjectsSelectedId = activeId;
  }
  if (planetsFollowActive && planetsActiveId) {
    const prevSel = planetsSelectedId;
    planetsSelectedId = planetsActiveId;
    if (
      store.api.account &&
      isChartsTab() &&
      String(prevSel) !== String(planetsSelectedId)
    ) {
      renderPlanetsMenu(store.api.account);
    }
  }

  if (!list) return;
  list.innerHTML = planets
    .filter((p) => !p.is_moon)
    .map((p) => {
      const pid = String(p.planet_id || p.id || "");
      const moon = p.moon;
      const moonOn = !!(moon && moon.active);
      const selected =
        pid && pid === String(planetsObjectsSelectedId) ? " is-selected" : "";
      const img = p.img
        ? `<img src="${esc(p.img)}" alt="" loading="lazy" referrerpolicy="no-referrer" />`
        : `<div class="ph" aria-hidden="true"></div>`;
      const moonImg =
        moon && moon.img
          ? `<img class="moon-pic${moonOn ? " is-active" : ""}" src="${esc(
              moon.img
            )}" alt="" loading="lazy" referrerpolicy="no-referrer" />`
          : moon
            ? `<span class="moon-pic${moonOn ? " is-active" : ""}" aria-hidden="true"></span>`
            : "";
      const build =
        p.building && p.building !== true
          ? `<span class="build">${esc(p.building)}</span>`
          : p.building
            ? `<span class="build">budowa…</span>`
            : "";
      const incomingHtml = incomingResourcesHtml(p.incoming);
      return `
        <article class="planet-card${p.active || moonOn ? " active" : ""}${
          moonOn ? " moon-active" : ""
        }${selected}${incomingHtml ? " has-incoming" : ""}${
          !planetBuildOn(pid) ? " is-paused" : ""
        }" data-planet-id="${esc(pid)}" role="button" tabindex="0">
          <div class="planet-art">${img}${moonImg}</div>
          <div class="planet-info">
            <span class="name">${esc(p.name || "?")}</span>
            <span class="coords">[${esc(p.coords || "?")}]</span>
            ${build}
            ${incomingHtml}
          </div>
        </article>`;
    })
    .join("");

  if (isPlanetsTab()) renderPlanetObjectDetail(planetsObjectsSelectedId);
  if (isResearchTab()) renderResearchPlanetList();
}

function incomingResourcesHtml(incoming) {
  if (!incoming || typeof incoming !== "object") return "";
  const rows = Object.entries(incoming)
    .filter(([, v]) => Number(v) > 0)
    .map(
      ([k, v]) =>
        `<span class="incoming-row"><span class="k">${esc(k)}</span>` +
        `<span class="v">${esc(Number(v).toLocaleString("pl-PL"))}</span></span>`
    );
  if (!rows.length) return "";
  return `<div class="incoming"><span class="incoming-label">nadchodzące</span>${rows.join(
    ""
  )}</div>`;
}

let expoShipCatalog = [];
let settingsLoaded = false;
const settingsDebounce = new Map();

function settingsHint(text, kind) {
  for (const id of ["settings-save-hint", "quick-save-hint"]) {
    const el = document.getElementById(id);
    if (!el) continue;
    el.textContent = text || "";
    el.classList.toggle("ok", kind === "ok");
    el.classList.toggle("err", kind === "err");
  }
}

function setExpoEnabledUi(on) {
  setSettingUi("expedition_enabled", Boolean(on));
}

function setSettingUi(key, value) {
  if (!key) return;
  for (const el of document.querySelectorAll(`[data-setting="${key}"]`)) {
    if (el === document.activeElement) continue;
    if (el.type === "checkbox") {
      el.checked = Boolean(value);
    } else if (value != null && typeof value !== "object") {
      el.value = String(value);
    }
  }
  if (key === "continuous_fs_enabled") {
    store.settings.continuous_fs_enabled = Boolean(value);
    syncContinuousFsUi();
  }
}

let expoShipModes = {};

function collectExpoShipModes() {
  const box = document.getElementById("expo-ships");
  const out = { ...expoShipModes };
  if (box) {
    for (const sel of box.querySelectorAll("select[data-ship-input]")) {
      const key = sel.getAttribute("data-ship-input");
      if (!key) continue;
      out[key] = String(sel.value || "off");
    }
  }
  for (const s of expoShipCatalog) {
    const key = String(s.input || "");
    if (key && !(key in out)) out[key] = "off";
  }
  expoShipModes = out;
  return out;
}

let expoOffOpen = false;

function expoShipsBusy() {
  const box = document.getElementById("expo-ships");
  const el = document.activeElement;
  return !!(box && el && box.contains(el));
}

function captureExpoScroll() {
  const pane = document.getElementById("pane-expo");
  return pane ? pane.scrollTop : 0;
}

function restoreExpoScroll(top) {
  const pane = document.getElementById("pane-expo");
  if (pane) pane.scrollTop = top;
}

function fmtHour(ts) {
  const n = Number(ts) || 0;
  if (n <= 0) return "—";
  const d = new Date(n * 1000);
  if (Number.isNaN(d.getTime())) return "—";
  return d.toLocaleString("pl-PL", {
    day: "2-digit",
    month: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
  });
}

function fmtMln(n) {
  const v = Number(n) || 0;
  return (v / 1_000_000).toLocaleString("pl-PL", {
    minimumFractionDigits: 1,
    maximumFractionDigits: 1,
  });
}

function shipBits(map) {
  const row = map && typeof map === "object" ? map : {};
  const parts = [];
  for (const [k, v] of Object.entries(row)) {
    const n = Number(v) || 0;
    if (n > 0) parts.push(`${k} ${n}`);
  }
  return parts.length ? parts.join(", ") : "brak";
}

function renderExpoNeed(need) {
  renderExpoTab(need);
  const box = document.getElementById("expo-need-board");
  if (!box) return;
  const data = need && typeof need === "object" ? need : {};
  if (!data.moon_id && !data.cargo_target_wave) {
    box.innerHTML = `<p class="hint">Brak wyliczenia zapotrzebowania ekspo.</p>`;
    return;
  }
  const moon = String(data.moon_name || data.moon_id || "księżyc ekspo");
  const keep = data.fs_keep || {};
  const keepLine = [
    `DT ${Number(keep["203"] || keep[203] || 0)}`,
    `MT ${Number(keep["202"] || keep[202] || 0)}`,
    `Pionier ${Number(keep["219"] || keep[219] || 0)}`,
    `OW ${Number(keep["207"] || keep[207] || 0)}`,
    `Sonda ${Number(keep["210"] || keep[210] || 0)}`,
  ].join(" · ");
  const extra = [];
  for (const [sid, n] of Object.entries(keep)) {
    if (["202", "203", "207", "210", "219"].includes(String(sid))) continue;
    if (Number(n) > 0) extra.push(`${sid} ${n}`);
  }
  const foundNow = shipBits(data.found_labels || data.found_ships);
  const foundPrev = shipBits(data.found_prev_labels || data.found_prev);
  const took = shipBits(data.last_fs_took_labels || data.last_fs_took);
  const fsHere =
    String(data.fs_dest_id || "") === String(data.moon_id || "") ||
    (String(data.fs_phase || "") === "landed" &&
      String(data.fs_standing_id || "") === String(data.moon_id || ""));
  const fsLand = fsHere ? data.fs_landed_at || data.fs_eta : data.fs_eta;
  box.innerHTML = `
    <section class="expo-need-card panel-card">
      <h3>Następny FS ma zostawić na ${esc(moon)}</h3>
      <p>${esc(keepLine)}${extra.length ? " · " + esc(extra.join(", ")) : ""}</p>
      <p>Brakująca ładowność: <b>${esc(fmtMln(data.cargo_missing))} mln</b></p>
      <p class="expo-need-meta">Przeliczono ${esc(fmtHour(data.at))} · lądowanie FS ${esc(
        fmtHour(fsLand)
      )}</p>
    </section>
    <section class="expo-need-card panel-card">
      <h3>Znalezione od ostatniego FS</h3>
      <p>${esc(foundNow)}</p>
      <p class="expo-need-meta">Okres od ${esc(fmtHour(data.found_period_started_at))}</p>
      <p>Poprzedni okres: ${esc(foundPrev)}</p>
      <p class="expo-need-meta">Ostatni odlot FS z ekspo: ${esc(
        fmtHour(data.last_fs_depart_at)
      )} · zabrał ${esc(took)}</p>
    </section>
    <section class="expo-need-card panel-card">
      <h3>Cel ładowni</h3>
      <p>${
        String(data.top1_source || "") === "najwyższy próg (ręcznie)"
          ? "TOP1: najwyższy próg (ręcznie)"
          : `TOP1: <b>${esc(String(data.top1_points || 0))}</b>
        <span class="expo-need-meta">(${esc(data.top1_date || data.top1_source || "zapas")})</span>`
      }</p>
      <p>Z Pionierem: ${esc(fmtMln(data.target_with_pathfinder))} mln ·
         bez Pioniera: ${esc(fmtMln(data.target_without_pathfinder))} mln</p>
      <p>Ostatnia fala: ${esc(fmtMln(data.last_wave_cargo))} mln ·
         bonus FŻ: ${esc(String(data.lf_bonus_pct || 0))}%</p>
    </section>`;
}

function renderExpoShips(catalog, modes, force) {
  const box = document.getElementById("expo-ships");
  if (!box) return;
  if (Array.isArray(catalog) && catalog.length) {
    expoShipCatalog = catalog;
  }
  if (!force && expoShipsBusy()) return;
  const ships = expoShipCatalog;
  if (modes && typeof modes === "object") {
    expoShipModes = { ...expoShipModes, ...modes };
  }
  const modeMap = expoShipModes;
  const opts = [
    ["off", "wyłącz"],
    ["one", "×1"],
    ["split", "równo"],
  ];

  const ranked = ships.map((s, i) => {
    const inp = String(s.input || "");
    return {
      ship: s,
      index: i,
      input: inp,
      mode: String(modeMap[inp] || "off"),
    };
  });
  const on = ranked.filter((r) => r.mode !== "off").sort((a, b) => a.index - b.index);
  const off = ranked.filter((r) => r.mode === "off").sort((a, b) => a.index - b.index);
  const scroll = captureExpoScroll();

  function rowsHtml(list) {
    return list
      .map((r) => {
        const s = r.ship;
        const options = opts
          .map(
            ([v, lab]) =>
              `<option value="${esc(v)}"${v === r.mode ? " selected" : ""}>${esc(
                lab
              )}</option>`
          )
          .join("");
        return `
      <label class="expo-ship-row">
        <span class="label" title="${esc(s.label || r.input)}">${esc(
          s.label || r.input
        )}</span>
        <select data-ship-input="${esc(r.input)}">${options}</select>
      </label>`;
      })
      .join("");
  }

  let html = "";
  html += `<div class="expo-ships-block is-on"><div class="expo-ships-group">Włączone</div>`;
  html += on.length
    ? `<div class="expo-ships-grid">${rowsHtml(on)}</div>`
    : `<p class="hint">Brak włączonych statków</p>`;
  html += `</div>`;
  if (off.length) {
    const arrow = expoOffOpen ? "▴" : "▾";
    html += `<button type="button" class="expo-off-toggle" data-expo-off-toggle aria-expanded="${expoOffOpen ? "true" : "false"}">Wyłączone statki (${off.length}) ${arrow}</button>`;
    if (expoOffOpen) {
      html += `<div class="expo-ships-block"><div class="expo-ships-grid">${rowsHtml(off)}</div></div>`;
    }
  }
  box.innerHTML = html || '<p class="hint">Brak listy statków</p>';
  for (const sel of box.querySelectorAll("select[data-ship-input]")) {
    sel.addEventListener("change", () => {
      const modesNow = collectExpoShipModes();
      renderExpoShips(null, modesNow, true);
      patchSettings({ expedition_ships: modesNow });
    });
  }
  const toggle = box.querySelector("[data-expo-off-toggle]");
  if (toggle) {
    toggle.addEventListener("click", () => {
      expoOffOpen = !expoOffOpen;
      renderExpoShips(null, collectExpoShipModes(), true);
    });
  }
  restoreExpoScroll(scroll);
}

function fillSettingsForm(values) {
  const v = values && typeof values === "object" ? values : {};
  store.applyValues(v);
  const lfSel = document.getElementById("lf-discovery-origin-select");
  const origin = String(store.settings.lf_discovery_origin_id || "auto");
  if (lfSel && origin) lfSel.value = origin;
  if ("research_lab_planet_id" in v && v.research_lab_planet_id) {
    researchPlanetId = String(v.research_lab_planet_id || "");
  }
  setExpoEnabledUi(v.expedition_enabled !== false);
  syncContinuousFsUi();
  syncContinuousFsHubUi();
}

async function patchSettings(patch) {
  const data = await store.setPatch(patch || {});
  if (data && data.ok) {
    if ("research_lab_planet_id" in (patch || {})) {
      researchPlanetId = String(store.settings.research_lab_planet_id || "");
    }
    if (
      "autobuild_paused_planets" in (patch || {}) ||
      "dispatch_paused_planets" in (patch || {})
    ) {
      refreshRightPlanetsRail();
    }
    if (
      isOverviewTab() &&
      ("autobuild_enabled" in (patch || {}) ||
        "dispatch_enabled" in (patch || {}) ||
        "lf_build_enabled" in (patch || {}) ||
        "autobuild_paused_planets" in (patch || {}) ||
        "dispatch_paused_planets" in (patch || {}))
    ) {
      overviewGridSig = "";
      renderOverviewGrid();
    }
  }
  return data;
}

function readSettingValue(el) {
  const key = el.getAttribute("data-setting");
  if (!key) return null;
  if (el.type === "checkbox") {
    return { key, value: Boolean(el.checked) };
  }
  if (el.type === "number") {
    const n = Number(el.value);
    return { key, value: Number.isFinite(n) ? n : 0 };
  }
  return { key, value: String(el.value ?? "") };
}

function scheduleSettingSave(el) {
  const parsed = readSettingValue(el);
  if (!parsed) return;
  const { key, value } = parsed;
  const prev = settingsDebounce.get(key);
  if (prev) clearTimeout(prev);
  setSettingUi(key, value);
  const delay = el.type === "checkbox" || el.tagName === "SELECT" ? 0 : 350;
  const timer = setTimeout(() => {
    settingsDebounce.delete(key);
    const body = { [key]: value };
    if (key === "continuous_fs_enabled") {
      store.settings.continuous_fs_enabled = Boolean(value);
      syncContinuousFsUi();
    }
    if (key === "continuous_fs_expo_moon_id") {
      store.settings.continuous_fs_expo_moon_id = String(value || "");
    }
    const save = patchSettings(body);
  }, delay);
  settingsDebounce.set(key, timer);
}

function bindSettingsAutosave() {
  if (document.body.dataset.settingsBound === "1") return;
  document.body.dataset.settingsBound = "1";
  store.refreshBindings();

  document.addEventListener("change", (ev) => {
    const el = ev.target;
    if (!(el instanceof HTMLInputElement)) return;
    if (!el.hasAttribute("data-auto-level")) return;
    const id = String(el.getAttribute("data-auto-level") || "");
    if (!id || id === "123") return;
    const n = Number(el.value);
    const level = Number.isFinite(n) ? Math.max(0, Math.round(n)) : 0;
    autoResearchLevels[id] = level;
    patchSettings({ auto_research_max_levels: { [id]: level } }).then(() => {
      refreshResearchBoard();
    });
  });
}

async function loadSettings() {
  try {
    const data = await store.load();
    const values = (data && data.values) || store.settings || {};
    fillSettingsForm(values);
    if (values.msbn_cap != null) autoResearchMsbnCap = Number(values.msbn_cap) || 0;
    renderAutoResearchLevels(values.auto_research_max_levels || {});
    if (!expoShipsBusy()) {
      renderExpoShips((data && data.ship_catalog) || store.shipCatalog || [], values.expedition_ships || {});
    }
    settingsLoaded = true;
    fillContinuousFsMoonSelects();
    if (activeTab === "planets" && store.api.account) {
      renderPlanetsMenu(store.api.account, { soft: true });
    }
    if (isOverviewTab()) {
      overviewGridSig = "";
      renderOverviewGrid();
    }
  } catch (_) {
    settingsHint("nie wczytano", "err");
  }
}

function openSettings() {
  settingsHint("", "");
  if (!settingsLoaded) {
    loadSettings();
  } else {
    syncContinuousFsHubUi();
  }
}

function closeSettings() {}

function showTab(id) {
  const raw = String(id || "");
  const mapped = TAB_ALIASES[raw] || raw;
  const next = KNOWN_TABS.includes(mapped) ? mapped : "pulpit";
  const prev = activeTab;
  if (next === prev) {
    if (next === "planets") resizePlanetsCharts();
    saveActiveTab(next);
    highlightRightRail();
    return;
  }
  activeTab = next;
  saveActiveTab(next);

  document.querySelectorAll(".top-bar .chrome-tab").forEach((btn) => {
    const on = btn.getAttribute("data-tab") === next;
    btn.classList.toggle("is-active", on);
    btn.setAttribute("aria-selected", on ? "true" : "false");
  });
  const gear = document.getElementById("btn-settings");
  if (gear) gear.classList.toggle("is-active", next === "settings");
  document.querySelectorAll(".tab-pane").forEach((pane) => {
    const on = pane.getAttribute("data-tab") === next;
    pane.classList.toggle("is-active", on);
    pane.hidden = !on;
  });

  if ((prev === "planets" || prev === "research") && !isPlanetDataTab()) {
    closePlanetsMenu();
  }

  if (next === "stats") openStats();
  if (next === "settings" || next === "expo" || next === "dispatch" || next === "fs" || next === "planets" || next === "research") openSettings();
  if (next === "dispatch") refreshDispatch();
  if (next === "fs") {
    refreshFsCard();
    refreshFleets();
    openCalc();
  }
  if (next === "planets") {
    ensurePlanetsObjectTab();
    openPlanetsMenu();
    requestAnimationFrame(() => {
      resizePlanetsCharts();
      requestAnimationFrame(() => resizePlanetsCharts());
    });
  }
  if (next === "research") {
    openResearchTab();
  } else if (prev === "research") {
    stopResearchTick();
  }
  if (next === "pulpit") {
    openOverviewTab();
  } else if (prev === "pulpit") {
    stopOverviewPulls();
  }
  highlightRightRail();
}

function resizePlanetsCharts() {
  if (planetsChart) planetsChart.resize();
  if (planetsLaneBuildings) planetsLaneBuildings.resize();
  if (planetsLaneShips) planetsLaneShips.resize();
  if (planetsLaneLf) planetsLaneLf.resize();
}

window.addEventListener("resize", () => {
  if (isChartsTab()) resizePlanetsCharts();
  if (isOverviewTab()) applyOverviewGridLayout();
});

if (typeof ResizeObserver !== "undefined") {
  const chartsBody = document.getElementById("planets-body");
  if (chartsBody) {
    const chartsResizeObs = new ResizeObserver(() => {
      if (isChartsTab()) resizePlanetsCharts();
    });
    chartsResizeObs.observe(chartsBody);
  }
}

async function ensurePlanetsObjectTab() {
  if (!store.api.account) {
    try {
      await refreshPlanetsData({ withSchedule: true });
    } catch (_) {}
  }
  if (store.api.account) renderPlanetObjectDetail(planetsObjectsSelectedId);
  syncPlanetSubtabChrome();
  if (!planetsPullSoft) startPlanetsPulls();
}

async function refreshPlanets() {
  try {
    const data = await (await fetch("/api/planets")).json();
    store.api.planets = data;
    renderPlanets(data);
  } catch (err) {
    /* ignore */
  }
}

bindLfDiscoveryResetCursors();

document.getElementById("btn-power").addEventListener("click", async () => {
  const btn = document.getElementById("btn-power");
  if (!btn || btn.disabled || powerClickLock) return;
  const alive = Boolean(store.api.status && store.api.status.alive);
  powerClickLock = true;
  renderPowerButton(store.api.status || { alive, state: alive ? "running" : "idle" });
  try {
    if (alive) {
      await post("/api/control/hard-stop");
    } else {
      ensureNotifyPermission();
      await post("/api/control/start");
    }
  } finally {
    await refreshStatus();
    powerClickLock = false;
    renderPowerButton(store.api.status);
  }
});

function waitPanelBack() {
  setTimeout(() => {
    const tick = setInterval(async () => {
      try {
        await fetch("/api/status");
        clearInterval(tick);
        location.reload();
      } catch (_) {}
    }, 800);
  }, 1500);
}

document.getElementById("btn-reset").addEventListener("click", async () => {
  const btn = document.getElementById("btn-reset");
  btn.disabled = true;
  btn.textContent = "Reset…";
  try {
    const data = await post("/api/control/reset");
    document.getElementById("message").textContent =
      (data && data.message) || "Reset… odśwież F5 za chwilę";
  } catch (err) {
    document.getElementById("message").textContent = "Reset — czekam na restart";
  }
  waitPanelBack();
});

function hideUpdateDialog() {
  const box = document.getElementById("update-dialog");
  if (box) box.hidden = true;
}

function showUpdateDialog(text, canUpdate) {
  const box = document.getElementById("update-dialog");
  const label = document.getElementById("update-dialog-text");
  const okBtn = document.getElementById("update-dialog-ok");
  if (!box || !label || !okBtn) return;
  label.textContent = String(text || "");
  okBtn.hidden = !canUpdate;
  box.hidden = false;
}

async function cancelUpdateDialog() {
  hideUpdateDialog();
  holdUpdateBar("Aktualizacja anulowana", 4000);
  try {
    await post("/api/control/update/cancel");
  } catch (_) {}
}

document.getElementById("btn-update").addEventListener("click", async () => {
  const btn = document.getElementById("btn-update");
  btn.disabled = true;
  holdUpdateBar("sprawdzam…", 8000);
  try {
    const data = await getJson("/api/control/update/check");
    if (!data || data.check_ok === false || data.ok === false) {
      const why = (data && (data.message || data.reason)) || "nie udało się sprawdzić wersji";
      showUpdateDialog(why, false);
      holdUpdateBar(why, 6000);
      return;
    }
    if (data.same) {
      showUpdateDialog("Masz najnowszą wersję", false);
      holdUpdateBar("Masz najnowszą wersję", 5000);
      return;
    }
    if (data.blocked) {
      const why = data.reason || data.message || "aktualizacja zablokowana";
      showUpdateDialog(why, false);
      holdUpdateBar(why, 6000);
      return;
    }
    const localS = data.local_short || "brak";
    const remoteS = data.remote_short || "brak";
    showUpdateDialog(`masz ${localS}, na GitHubie jest ${remoteS}`, true);
  } catch (err) {
    showUpdateDialog("brak połączenia z panelem", false);
    holdUpdateBar("Aktualizacja: błąd połączenia", 5000);
  } finally {
    btn.disabled = false;
  }
});

document.getElementById("update-dialog-cancel").addEventListener("click", () => {
  cancelUpdateDialog();
});

document.getElementById("update-dialog-ok").addEventListener("click", async () => {
  hideUpdateDialog();
  const btn = document.getElementById("btn-update");
  const resetBtn = document.getElementById("btn-reset");
  btn.disabled = true;
  resetBtn.disabled = true;
  btn.textContent = "Pobieram…";
  holdUpdateBar("pobieram…", 120000);
  try {
    const data = await post("/api/control/update");
    if (data && data.ok) {
      const ver = String((data && data.remote) || "").trim();
      try {
        if (ver) sessionStorage.setItem("ogamebot_updated_to", ver);
      } catch (_) {}
      holdUpdateBar("restart…", 120000);
      waitPanelBack();
      return;
    }
    const why = (data && data.message) || "Aktualizacja nieudana";
    holdUpdateBar(why, 6000);
  } catch (err) {
    holdUpdateBar("Aktualizacja — błąd połączenia", 6000);
  }
  btn.disabled = false;
  resetBtn.disabled = false;
  btn.textContent = "Aktualizuj";
});

try {
  const updatedTo = sessionStorage.getItem("ogamebot_updated_to");
  if (updatedTo) {
    sessionStorage.removeItem("ogamebot_updated_to");
    holdUpdateBar(`zaktualizowano do ${updatedTo}`, 8000);
  }
} catch (_) {}

document.querySelectorAll(".chrome-tabs:not(.chrome-subtabs) > .chrome-tab").forEach((btn) => {
  btn.addEventListener("click", () => {
    showTab(btn.getAttribute("data-tab"));
  });
});

document.querySelectorAll("[data-goto-tab]").forEach((btn) => {
  btn.addEventListener("click", () => {
    showTab(btn.getAttribute("data-goto-tab"));
  });
});

document.querySelectorAll("[data-stats-days]").forEach((btn) => {
  btn.addEventListener("click", () => {
    _statsDays = Number(btn.getAttribute("data-stats-days")) === 30 ? 30 : 7;
    document.querySelectorAll("[data-stats-days]").forEach((other) => {
      other.classList.toggle("is-on", other === btn);
    });
    refreshStats();
  });
});

document.querySelectorAll(".calc-tab").forEach((btn) => {
  btn.addEventListener("click", () => {
    setCalcTab(btn.getAttribute("data-calc-tab"));
  });
});

document.getElementById("calc-overlay").addEventListener("input", scheduleCalc);

document.getElementById("calc-from-body").addEventListener("change", () => {
  const body = calcBody("calc-from-body");
  if (body) document.getElementById("calc-from").value = body.coords;
  updateCalcHave();
});
const calcToBody = document.getElementById("calc-to-body");
if (calcToBody) {
  calcToBody.addEventListener("change", () => {
    const body = calcBody("calc-to-body");
    if (body) document.getElementById("calc-to").value = body.coords;
  });
}

document.getElementById("calc-build-body").addEventListener("change", () => {
  syncCalcLevels();
  syncCalcFacilities();
});

document.getElementById("calc-params-reset").addEventListener("click", async () => {
  try {
    calcMeta = await (await fetch("/api/calc/meta")).json();
  } catch (err) {
    return;
  }
  fillCalcParams();
  renderCalcForms();
  if (calcTab === "universe") renderUniversePane();
  else runCalc();
});
document.getElementById("calc-item").addEventListener("change", syncCalcLevels);

document.getElementById("calc-ships").addEventListener("click", (ev) => {
  const have = ev.target.closest(".calc-have");
  if (!have) return;
  ev.preventDefault();
  const body = calcBody("calc-from-body");
  const input = document.querySelector(`#calc-ships input[data-ship="${have.dataset.have}"]`);
  if (body && input) input.value = body.ships[have.dataset.have] || "";
  scheduleCalc();
});

document.getElementById("calc-ships-all").addEventListener("click", () => {
  const body = calcBody("calc-from-body");
  document.querySelectorAll("#calc-ships input[data-ship]").forEach((inp) => {
    inp.value = body && body.ships[inp.dataset.ship] ? body.ships[inp.dataset.ship] : "";
  });
  scheduleCalc();
});

document.getElementById("calc-ships-clear").addEventListener("click", () => {
  document.querySelectorAll("#calc-ships input[data-ship]").forEach((inp) => (inp.value = ""));
  scheduleCalc();
});

document.getElementById("logs-clear-view").addEventListener("click", () => {
  const body = document.getElementById("logs-body");
  if (body) body.innerHTML = "";
});

function syncDiscordLogsTarget() {
  const dm = String(store.settings.discord_logs_target || "channel") === "dm";
  const row = document.getElementById("discord-dm-row");
  const hint = document.getElementById("discord-dm-hint");
  if (row) row.hidden = !dm;
  if (hint) hint.hidden = !dm;
}

const logsSendBtn = document.getElementById("logs-send");
if (logsSendBtn) {
  logsSendBtn.addEventListener("click", async () => {
    const status = document.getElementById("logs-send-status");
    logsSendBtn.disabled = true;
    if (status) status.textContent = "wysyłam…";
    try {
      const data = await (await fetch("/api/logs/send", { method: "POST" })).json();
      if (status) status.textContent = String(data.message || (data.ok ? "wysłano" : "błąd"));
    } catch (_) {
      if (status) status.textContent = "nie udało się wysłać";
    }
    logsSendBtn.disabled = false;
  });
}

document.querySelectorAll(".logs-mode-btn").forEach((btn) => {
  btn.addEventListener("click", () => {
    setLogsMode(btn.getAttribute("data-logs-mode"));
  });
});

document.getElementById("logs-body").addEventListener("scroll", () => {
  const body = document.getElementById("logs-body");
  if (!body) return;
  logsStickBottom =
    body.scrollHeight - body.scrollTop - body.clientHeight < 40;
});

function selectPlanetsObject(planetId) {
  planetsObjectsMoonId = "";
  planetsObjectsSelectedId = String(planetId || "");
  document.querySelectorAll("#planets-list .planet-card").forEach((el) => {
    el.classList.toggle(
      "is-selected",
      String(el.getAttribute("data-planet-id")) === planetsObjectsSelectedId
    );
  });
  if (isPlanetsTab()) renderPlanetObjectDetail(planetsObjectsSelectedId, { force: true });
  if (planetsObjectsSelectedId) {
    planetsFollowActive = false;
    planetsSelectedId = planetsObjectsSelectedId;
    if (isPlanetsTab() && store.api.account) renderPlanetsMenu(store.api.account, { soft: true });
  }
  syncPlanetSubtabChrome();
  highlightRightRail();
}

document.getElementById("planets-list").addEventListener("click", (ev) => {
  const card = ev.target.closest("[data-planet-id]");
  if (!card) return;
  selectPlanetsObject(card.getAttribute("data-planet-id"));
});

function planetBuildOn(id) {
  return !store.pausedIds("autobuild").has(String(id));
}

function planetDispatchOn(id) {
  return !store.pausedIds("dispatch").has(String(id || ""));
}

function planetLfOn(planet) {
  if (!store.flag("lf_build_enabled")) return false;
  return !!(planet && planet.lf_autobuild);
}

function ovToggleState(globalOn, planetOn) {
  if (!globalOn) return " is-muted";
  return planetOn ? " is-on" : " is-off";
}

function ovToggleTip(name, globalOn, planetOn, globalWhy) {
  if (!globalOn) return `${name}: ${globalWhy}`;
  const onWord = name === "Dosył" ? "włączony" : name === "FŻ" ? "włączone" : "włączona";
  const offWord = name === "Dosył" ? "wyłączony" : name === "FŻ" ? "wyłączone" : "wyłączona";
  return planetOn ? `${name} ${onWord} na tej planecie` : `${name} ${offWord} na tej planecie`;
}

let researchScanWaitAt = 0;
let universeScanWaitAt = 0;
let planetsTimeline = null;
/** Pusta = auto (aktywna planeta z gry); „__all__” = Razem. */
let planetsSelectedId = "";
/** planet_id z paska gry (p.active). */
let planetsActiveId = "";
/** true = wykres idzie za aktywną planetą w grze; klik w nav wyłącza. */
let planetsFollowActive = true;
let planetsRenderedFor = "";
let planetsPullSoft = null;
let planetsPullHeavy = null;
/** Ostatni wall-clock (s) do lokalnego dryfu osi bez API. */
let planetsDriftAt = 0;
/** Płynna kupka w WWW (float) + tempo z delty paska. */
let planetsLiveFloat = null;
let planetsBarProbe = null;
let planetsObservedRates = null;
const PLANETS_SOFT_MS = 1000;
const PLANETS_HEAVY_MS = 5000;
/** Trwa ciężkie odświeżenie (account+timeline+schedule) — soft nie maluje w pół drogi. */
let planetsHeavyBusy = false;
/** Rośnie przy przełączeniu FŻ — stary heavy tick nie nadpisuje nowego planu. */
let planetsChartsEpoch = 0;
/** Soft custom bywa ślepy na STOP↔plan — pełny redraw przy zmianie. */
let planetsLastOrderCount = -1;
let planetsLastHadStop = false;
let planetsChart = null;
let planetsLaneBuildings = null;
let planetsLaneShips = null;
let planetsLaneLf = null;
/** Checkbox FŻ na Wykresach: schedule z include_lf. */
let chartsIncludeLf = true;
try {
  chartsIncludeLf = localStorage.getItem("ogameChartsIncludeLf") !== "0";
} catch (_) {}
let planetsChartZoom = null;
let planetsChartZoomFor = "";
let planetsTipLock = null;
let planetsSoftUpdating = false;
let planetsResourcePoints = null;
/** Legenda surowców: co włączone na osi (klik = toggle). */
let planetsLegendSelected = {
  Metal: true,
  Kryształ: true,
  Deuter: true,
};
/** Po ręcznym zoomie trzymamy okno; inaczej zawsze pełny zakres osi. */
let planetsZoomUserSet = false;
/** Zamrożony zakres X przy soft — inaczej co 1 s „teraz” przelicza etykiety i miga. */
let planetsSoftXRange = null;
let planetsSoftYMax = 0;
let planetsPlanSig = "";
let planetsCapSig = "";
let planetsZoomSyncing = false;
/** Suwak / pan — soft 1 s nie może walczyć z myszą. */
let planetsZoomBusy = false;
let planetsZoomBusyTimer = null;
let planetsZoomSyncRaf = null;
const TIMELINE_GROUP = "ogame-planet-timeline";
const TIMELINE_DZ_INSIDE = "og-tl-inside";
const TIMELINE_DZ_SLIDER = "og-tl-slider";
const TIMELINE_DEFAULT_MS = 12 * 3600 * 1000;
const TIMELINE_MAX_MS = 7 * 24 * 3600 * 1000;

/** Max Y tylko z widocznego okna czasu — inaczej przyszłe piki / mag. rozciągają skalę. */
function resourceYMaxForWindow(points, startMs, endMs) {
  let m = 1;
  const a = Number(startMs);
  const b = Number(endMs);
  const useWindow = Number.isFinite(a) && Number.isFinite(b) && b > a;
  for (const p of points || []) {
    const t = Number(p.t) * 1000;
    if (useWindow && (t < a - 2000 || t > b + 2000)) continue;
    m = Math.max(m, Number(p.metal) || 0, Number(p.crystal) || 0, Number(p.deuterium) || 0);
  }
  return Math.max(1, Math.ceil(m * 1.1));
}

function applyResourceYAxisMax(yMax) {
  if (!planetsChart || !(yMax > 0)) return;
  planetsChart.setOption(
    { yAxis: { min: 0, max: yMax, scale: false } },
    { lazyUpdate: true }
  );
}

function refreshResourceYScaleFromZoom() {
  if (!planetsChart || !planetsResourcePoints || !planetsResourcePoints.length) return;
  rememberPlanetsChartZoom();
  const keep = planetsChartZoom;
  let startMs;
  let endMs;
  if (keep && keep.startValue != null && keep.endValue != null) {
    startMs = Number(keep.startValue);
    endMs = Number(keep.endValue);
  } else {
    const ext = chartTimeExtentMs(planetsChart);
    if (!ext) return;
    startMs = ext[0];
    endMs = ext[1];
  }
  applyResourceYAxisMax(resourceYMaxForWindow(planetsResourcePoints, startMs, endMs));
}

function escText(value) {
  return String(value ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

function formatImportDate(raw) {
  const s = String(raw || "").trim();
  if (!s) return "brak importu";
  return s.replace("T", " ").replace("Z", "").slice(0, 16);
}

function frozenQueueHint(planet) {
  const f = planet.frozen_queue || {};
  const m = Number(f.metal) || 0;
  const c = Number(f.crystal) || 0;
  const d = Number(f.deuterium) || 0;
  if (m + c + d <= 0) return "";
  return (
    `<p class="hint object-section-hint">Zamrożone na 2–5: ` +
    `${fmtNum(m)} M / ${fmtNum(c)} K / ${fmtNum(d)} D — ROI i nowy klik tego nie ruszają.</p>`
  );
}

function queueOrderForSlot(planet, row) {
  const series =
    planetsTimeline && planetsTimeline.planets && planetsTimeline.planets[String(planet.id)];
  const orders = (series && series.orders) || [];
  const id = Number(row.id);
  const to = Number(row.to);
  return orders.find(
    (o) =>
      Number(o.item_id) === id &&
      Number(o.to_level) === to &&
      String(o.kind || "building") !== "ship" &&
      Number(o.item_id) !== 212
  );
}

function stockAfterQueueStart(planet, order, startAt) {
  const series =
    planetsTimeline && planetsTimeline.planets && planetsTimeline.planets[String(planet.id)];
  const pts = (series && series.points) || [];
  const t = Number(startAt) || 0;
  let last = null;
  for (const p of pts) {
    if (Number(p.t) <= t + 1) last = p;
    else break;
  }
  if (!last) return null;
  return {
    metal: Number(last.metal) || 0,
    crystal: Number(last.crystal) || 0,
    deuterium: Number(last.deuterium) || 0,
  };
}

function resTriple(m, c, d) {
  return `${fmtNum(m)} M / ${fmtNum(c)} K / ${fmtNum(d)} D`;
}

function queueSlotsHtml(planet) {
  const rows = Array.isArray(planet.build_queue) ? planet.build_queue.slice(0, 5) : [];
  const slots = [];
  let walk = {
    metal: Number((planet.resources || {}).metal) || 0,
    crystal: Number((planet.resources || {}).crystal) || 0,
    deuterium: Number((planet.resources || {}).deuterium) || 0,
  };
  for (let i = 0; i < 5; i++) {
    const row = rows[i];
    if (!row) {
      slots.push(
        `<li class="planet-queue-slot is-empty"><span class="slot-n">${i + 1}</span>` +
          `<span class="slot-body">wolny</span></li>`
      );
      continue;
    }
    const name = row.name || ("#" + (row.id || "?"));
    const to = row.to != null ? " → " + row.to : "";
    const tag = row.paid ? "gra" : "plan";
    const order = queueOrderForSlot(planet, row);
    const startAt = Number(row.start) || Number(order && order.start_at) || 0;
    const endAt = Number(row.end) || Number(order && order.complete_at) || 0;
    const cost = {
      metal: Number(row.metal != null ? row.metal : order && order.metal) || 0,
      crystal: Number(row.crystal != null ? row.crystal : order && order.crystal) || 0,
      deuterium: Number(row.deuterium != null ? row.deuterium : order && order.deuterium) || 0,
    };
    const meta = [];
    if (endAt > 0) {
      meta.push(`<span class="slot-end">koniec ${escText(planClock(endAt))}</span>`);
    }
    if (!row.paid && cost.metal + cost.crystal + cost.deuterium > 0) {
      meta.push(`<span class="slot-cost">koszt ${escText(resTriple(cost.metal, cost.crystal, cost.deuterium))}</span>`);
      const fromAxis = startAt > 0 ? stockAfterQueueStart(planet, order, startAt) : null;
      const left = fromAxis || {
        metal: Math.max(0, walk.metal - cost.metal),
        crystal: Math.max(0, walk.crystal - cost.crystal),
        deuterium: Math.max(0, walk.deuterium - cost.deuterium),
      };
      meta.push(
        `<span class="slot-left">zostanie ${escText(resTriple(left.metal, left.crystal, left.deuterium))}</span>`
      );
      walk = {
        metal: left.metal,
        crystal: left.crystal,
        deuterium: left.deuterium,
      };
    }
    slots.push(
      `<li class="planet-queue-slot${row.paid ? " is-paid" : " is-plan"}"><span class="slot-n">${i + 1}</span>` +
        `<span class="slot-body"><b>${escText(name)}</b>${escText(to)}` +
        ` <span class="muted">(${tag})</span>` +
        (meta.length ? `<span class="slot-meta">${meta.join("")}</span>` : "") +
        `</span></li>`
    );
  }
  return `<ol class="planet-queue">${slots.join("")}</ol>`;
}

function prodLine(effective, hourly) {
  const eff = effective || {};
  const pot = hourly || {};
  const parts = ["metal", "crystal", "deuterium"].map((key) => {
    const a = Number(eff[key] || 0);
    const p = Number(pot[key] || 0);
    if (a === 0 && p > 0) return `0 (${fmtNum(p)})`;
    return fmtNum(a);
  });
  return parts.join(" / ");
}

const BUILD_COST_WINDOW_S = 6 * 3600;

function isPlanBuildingOrder(order) {
  if (!order || order.paid) return false;
  if (String(order.kind || "building") === "ship") return false;
  return Number(order.item_id) !== 212;
}

function listPlanBuildCost6h(orders, planetName) {
  const rows = [];
  const tot = { metal: 0, crystal: 0, deuterium: 0, seconds: 0, n: 0 };
  let seconds = 0;
  const prefix = planetName ? String(planetName) + " · " : "";
  for (const order of orders || []) {
    if (!isPlanBuildingOrder(order)) continue;
    const dur = Number(order.seconds) || 0;
    const row = {
      label: prefix + (order.label || order.name || shortBuildTag(order)),
      metal: Number(order.metal) || 0,
      crystal: Number(order.crystal) || 0,
      deuterium: Number(order.deuterium) || 0,
      seconds: dur,
    };
    rows.push(row);
    tot.metal += row.metal;
    tot.crystal += row.crystal;
    tot.deuterium += row.deuterium;
    seconds += dur;
    tot.seconds = seconds;
    tot.n += 1;
    if (seconds >= BUILD_COST_WINDOW_S) break;
  }
  return { rows, tot };
}

function fmtCostTriple(row) {
  return `${fmtNum(row.metal)} / ${fmtNum(row.crystal)} / ${fmtNum(row.deuterium)}`;
}

function cost6hTipHtml(pack) {
  if (!pack || pack.is_hub) {
    return `<div class="fact-tip-empty">hub — nie bierze dosyłu</div>`;
  }
  if (!pack.tot.n && !(pack.rows && pack.rows.length)) {
    return `<div class="fact-tip-empty">brak paczki</div>`;
  }
  const meta = [];
  if (pack.rank > 0) {
    meta.push(`ROI #${pack.rank}${pack.rank_total ? "/" + pack.rank_total : ""}`);
  }
  const when = fmtSendWhen(pack);
  if (when && when !== "—") meta.push("wysyłka " + when);
  if (pack.eta_s > 0) meta.push("lot " + fmtDuration(pack.eta_s));
  if (pack.gap_s > 0) meta.push("okno " + fmtDuration(pack.gap_s));
  if (pack.hub_name) meta.push("z " + pack.hub_name);
  const lines = [];
  if (meta.length) {
    lines.push(`<div class="fact-tip-empty">${escText(meta.join(" · "))}</div>`);
  }
  lines.push(
    ...pack.rows.map(
      (row) =>
        `<div class="fact-tip-row">` +
        `<span class="fact-tip-name">${escText(row.label)}</span>` +
        `<span class="fact-tip-dur">${escText(
          row.role === "sat" ? "||" : row.role === "solar" ? "—" : fmtDuration(row.seconds)
        )}</span>` +
        `<span class="fact-tip-cost">${escText(fmtCostTriple(row))}</span>` +
        `</div>`
    )
  );
  lines.push(
    `<div class="fact-tip-row is-sum">` +
      `<span class="fact-tip-name">wysłać</span>` +
      `<span class="fact-tip-dur">${escText(fmtDuration(pack.tot.seconds))}</span>` +
      `<span class="fact-tip-cost">${escText(fmtCostTriple(pack.tot))}</span>` +
      `</div>`
  );
  return lines.join("");
}

function packFromDispatch(payload, planetName) {
  if (!payload) return null;
  const prefix = planetName ? String(planetName) + " · " : "";
  const rows = (payload.orders || []).map((row) => ({
    label: prefix + (row.label || row.name || ""),
    metal: Number(row.metal) || 0,
    crystal: Number(row.crystal) || 0,
    deuterium: Number(row.deuterium) || 0,
    seconds: Number(row.seconds) || 0,
    role: String(row.role || "eco"),
  }));
  return {
    rows,
    tot: {
      metal: Number(payload.metal) || 0,
      crystal: Number(payload.crystal) || 0,
      deuterium: Number(payload.deuterium) || 0,
      seconds: Number(payload.seconds) || 0,
      n: Number(payload.n) || rows.length,
    },
    rank: Number(payload.rank) || 0,
    rank_total: Number(payload.rank_total) || 0,
    is_hub: !!payload.is_hub,
    eta_s: Number(payload.eta_s) || 0,
    gap_s: Number(payload.gap_s) || 0,
    send_at: Number(payload.send_at) || 0,
    skip_code: String(payload.skip_code || payload.skip || ""),
    priority: String(payload.priority || ""),
    can_send: !!payload.can_send,
    hub_name: String(payload.hub_name || ""),
  };
}

function planetCost6hPack() {
  const series = timelineSeriesPayload(planetsSelectedId);
  return (
    packFromDispatch(series && series.dispatch) ||
    listPlanBuildCost6h((series && series.orders) || [])
  );
}

function allPlanetsCost6hPack() {
  const map = (planetsTimeline && planetsTimeline.planets) || {};
  const rows = [];
  const tot = { metal: 0, crystal: 0, deuterium: 0, seconds: 0, n: 0 };
  for (const row of Object.values(map)) {
    if (row && row.dispatch && row.dispatch.is_hub) continue;
    const pack =
      packFromDispatch(row && row.dispatch, row && row.name) ||
      listPlanBuildCost6h(row && row.orders, row && row.name);
    for (const item of pack.rows) rows.push(item);
    tot.metal += pack.tot.metal;
    tot.crystal += pack.tot.crystal;
    tot.deuterium += pack.tot.deuterium;
    tot.seconds += pack.tot.seconds;
    tot.n += pack.tot.n;
  }
  return { rows, tot, rank: 0, is_hub: false, eta_s: 0, hub_name: "" };
}

function fmtDispatchLine(pack) {
  if (!pack) return "—";
  if (pack.is_hub) return "hub · nie bierze";
  if (String(pack.skip_code || "") === "wylaczona") return "wyłączony";
  const prio = String(pack.priority || "");
  const roi = prio ? prio : pack.rank > 0 ? `#${pack.rank}` : "dosył";
  const when = fmtSendWhen(pack);
  const time = when && when !== "—" ? ` · ${when}` : "";
  return `${roi}${time} · ${fmtCostTriple(pack.tot)}`;
}

function cost6hFactHtml(pack) {
  return (
    `<div data-fact="cost-6h" class="has-tip">` +
    `<dt>Dosył</dt>` +
    `<dd>${escText(fmtDispatchLine(pack))}</dd>` +
    `</div>`
  );
}

function setCost6hFact(root, pack) {
  if (!root) return;
  const box = root.querySelector('[data-fact="cost-6h"]');
  if (!box) return;
  const dd = box.querySelector("dd");
  const text = fmtDispatchLine(pack);
  if (dd && dd.textContent !== text) dd.textContent = text;
}

function cost6hFloatEl() {
  let tip = document.getElementById("planet-cost6h-tip");
  if (tip) return tip;
  tip = document.createElement("div");
  tip.id = "planet-cost6h-tip";
  tip.className = "cost6h-float-tip";
  tip.hidden = true;
  document.body.appendChild(tip);
  return tip;
}

function hideCost6hTip() {
  const tip = document.getElementById("planet-cost6h-tip");
  if (!tip) return;
  tip.hidden = true;
  tip.innerHTML = "";
}

function showCost6hTip(anchor) {
  if (!anchor) return;
  const isGlobal = String(planetsSelectedId) === "__all__";
  const pack = isGlobal ? allPlanetsCost6hPack() : planetCost6hPack();
  const tip = cost6hFloatEl();
  tip.innerHTML = cost6hTipHtml(pack);
  tip.hidden = false;
  const r = anchor.getBoundingClientRect();
  const tw = Math.min(Math.max(tip.offsetWidth || 320, 280), window.innerWidth - 16);
  const th = tip.offsetHeight || 120;
  let left = r.left;
  let top = r.bottom + 6;
  if (left + tw > window.innerWidth - 8) left = window.innerWidth - tw - 8;
  if (top + th > window.innerHeight - 8) top = r.top - th - 6;
  left = Math.max(8, left);
  top = Math.max(8, top);
  tip.style.left = `${Math.round(left)}px`;
  tip.style.top = `${Math.round(top)}px`;
}

function planetCapMap(planet, series) {
  const p0 = series && Array.isArray(series.points) && series.points[0] ? series.points[0] : null;
  const storage = (planet && planet.storage) || {};
  return {
    metal: Number(p0 && p0.cap_metal != null ? p0.cap_metal : storage.metal) || 0,
    crystal: Number(p0 && p0.cap_crystal != null ? p0.cap_crystal : storage.crystal) || 0,
    deuterium: Number(p0 && p0.cap_deuterium != null ? p0.cap_deuterium : storage.deuterium) || 0,
  };
}

function planetModelRates(planet, series) {
  const p0 = series && Array.isArray(series.points) && series.points[0] ? series.points[0] : null;
  const hourly = (planet && (planet.hourly || planet.production)) || {};
  const eff = (planet && planet.effective) || (series && series.effective) || {};
  return {
    metal: Number(p0 && p0.rate_metal != null ? p0.rate_metal : eff.metal != null ? eff.metal : hourly.metal) || 0,
    crystal:
      Number(p0 && p0.rate_crystal != null ? p0.rate_crystal : eff.crystal != null ? eff.crystal : hourly.crystal) || 0,
    deuterium:
      Number(
        p0 && p0.rate_deuterium != null ? p0.rate_deuterium : eff.deuterium != null ? eff.deuterium : hourly.deuterium
      ) || 0,
  };
}

/** Tempo z przyrostu między odczytami paska — bliżej gry niż sam model eko. */
function notePlanetBarSample(planet) {
  if (!planet) return;
  const res = planet.resources || {};
  const at =
    Number((store.api.account && store.api.account.bar_synced_at) || 0) ||
    Number(planet.resources_at) ||
    0;
  const sample = {
    id: String(planet.id),
    metal: Number(res.metal) || 0,
    crystal: Number(res.crystal) || 0,
    deuterium: Number(res.deuterium) || 0,
    at,
  };
  if (
    planetsBarProbe &&
    planetsBarProbe.id === sample.id &&
    sample.at > planetsBarProbe.at + 2
  ) {
    const dt = sample.at - planetsBarProbe.at;
    const obs = { id: sample.id, at: sample.at };
    for (const key of ["metal", "crystal", "deuterium"]) {
      const delta = sample[key] - planetsBarProbe[key];
      // Spadek = budowa / wywóz — nie psuj tempa.
      obs[key] = delta >= 0 ? (delta / dt) * 3600 : null;
    }
    planetsObservedRates = obs;
  }
  planetsBarProbe = sample;
}

function planetLiveRates(planet, series, stock) {
  const caps = planetCapMap(planet, series);
  const model = planetModelRates(planet, series);
  const obs =
    planetsObservedRates && String(planetsObservedRates.id) === String(planet.id)
      ? planetsObservedRates
      : null;
  const rates = {};
  for (const key of ["metal", "crystal", "deuterium"]) {
    const cap = caps[key];
    const have = Number(stock[key]) || 0;
    if (cap > 0 && have >= cap) {
      rates[key] = 0;
      continue;
    }
    const seen = obs && obs[key] != null ? Number(obs[key]) : null;
    rates[key] = seen != null && seen > 0 ? seen : model[key];
  }
  return { rates, caps };
}

function ensurePlanetsLiveFloat(planet, series) {
  const res = (planet && planet.resources) || {};
  const barAt = Number((store.api.account && store.api.account.bar_synced_at) || 0);
  const seedKey = [
    planet.id,
    barAt,
    Number(res.metal) || 0,
    Number(res.crystal) || 0,
    Number(res.deuterium) || 0,
  ].join("|");
  if (planetsLiveFloat && planetsLiveFloat.seedKey === seedKey) {
    return planetsLiveFloat;
  }
  notePlanetBarSample(planet);
  const stock = {
    metal: Number(res.metal) || 0,
    crystal: Number(res.crystal) || 0,
    deuterium: Number(res.deuterium) || 0,
  };
  const { rates, caps } = planetLiveRates(planet, series, stock);
  planetsLiveFloat = {
    seedKey,
    planetId: String(planet.id),
    metal: stock.metal,
    crystal: stock.crystal,
    deuterium: stock.deuterium,
    rates,
    caps,
  };
  return planetsLiveFloat;
}

function advancePlanetsLiveFloat(dt) {
  if (!planetsLiveFloat || !(dt > 0)) return planetsLiveFloat;
  const f = planetsLiveFloat;
  for (const key of ["metal", "crystal", "deuterium"]) {
    const rate = Number(f.rates[key]) || 0;
    if (rate <= 0) continue;
    const cap = Number(f.caps[key]) || 0;
    let next = f[key] + (rate * dt) / 3600;
    if (cap > 0) next = Math.min(next, Math.max(cap, f[key]));
    f[key] = next;
  }
  return f;
}

function livePlanetStocks(planet, series) {
  const f = ensurePlanetsLiveFloat(planet, series);
  return {
    metal: Math.max(0, Math.floor(f.metal)),
    crystal: Math.max(0, Math.floor(f.crystal)),
    deuterium: Math.max(0, Math.floor(f.deuterium)),
  };
}

function setFactText(root, key, text) {
  if (!root) return;
  const dd = root.querySelector(`[data-fact="${key}"] dd`);
  if (dd && dd.textContent !== text) dd.textContent = text;
}

function objectRateRaw(metal, crystal, deut) {
  return `${Number(metal) || 0}|${Number(crystal) || 0}|${Number(deut) || 0}`;
}

function objectRateBitsHtml(metal, crystal, deut) {
  return (
    `<span class="rate-bit" title="Metal ${escText(fmtNum(metal))}"><span class="rk">M</span>${escText(
      fmtShortRes(metal)
    )}</span>` +
    `<span class="rate-bit" title="Kryształ ${escText(fmtNum(crystal))}"><span class="rk">K</span>${escText(
      fmtShortRes(crystal)
    )}</span>` +
    `<span class="rate-bit" title="Deuter ${escText(fmtNum(deut))}"><span class="rk">D</span>${escText(
      fmtShortRes(deut)
    )}</span>`
  );
}

function setKpiText(root, key, text) {
  if (!root) return;
  const el = root.querySelector(`[data-kpi="${key}"] .v, [data-kpi="${key}"] .object-rate`);
  if (!el) return;
  if (el.classList.contains("object-rate")) {
    const parts = String(text).split(" / ");
    setKpiRate(root, key, parts[0], parts[1], parts[2]);
    return;
  }
  if (el.textContent !== text) el.textContent = text;
}

function setKpiRate(root, key, metal, crystal, deut) {
  if (!root) return;
  const el = root.querySelector(`[data-kpi="${key}"] .object-rate`);
  if (!el) return;
  const raw = objectRateRaw(metal, crystal, deut);
  if (el.dataset.raw === raw) return;
  el.dataset.raw = raw;
  el.innerHTML = objectRateBitsHtml(metal, crystal, deut);
}

function patchLivePlanetFacts() {
  const article = document.querySelector("#planets-body .planet-detail");
  if (!article) return;
  const isGlobal = String(planetsSelectedId) === "__all__";
  if (isGlobal) {
    const series = timelineSeriesPayload("__all__");
    const hourly = (series && series.hourly) || {};
    const effective = (series && series.effective) || {};
    setFactText(article, "rate-actual", prodLine(effective, hourly));
    setFactText(
      article,
      "rate-potential",
      `${fmtNum(hourly.metal)} / ${fmtNum(hourly.crystal)} / ${fmtNum(hourly.deuterium)}`
    );
    setCost6hFact(article, allPlanetsCost6hPack());
    return;
  }
  const planets = Object.values((store.api.account && store.api.account.planets) || {});
  const planet = planets.find((p) => String(p.id) === String(planetsSelectedId));
  if (!planet) return;
  const series = timelineSeriesPayload(planetsSelectedId);
  const live = livePlanetStocks(planet, series);
  for (const key of ["metal", "crystal", "deuterium"]) {
    setFactText(article, key, fmtNum(live[key]));
  }
  const hourly = planet.hourly || planet.production || {};
  const effective = planet.effective || {};
  const temp =
    planet.temperature_max == null ? "brak (skan w grze)" : String(planet.temperature_max) + "°";
  setFactText(article, "temp", temp);
  setFactText(article, "rate-actual", prodLine(effective, hourly));
  setFactText(
    article,
    "rate-potential",
    `${fmtNum(hourly.metal)} / ${fmtNum(hourly.crystal)} / ${fmtNum(hourly.deuterium)}`
  );
  setCost6hFact(article, planetCost6hPack());
}

function patchPlanetObjectFacts() {
  const article = document.querySelector("#planet-object-detail .object-detail");
  if (!article || !store.api.account) return;
  const id = String(planetsObjectsSelectedId || "");
  const planet = Object.values(store.api.account.planets || {}).find((p) => String(p.id) === id);
  if (!planet) return;
  const res = planet.resources || {};
  const storage = planet.storage || {};
  const hourly = planet.hourly || planet.production || {};
  const effective = planet.effective || {};
  const rate = {
    metal: effective.metal != null ? effective.metal : hourly.metal,
    crystal: effective.crystal != null ? effective.crystal : hourly.crystal,
    deuterium: effective.deuterium != null ? effective.deuterium : hourly.deuterium,
  };
  const temp =
    planet.temperature_max == null ? "brak skanu" : String(planet.temperature_max) + "°C";
  setKpiText(article, "temp", temp);
  setKpiText(article, "metal", fmtNum(res.metal));
  setKpiText(article, "crystal", fmtNum(res.crystal));
  setKpiText(article, "deuterium", fmtNum(res.deuterium));
  const magM = article.querySelector('[data-kpi="metal"] .s');
  if (magM) {
    magM.textContent = storage.metal ? `na kupce · mag. ${fmtNum(storage.metal)}` : "na kupce";
  }
  const magC = article.querySelector('[data-kpi="crystal"] .s');
  if (magC) {
    magC.textContent = storage.crystal ? `na kupce · mag. ${fmtNum(storage.crystal)}` : "na kupce";
  }
  const magD = article.querySelector('[data-kpi="deuterium"] .s');
  if (magD) {
    magD.textContent = storage.deuterium
      ? `na kupce · mag. ${fmtNum(storage.deuterium)}`
      : "na kupce";
  }
  setKpiRate(article, "rate-actual", rate.metal, rate.crystal, rate.deuterium);
  setKpiRate(article, "rate-potential", hourly.metal, hourly.crystal, hourly.deuterium);
}

function timelineSeriesPayload(id) {
  if (!planetsTimeline) return null;
  if (String(id) === "__all__") return planetsTimeline.global || null;
  const map = planetsTimeline.planets || {};
  return map[String(id)] || null;
}

function chartTimeExtentMs(chart) {
  if (!chart) return null;
  try {
    const xa = ((chart.getOption().xAxis || [])[0]) || {};
    if (xa.min != null && xa.max != null) {
      return [Number(xa.min), Number(xa.max)];
    }
  } catch (_) {}
  return null;
}

function rememberPlanetsChartZoom() {
  const z = readTimelineZoomFrom(planetsChart);
  if (!z) return;
  planetsChartZoom = z;
  planetsChartZoomFor = String(planetsSelectedId);
}

function disposePlanetsChart() {
  hideCost6hTip();
  rememberPlanetsChartZoom();
  try {
    if (typeof echarts !== "undefined") echarts.disconnect(TIMELINE_GROUP);
  } catch (_) {}
  for (const chart of [planetsChart, planetsLaneBuildings, planetsLaneShips, planetsLaneLf]) {
    if (chart) {
      try {
        chart.dispose();
      } catch (_) {}
    }
  }
  planetsChart = null;
  planetsLaneBuildings = null;
  planetsLaneShips = null;
  planetsLaneLf = null;
  planetsResourcePoints = null;
  planetsSoftXRange = null;
  planetsZoomUserSet = false;
  planetsSoftYMax = 0;
  planetsPlanSig = "";
  planetsCapSig = "";
}

function orderWaitsDispatch(order) {
  return (
    !!order &&
    (order.start_at == null ||
      order.complete_at == null ||
      order.wait_for === "czeka na dosył")
  );
}

function orderFitsChart(order, xMin) {
  if (orderWaitsDispatch(order)) return false;
  const start = Number(order && order.start_at) * 1000;
  const end = Number(order && order.complete_at) * 1000;
  if (!Number.isFinite(start) || !Number.isFinite(end) || end < start) return false;
  const cap = (Number(xMin) || Date.now()) + TIMELINE_MAX_MS + 24 * 3600 * 1000;
  return start < cap && end < cap;
}

function orderOutsideChart(order, xMin) {
  if (!order) return false;
  const cap = (Number(xMin) || Date.now()) + TIMELINE_MAX_MS + 24 * 3600 * 1000;
  if (order.start_at == null || order.wait_for === "czeka na dosył") return true;
  const start = Number(order.start_at) * 1000;
  if (!Number.isFinite(start)) return true;
  return start >= cap;
}

function planLackText(order) {
  if (!orderWaitsDispatch(order)) return "";
  const m = Number(order.lack_metal);
  const k = Number(order.lack_crystal);
  const d = Number(order.lack_deuterium);
  if (![m, k, d].some((n) => Number.isFinite(n))) return "";
  return `brakuje ${fmtNum(Number.isFinite(m) ? m : 0)} / ${fmtNum(Number.isFinite(k) ? k : 0)} / ${fmtNum(Number.isFinite(d) ? d : 0)}`;
}

function chartEdgeLabel(order) {
  const name = String((order && (order.label || order.name)) || "krok");
  if (!order || orderWaitsDispatch(order)) {
    const lack = planLackText(order);
    return lack ? `${name} · czeka na dosył · ${lack}` : `${name} · czeka na dosył`;
  }
  const start = Number(order.start_at) * 1000;
  const when = Number.isFinite(start) && start > 0 ? new Date(start).toLocaleString("pl-PL") : "";
  return when ? `${name} · ${when}` : name;
}

function edgeMarkerData(orders, xMin, xMax, yVal) {
  const edge = edgeOrdersForChart(orders, xMin);
  const n = edge.length;
  return edge.map((order, i) => ({
    value: [xMax, yVal, i],
    order,
    label: chartEdgeLabel(order),
    labelOffset: [0, (i - (n - 1) / 2) * 14],
  }));
}

function edgeOrdersForChart(orders, xMin) {
  return (orders || []).filter((order) => orderOutsideChart(order, xMin));
}

function timelineAxisRange(series, points) {
  const fromSec =
    Number(series && series.from) || Number(points[0] && points[0].t) || Date.now() / 1000;
  const xMin = fromSec * 1000;
  const orders = mergedPlanOrders(series).filter((order) => orderFitsChart(order, xMin));
  const orderEnds = orders
    .map((o) => Number(o.complete_at) * 1000)
    .filter((t) => Number.isFinite(t) && t > 0);
  const orderStarts = orders
    .map((o) => Number(o.start_at) * 1000)
    .filter((t) => Number.isFinite(t) && t > 0);
  // Oś = horyzont planu budów (nie sztywne 24 h z pustką).
  let planEnd = xMin;
  if (orderEnds.length || orderStarts.length) {
    planEnd = Math.max(xMin, ...orderEnds, ...orderStarts);
  } else if (points && points.length) {
    const clipped = clipTimelinePoints(points, fromSec);
    if (clipped.length) planEnd = Math.max(xMin, ...clipped.map((p) => Number(p.t) * 1000));
  }
  const stopAt = Number(series && series.stop && series.stop.at) * 1000;
  if (Number.isFinite(stopAt) && stopAt > planEnd && stopAt < xMin + TIMELINE_MAX_MS + 24 * 3600 * 1000) {
    planEnd = stopAt;
  }

  const padMs = 20 * 60 * 1000;
  const minSpan = 60 * 60 * 1000;
  let xMax = planEnd + padMs;
  if (xMax < xMin + minSpan) xMax = xMin + minSpan;
  if (xMax > xMin + TIMELINE_MAX_MS) xMax = xMin + TIMELINE_MAX_MS;
  return { xMin, xMax, fromSec };
}

function timelineZoomWindow(xMin, xMax, dataEndMs) {
  // Domyślnie zoom na max = cały zakres osi planu.
  const fullWin = () => ({
    startValue: xMin,
    endValue: xMax,
  });
  if (!planetsZoomUserSet) return fullWin();

  const keep =
    planetsChartZoom && String(planetsChartZoomFor) === String(planetsSelectedId)
      ? planetsChartZoom
      : null;
  let a;
  let b;
  if (keep && keep.startValue != null && keep.endValue != null) {
    a = Number(keep.startValue);
    b = Number(keep.endValue);
  } else if (keep && typeof keep.start === "number" && typeof keep.end === "number") {
    const spanAll = xMax - xMin;
    a = xMin + (spanAll * Number(keep.start)) / 100;
    b = xMin + (spanAll * Number(keep.end)) / 100;
  } else {
    return fullWin();
  }
  if (!(b > a)) return fullWin();

  const usefulEnd = Math.max(xMin + 60 * 60 * 1000, Number(dataEndMs) || xMin);
  if (a >= usefulEnd - 60 * 1000) return fullWin();

  let span = b - a;
  const axisSpan = Math.max(60 * 1000, xMax - xMin);
  if (span > axisSpan) span = axisSpan;
  if (span < 60 * 1000) span = 60 * 1000;
  // Prawie cały zakres → potraktuj jako max (pełna oś).
  if (span >= axisSpan * 0.92) return fullWin();
  if (a < xMin) {
    a = xMin;
    b = a + span;
  }
  if (b > xMax) {
    b = xMax;
    a = Math.max(xMin, b - span);
  }
  return { startValue: a, endValue: b };
}

function sharedDataZoom(zoomWin, { slider = false } = {}) {
  const span = Math.max(
    60 * 1000,
    Number(zoomWin.endValue) - Number(zoomWin.startValue) || TIMELINE_MAX_MS
  );
  const base = {
    xAxisIndex: 0,
    filterMode: "none",
    startValue: zoomWin.startValue,
    endValue: zoomWin.endValue,
    minValueSpan: 30 * 60 * 1000,
    maxValueSpan: Math.max(span, TIMELINE_MAX_MS),
  };
  const inside = {
    ...base,
    id: TIMELINE_DZ_INSIDE,
    type: "inside",
    zoomOnMouseWheel: true,
    moveOnMouseMove: true,
    moveOnMouseWheel: false,
    throttle: 16,
  };
  if (!slider) return [inside];
  return [
    inside,
    {
      ...base,
      id: TIMELINE_DZ_SLIDER,
      type: "slider",
      height: 22,
      bottom: 4,
      realtime: true,
      throttle: 16,
      borderColor: "#3d5478",
      backgroundColor: "rgba(10, 14, 22, 0.75)",
      fillerColor: "rgba(88, 150, 230, 0.28)",
      handleStyle: { color: "#5aa6d6", borderColor: "#8ec3ea" },
      textStyle: { color: "#a8b0c0", fontSize: 10 },
      labelFormatter(value) {
        const d = new Date(value);
        return d.toLocaleString("pl-PL", {
          day: "2-digit",
          month: "2-digit",
          hour: "2-digit",
          minute: "2-digit",
        });
      },
    },
  ];
}

/** Odczyt okna X z dowolnego wykresu stacka. */
function readTimelineZoomFrom(chart) {
  if (!chart) return null;
  try {
    const zoom = chart.getOption().dataZoom || [];
    const xZooms = zoom.filter(
      (z) =>
        z &&
        (z.xAxisIndex === 0 ||
          z.xAxisIndex == null ||
          (Array.isArray(z.xAxisIndex) && z.xAxisIndex.includes(0)))
    );
    const xZoom =
      xZooms.find((z) => z.startValue != null && z.endValue != null) || xZooms[0];
    if (!xZoom) return null;
    let a = xZoom.startValue != null ? Number(xZoom.startValue) : NaN;
    let b = xZoom.endValue != null ? Number(xZoom.endValue) : NaN;
    if (!(b > a)) {
      const ext = chartTimeExtentMs(chart);
      if (!ext || typeof xZoom.start !== "number" || typeof xZoom.end !== "number") return null;
      const span = ext[1] - ext[0];
      if (!(span > 0)) return null;
      a = ext[0] + (span * Number(xZoom.start)) / 100;
      b = ext[0] + (span * Number(xZoom.end)) / 100;
    }
    if (!(b > a)) return null;
    return { startValue: a, endValue: b };
  } catch (_) {
    return null;
  }
}

/**
 * To samo okno czasu na surowce + oba tory.
 * Zawsze po `id` — bez id setOption([bit,bit]) niszczył suwak (type:slider).
 */
function applyTimelineZoomWindow(startValue, endValue, { skipChart = null, immediate = false } = {}) {
  if (!(Number(endValue) > Number(startValue))) return;
  const a = Number(startValue);
  const b = Number(endValue);
  planetsChartZoom = { startValue: a, endValue: b };
  planetsChartZoomFor = String(planetsSelectedId);
  const bit = { startValue: a, endValue: b };
  const mainDz = [
    { id: TIMELINE_DZ_INSIDE, ...bit },
    { id: TIMELINE_DZ_SLIDER, ...bit },
  ];
  const laneDz = [{ id: TIMELINE_DZ_INSIDE, ...bit }];
  const targets = [
    [planetsChart, mainDz],
    [planetsLaneBuildings, laneDz],
    [planetsLaneShips, laneDz],
    [planetsLaneLf, laneDz],
  ];
  const opt = immediate
    ? { lazyUpdate: false, silent: true }
    : { lazyUpdate: true, silent: true };
  planetsZoomSyncing = true;
  try {
    for (const [chart, dataZoom] of targets) {
      if (!chart || chart === skipChart) continue;
      chart.setOption({ dataZoom }, opt);
    }
  } finally {
    // connect może odpalić datazoom po setOption — trzymaj flagę przez klatkę.
    requestAnimationFrame(() => {
      planetsZoomSyncing = false;
    });
  }
}

function markTimelineZoomBusy() {
  planetsZoomBusy = true;
  planetsZoomUserSet = true;
  if (planetsZoomBusyTimer) clearTimeout(planetsZoomBusyTimer);
  planetsZoomBusyTimer = setTimeout(() => {
    planetsZoomBusy = false;
    planetsZoomBusyTimer = null;
  }, 400);
}

function onTimelineDataZoom(sourceChart) {
  if (planetsZoomSyncing) return;
  markTimelineZoomBusy();
  if (planetsZoomSyncRaf) cancelAnimationFrame(planetsZoomSyncRaf);
  planetsZoomSyncRaf = requestAnimationFrame(() => {
    planetsZoomSyncRaf = null;
    if (planetsZoomSyncing) return;
    const z = readTimelineZoomFrom(sourceChart) || readTimelineZoomFrom(planetsChart);
    if (!z) return;
    // Sync tylko tory — suwak na wykresie surowców zostaje (skipChart).
    applyTimelineZoomWindow(z.startValue, z.endValue, {
      skipChart: planetsChart,
      immediate: true,
    });
    refreshResourceYScaleFromZoom();
  });
}

function clipCapAmount(value, cap) {
  const n = Math.round(Number(value) || 0);
  const c = Number(cap);
  if (Number.isFinite(c) && c > 0) return Math.max(0, Math.min(n, Math.round(c)));
  return Math.max(0, n);
}

function interpolateTimelineCapPoint(a, b, capT) {
  const dt = Number(b.t) - Number(a.t);
  const frac = dt > 0 ? (Number(capT) - Number(a.t)) / dt : 0;
  const mix = (key) => Number(a[key]) + (Number(b[key]) - Number(a[key])) * frac;
  const capOf = (key) => (a[key] != null ? a[key] : b[key]);
  return {
    t: capT,
    h: a.h != null && b.h != null ? Number(a.h) + (Number(b.h) - Number(a.h)) * frac : a.h,
    metal: clipCapAmount(mix("metal"), capOf("cap_metal")),
    crystal: clipCapAmount(mix("crystal"), capOf("cap_crystal")),
    deuterium: clipCapAmount(mix("deuterium"), capOf("cap_deuterium")),
    rate_metal: a.rate_metal,
    rate_crystal: a.rate_crystal,
    rate_deuterium: a.rate_deuterium,
    cap_metal: a.cap_metal,
    cap_crystal: a.cap_crystal,
    cap_deuterium: a.cap_deuterium,
    potential_metal: a.potential_metal,
    potential_crystal: a.potential_crystal,
    potential_deuterium: a.potential_deuterium,
  };
}

function clipTimelinePoints(raw, fromSec) {
  const start = Number(fromSec) || Number(raw && raw[0] && raw[0].t) || Date.now() / 1000;
  const cap = start + TIMELINE_MAX_MS / 1000 + 24 * 3600;
  const kept = [];
  const later = [];
  for (const p of raw || []) {
    const t = Number(p && p.t);
    if (!Number.isFinite(t)) continue;
    if (t >= start - 1 && t <= cap) kept.push(p);
    else if (t > cap) later.push(p);
  }
  // Długi skok poza okno: jeden punkt w środku nie narysuje linii — dokładamy krawędź.
  if (kept.length === 1 && later.length) {
    later.sort((a, b) => Number(a.t) - Number(b.t));
    const a = kept[0];
    const b = later[0];
    if (Number(a.t) < cap - 0.5 && Number(b.t) > Number(a.t)) {
      kept.push(interpolateTimelineCapPoint(a, b, cap));
    }
  }
  return kept;
}

function densifyTimelinePoints(raw) {
  /** Backend daje załamania; tu co ~2–5 min, żeby tooltip był pod kursorem wszędzie. */
  if (!Array.isArray(raw) || raw.length < 2) return raw || [];
  const clipped = clipTimelinePoints(raw, Number(raw[0] && raw[0].t));
  if (clipped.length < 2) return clipped.length ? clipped : raw.slice(0, 1);
  const span = Math.max(1, Number(clipped[clipped.length - 1].t) - Number(clipped[0].t));
  const step = Math.max(60, Math.min(300, Math.floor(span / 800)));
  const out = [];
  for (let i = 0; i < clipped.length - 1; i++) {
    const a = clipped[i];
    const b = clipped[i + 1];
    out.push(a);
    const dt = Number(b.t) - Number(a.t);
    if (dt <= step + 0.5) continue;
    // Skok poza horyzont osi (np. nanity na 10**12) — nie interpoluj miliardów punktów.
    if (dt > TIMELINE_MAX_MS / 1000) continue;
    const n = Math.floor(dt / step);
    for (let k = 1; k < n; k++) {
      const t = Number(a.t) + k * step;
      if (t >= Number(b.t) - 0.5) break;
      const frac = (t - Number(a.t)) / dt;
      out.push({
        t,
        h: a.h != null ? Number(a.h) + ((Number(b.h) - Number(a.h)) * frac) : undefined,
        metal: Math.round(Number(a.metal) + (Number(b.metal) - Number(a.metal)) * frac),
        crystal: Math.round(Number(a.crystal) + (Number(b.crystal) - Number(a.crystal)) * frac),
        deuterium: Math.round(Number(a.deuterium) + (Number(b.deuterium) - Number(a.deuterium)) * frac),
        rate_metal: a.rate_metal,
        rate_crystal: a.rate_crystal,
        rate_deuterium: a.rate_deuterium,
        cap_metal: a.cap_metal,
        cap_crystal: a.cap_crystal,
        cap_deuterium: a.cap_deuterium,
      });
    }
  }
  out.push(clipped[clipped.length - 1]);
  return out;
}

function fmtDuration(sec) {
  const s = Math.max(0, Math.round(Number(sec) || 0));
  const h = Math.floor(s / 3600);
  const m = Math.floor((s % 3600) / 60);
  const r = s % 60;
  if (h > 0) return `${h}h ${m}m`;
  if (m > 0) return `${m}m ${r}s`;
  return `${r}s`;
}

function lfOrdersForChart(series) {
  const rows = Array.isArray(series && series.lf_buildings) ? series.lf_buildings : [];
  return rows.map((row) => ({
    ...row,
    kind: "lf_building",
    queue: "lf_buildings",
  }));
}

function lfResearchOrdersForChart(series) {
  const rows = Array.isArray(series && series.lf_research) ? series.lf_research : [];
  return rows.map((row) => ({
    ...row,
    kind: "lf_research",
    queue: "lf_research",
  }));
}

function researchOrdersForChart(series) {
  const rows = Array.isArray(series && series.research) ? series.research : [];
  return rows.map((row) => ({
    ...row,
    kind: "research",
    queue: "research",
  }));
}

function mergedPlanOrders(series) {
  const eco = buildOrdersForChart(series || {});
  const lf = lfOrdersForChart(series);
  const lfRes = lfResearchOrdersForChart(series);
  const research = researchOrdersForChart(series);
  return eco.concat(lf, lfRes, research).sort((a, b) => {
    const ta = a.start_at == null ? Number.POSITIVE_INFINITY : Number(a.start_at);
    const tb = b.start_at == null ? Number.POSITIVE_INFINITY : Number(b.start_at);
    return ta - tb;
  });
}

function buildOrdersForChart(series) {
  const fromOrders = Array.isArray(series.orders) ? series.orders : [];
  if (fromOrders.length) return fromOrders;
  return (series.events || [])
    .filter((ev) => ev.kind === "build_start")
    .map((ev) => ({
      item_id: ev.item_id,
      name: ev.name,
      label: ev.label,
      to_level: ev.to_level,
      quantity: ev.quantity || 1,
      kind: ev.item_id === 212 ? "ship" : "building",
      start_at: ev.t,
      complete_at: ev.complete_at || ev.t + (ev.seconds || 0),
      seconds: ev.seconds || 0,
      metal: ev.cost_metal != null ? ev.cost_metal : Math.abs(ev.metal || 0),
      crystal: ev.cost_crystal != null ? ev.cost_crystal : Math.abs(ev.crystal || 0),
      deuterium: ev.cost_deuterium != null ? ev.cost_deuterium : Math.abs(ev.deuterium || 0),
    }));
}

function shortBuildTag(order) {
  if (orderKind(order) === "lf") {
    const batch = Number(order.batch || order.quantity) || 1;
    const lvl = Number(order.to_level) || 0;
    if (batch > 1) return `+${batch}`;
    return lvl ? `FŻ${lvl}` : "FŻ";
  }
  const id = Number(order.item_id);
  const lvl = Number(order.to_level) || 0;
  const qty = Number(order.quantity) || 1;
  if (id === 212) return `sat×${qty}`;
  const map = {
    1: "M",
    2: "K",
    3: "D",
    4: "E",
    14: "rob",
    21: "stocz",
    22: "magM",
    23: "magK",
    24: "magD",
  };
  const prefix = map[id] || `b${id}`;
  return lvl ? `${prefix}${lvl}` : prefix;
}

/** Budynek vs stocznia vs przerwa — kolory markerów / podświetlenia na osi. */
function orderKind(order) {
  if (!order) return "building";
  if (order.kind === "gap") return "gap";
  if (order.kind === "lf_building" || order.queue === "lf_buildings") return "lf";
  if (order.kind === "lf_research" || order.queue === "lf_research") return "lf";
  if (order.kind === "research" || order.queue === "research") return "building";
  if (order.kind === "ship" || Number(order.item_id) === 212) return "ship";
  return "building";
}

const BUILD_KIND_STYLE = {
  building: {
    marker: "#8ec3ea",
    markerHi: "#b8daf5",
    line: "rgba(142, 195, 234, 0.55)",
    area: "rgba(142, 195, 234, 0.22)",
    areaBorder: "rgba(142, 195, 234, 0.65)",
    yFrac: 0.88,
  },
  ship: {
    marker: "#e8b86d",
    markerHi: "#f0d09a",
    line: "rgba(232, 184, 109, 0.55)",
    area: "rgba(232, 184, 109, 0.22)",
    areaBorder: "rgba(232, 184, 109, 0.65)",
    yFrac: 0.78,
  },
  gap: {
    marker: "#8a93a8",
    markerHi: "#a8b0c4",
    line: "rgba(138, 147, 168, 0.55)",
    area: "rgba(138, 147, 168, 0.2)",
    areaBorder: "rgba(168, 176, 196, 0.7)",
    yFrac: 0.88,
  },
  lf: {
    marker: "#c4a0f0",
    markerHi: "#dcc4f8",
    line: "rgba(196, 160, 240, 0.55)",
    area: "rgba(196, 160, 240, 0.22)",
    areaBorder: "rgba(196, 160, 240, 0.65)",
    yFrac: 0.68,
  },
};

function isBuildMarkerSeries(name) {
  return name === "Budynki" || name === "Stocznia" || name === "Formy Życia";
}

function buildTooltipHtml(orderOrGroup) {
  const list = Array.isArray(orderOrGroup) ? orderOrGroup : [orderOrGroup];
  const parts = list.map((order, i) => {
    const kind = orderKind(order);
    const start = orderWaitsDispatch(order) ? "czeka na dosył" : planClock(order.start_at);
    const end = orderWaitsDispatch(order) ? "czeka na dosył" : planClock(order.complete_at);
    if (kind === "gap") {
      const reason = order.why || order.label || "brak surowców";
      return (
        (i ? `<hr style="border:0;border-top:1px solid #2a3548;margin:6px 0">` : "") +
        `<div><b>Przerwa</b> <span class="muted">(oczekiwanie)</span></div>` +
        `<div style="margin-top:4px">od: <b>${escText(start)}</b></div>` +
        `<div>do: <b>${escText(end)}</b></div>` +
        `<div>czas: <b>${escText(fmtDuration(order.complete_at - order.start_at))}</b></div>` +
        `<div style="margin-top:6px;color:#b0b8c8">${escText(reason)}</div>`
      );
    }
    const title = order.label || order.name || "Budowa";
    const kindLabel = kind === "ship" ? "stocznia" : kind === "lf" ? "formy życia" : "budynek";
    const batch = Number(order.batch || 0);
    const fromLvl = Number(order.from_level);
    const lvl =
      kind === "ship"
        ? `sztuk: <b>${fmtNum(order.quantity || 1)}</b>`
        : kind === "lf"
          ? `poziomy: <b>${Number.isFinite(fromLvl) ? fmtNum(fromLvl) : "?"}→${fmtNum(
              order.to_level || 0
            )}</b>${batch > 1 ? ` · paczka <b>+${fmtNum(batch)}</b>` : ""}`
          : `poziom: <b>${fmtNum(order.to_level || 0)}</b>`;
    return (
      (i ? `<hr style="border:0;border-top:1px solid #2a3548;margin:6px 0">` : "") +
      `<div><b>${escText(title)}</b> <span class="muted">(${escText(kindLabel)})</span></div>` +
      `<div class="muted">${lvl}</div>` +
      `<div style="margin-top:4px">start: <b>${escText(start)}</b></div>` +
      `<div>koniec: <b>${escText(end)}</b></div>` +
      `<div>czas: <b>${escText(fmtDuration(order.seconds || order.complete_at - order.start_at))}</b></div>` +
      (order.why
        ? `<div style="margin-top:6px;color:#9ec4e8">dlaczego: <b>${escText(order.why)}</b></div>`
        : "") +
      `<div style="margin-top:4px">koszt M/K/D:</div>` +
      `<div><b>${fmtNum(order.metal)}</b> / <b>${fmtNum(order.crystal)}</b> / <b>${fmtNum(order.deuterium)}</b></div>` +
      (planLackText(order)
        ? `<div style="margin-top:4px">${escText(planLackText(order))}</div>`
        : "")
    );
  });
  return parts.join("");
}

function markAreaForOrders(orders, style) {
  const list = (orders || []).filter((order) => {
    if (orderWaitsDispatch(order)) return false;
    const end = Number(order && order.complete_at);
    return Number.isFinite(end) && end > 0 && end < Date.now() / 1000 + 8 * 24 * 3600;
  });
  if (!list.length) return { silent: true, data: [] };
  const startMs = Math.min(...list.map((o) => Number(o.start_at) * 1000));
  const endMs = Math.max(...list.map((o) => Number(o.complete_at) * 1000));
  return {
    silent: true,
    itemStyle: {
      color: style.area,
      borderColor: style.areaBorder,
      borderWidth: 1,
    },
    data: [[{ xAxis: startMs }, { xAxis: endMs }]],
  };
}

function highlightMarkLines(startMs, endMs, style) {
  return {
    silent: true,
    symbol: "none",
    label: { show: false },
    lineStyle: {
      color: style.areaBorder,
      type: "dashed",
      width: 1,
    },
    data: [{ xAxis: startMs }, { xAxis: endMs }],
  };
}

function setBuildHighlight(orderOrGroup) {
  if (!orderOrGroup) return;
  const list = Array.isArray(orderOrGroup) ? orderOrGroup : [orderOrGroup];
  if (!list.length) return;
  const timed = list.filter((o) => !orderWaitsDispatch(o) && Number(o.start_at) > 0);
  const gaps = list.filter((o) => orderKind(o) === "gap");
  const buildings = list.filter((o) => orderKind(o) === "building");
  const ships = list.filter((o) => orderKind(o) === "ship");
  const lfs = list.filter((o) => orderKind(o) === "lf");
  const startMs = timed.length ? Math.min(...timed.map((o) => Number(o.start_at) * 1000)) : 0;
  const endMs = timed.length ? Math.max(...timed.map((o) => Number(o.complete_at) * 1000)) : 0;
  const style = gaps.length
    ? BUILD_KIND_STYLE.gap
    : lfs.length && !buildings.length && !ships.length
      ? BUILD_KIND_STYLE.lf
      : ships.length && !buildings.length
        ? BUILD_KIND_STYLE.ship
        : BUILD_KIND_STYLE.building;
  const lines = startMs > 0 ? highlightMarkLines(startMs, endMs, style) : { silent: true, symbol: "none", data: [] };
  const gapArea = markAreaForOrders(gaps, BUILD_KIND_STYLE.gap);
  const buildArea = gaps.length
    ? gapArea
    : markAreaForOrders(buildings, BUILD_KIND_STYLE.building);

  if (planetsChart) {
    planetsChart.setOption(
      {
        series: [
          {
            markArea: buildArea,
            markLine: lines,
          },
          {
            markArea: gaps.length
              ? gapArea
              : markAreaForOrders(ships, BUILD_KIND_STYLE.ship),
          },
        ],
      },
      { lazyUpdate: true }
    );
  }
  if (planetsLaneBuildings) {
    planetsLaneBuildings.setOption(
      { series: [{ markLine: lines, markArea: buildArea }] },
      { lazyUpdate: true }
    );
  }
  if (planetsLaneShips) {
    planetsLaneShips.setOption(
      {
        series: [
          {
            markLine: lines,
            markArea: gaps.length
              ? gapArea
              : markAreaForOrders(ships, BUILD_KIND_STYLE.ship),
          },
        ],
      },
      { lazyUpdate: true }
    );
  }
  if (planetsLaneLf) {
    planetsLaneLf.setOption(
      {
        series: [
          {
            markLine: lines,
            markArea: markAreaForOrders(lfs, BUILD_KIND_STYLE.lf),
          },
        ],
      },
      { lazyUpdate: true }
    );
  }
}

function timelineTipEl() {
  return document.getElementById("planet-timeline-tip");
}

/** Tip przy słupku / czasie na osi (nie na sztywno w prawym rogu). */
function positionTimelineTipAtTime(tSec) {
  const tip = timelineTipEl();
  const wrap = document.querySelector(".planet-timeline-stack");
  const chartEl = document.getElementById("planet-timeline-chart");
  if (!tip || !wrap || !chartEl || !planetsChart) return;
  const tMs = Number(tSec) * 1000;
  if (!Number.isFinite(tMs)) return;
  let xPx = null;
  try {
    const raw = planetsChart.convertToPixel({ xAxisIndex: 0 }, tMs);
    xPx = Array.isArray(raw) ? Number(raw[0]) : Number(raw);
  } catch (_) {
    xPx = null;
  }
  if (!(xPx >= 0)) {
    tip.style.left = "";
    tip.style.right = "12px";
    tip.style.top = "8px";
    tip.classList.remove("is-anchored");
    return;
  }
  const wrapRect = wrap.getBoundingClientRect();
  const chartRect = chartEl.getBoundingClientRect();
  const tipW = Math.max(tip.offsetWidth || 220, 180);
  const barX = chartRect.left - wrapRect.left + xPx;
  let left = barX + 12;
  if (left + tipW > wrapRect.width - 8) left = barX - tipW - 12;
  left = Math.max(8, Math.min(left, wrapRect.width - tipW - 8));
  tip.style.right = "auto";
  tip.style.left = `${Math.round(left)}px`;
  tip.style.top = "8px";
  tip.classList.add("is-anchored");
}

function showUnifiedTimelineTip(html, atSec) {
  const tip = timelineTipEl();
  if (!tip) return;
  tip.innerHTML = html || "";
  tip.hidden = false;
  tip.classList.add("is-open");
  const t = Number(atSec);
  requestAnimationFrame(() => {
    if (Number.isFinite(t)) positionTimelineTipAtTime(t);
    else {
      tip.style.left = "";
      tip.style.right = "12px";
      tip.style.top = "8px";
      tip.classList.remove("is-anchored");
    }
  });
}

function hideUnifiedTimelineTip() {
  const tip = timelineTipEl();
  if (!tip) return;
  tip.hidden = true;
  tip.classList.remove("is-open");
  tip.classList.remove("is-anchored");
  tip.style.left = "";
  tip.style.right = "";
  tip.style.top = "";
  tip.innerHTML = "";
}

function tipTimeForOrders(list) {
  if (!list || !list.length) return null;
  const starts = list
    .filter((o) => !orderWaitsDispatch(o))
    .map((o) => Number(o.start_at))
    .filter((n) => Number.isFinite(n) && n > 0);
  const ends = list
    .filter((o) => !orderWaitsDispatch(o))
    .map((o) => Number(o.complete_at))
    .filter((n) => Number.isFinite(n) && n > 0);
  if (!starts.length) return null;
  const a = Math.min(...starts);
  const b = ends.length ? Math.max(...ends) : a;
  return (a + b) / 2;
}

function showBuildChartTip(orderOrGroup) {
  const list = Array.isArray(orderOrGroup) ? orderOrGroup : [orderOrGroup];
  if (!list.length) return;
  planetsTipLock = list;
  setBuildHighlight(list);
  showUnifiedTimelineTip(buildTooltipHtml(list), tipTimeForOrders(list));
}

function clearBuildHighlight() {
  // Soft refresh (1 s) odpala mouseout — nie gasimy tipu w trakcie patcha.
  if (planetsSoftUpdating) return;
  planetsTipLock = null;
  const emptyArea = { silent: true, data: [] };
  const emptyLine = { silent: true, symbol: "none", data: [] };
  hideUnifiedTimelineTip();
  if (planetsChart) {
    planetsChart.setOption(
      {
        series: [
          { markArea: emptyArea, markLine: emptyLine },
          { markArea: emptyArea },
        ],
      },
      { lazyUpdate: true }
    );
  }
  if (planetsLaneBuildings) {
    planetsLaneBuildings.setOption(
      { series: [{ markArea: emptyArea, markLine: emptyLine }] },
      { lazyUpdate: true }
    );
  }
  if (planetsLaneShips) {
    planetsLaneShips.setOption(
      { series: [{ markArea: emptyArea, markLine: emptyLine }] },
      { lazyUpdate: true }
    );
  }
  if (planetsLaneLf) {
    planetsLaneLf.setOption(
      { series: [{ markArea: emptyArea, markLine: emptyLine }] },
      { lazyUpdate: true }
    );
  }
}

function planClock(sec) {
  if (sec == null || sec === "") return "czeka na dosył";
  const n = Number(sec);
  if (!Number.isFinite(n) || n <= 0) return "czeka na dosył";
  return new Date(n * 1000).toLocaleString("pl-PL", {
    day: "2-digit",
    month: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
  });
}

function waitForLabel(key) {
  if (key === "metal") return "metal";
  if (key === "crystal") return "kryształ";
  if (key === "deuterium") return "deuter";
  return "";
}

function waitForGenitive(key) {
  if (key === "metal") return "metalu";
  if (key === "crystal") return "kryształu";
  if (key === "deuterium") return "deuteru";
  return "";
}

function stockAtSec(tSec) {
  const pts = planetsResourcePoints;
  if (!pts || !pts.length || !Number.isFinite(tSec)) return selectedPlanetStock();
  let best = pts[0];
  let bestDt = Math.abs(Number(best.t) - tSec);
  for (const p of pts) {
    const dt = Math.abs(Number(p.t) - tSec);
    if (dt < bestDt) {
      best = p;
      bestDt = dt;
    }
  }
  return {
    metal: Number(best.metal) || 0,
    crystal: Number(best.crystal) || 0,
    deuterium: Number(best.deuterium) || 0,
  };
}

function waveCostOrder(orders, index) {
  const order = orders[index];
  if (!order) return order;
  const start = Number(order.start_at);
  const cost = {
    metal: 0,
    crystal: 0,
    deuterium: 0,
    wait_for: order.wait_for,
    item_id: order.item_id,
    why: order.why,
  };
  for (let j = index; j < (orders || []).length; j++) {
    const row = orders[j];
    if (isGameQueueOrder(row)) continue;
    if (Math.abs(Number(row.start_at) - start) > 2) break;
    cost.metal += Number(row.metal) || 0;
    cost.crystal += Number(row.crystal) || 0;
    cost.deuterium += Number(row.deuterium) || 0;
    if (!cost.wait_for && row.wait_for) cost.wait_for = row.wait_for;
  }
  return cost;
}

function gapResourceFromStock(order, atSec) {
  const stock = stockAtSec(atSec);
  if (!stock || !order) return "";
  const rows = [
    ["metal", "metalu"],
    ["crystal", "kryształu"],
    ["deuterium", "deuteru"],
  ];
  let worst = "";
  let worstLack = 0;
  for (const [key, name] of rows) {
    const lack = (Number(order[key]) || 0) - (Number(stock[key]) || 0);
    if (lack > worstLack) {
      worstLack = lack;
      worst = name;
    }
  }
  return worst;
}

function buildPlanSignature(orders, stop) {
  const stopSig = stop && stop.message ? String(stop.message) : "";
  if ((!orders || !orders.length) && !stopSig) return "empty";
  const body = (orders || [])
    .map(
      (o) =>
        `${o.queue || ""}:${o.item_id || o.tech_id || ""}:${Math.round(Number(o.start_at))}:${Math.round(Number(o.complete_at))}:${o.wait_for || ""}:${o.batch || ""}`
    )
    .join("|");
  return body + "#" + stopSig;
}

function isGameQueueOrder(order) {
  return (
    !!order &&
    (order.paid === true ||
      order.queued === true ||
      order.why === "in_game" ||
      order.why === "queue_plan")
  );
}

/** Budynki nadal w kolejce gry, w kolejności startu. */
function gameQueueBuildings(orders, nowSec) {
  const rows = [];
  for (const order of orders || []) {
    if (orderKind(order) !== "building" || !isGameQueueOrder(order)) continue;
    const end = Number(order.complete_at);
    if (!(end > nowSec)) continue;
    rows.push(order);
  }
  rows.sort(
    (a, b) =>
      Number(a.start_at) - Number(b.start_at) ||
      Number(a.complete_at) - Number(b.complete_at)
  );
  return rows;
}

/**
 * Kiedy w kolejce zostaną 2 budynki.
 * 3 zajęte → koniec 1., 4 → koniec 2., 5 → koniec 3.
 */
function queueDropToTwo(orders, nowSec) {
  if (String(planetsSelectedId) === "__all__") return null;
  const queue = gameQueueBuildings(orders, nowSec);
  if (queue.length <= 2) return null;
  const at = Number(queue[queue.length - 3].complete_at);
  if (!Number.isFinite(at)) return null;
  return { occupied: queue.length, at };
}

function slotWaitLabel(occupied) {
  if (occupied >= 5) return "5 slotów zajętych · czekam aż zostaną 2";
  return `${occupied} sloty zajęte · czekam aż zostaną 2`;
}

function selectedPlanetStock() {
  const planets = Object.values((store.api.account && store.api.account.planets) || {});
  const planet = planets.find((p) => String(p.id) === String(planetsSelectedId));
  if (!planet) return null;
  const res = planet.resources || planet;
  return {
    metal: Number(res.metal) || 0,
    crystal: Number(res.crystal) || 0,
    deuterium: Number(res.deuterium) || 0,
  };
}

/** Przerwa przed krokiem: magazyn się zapełnia, albo brak konkretnego surowca. */
function planGapReason(order, atSec) {
  const itemId = Number(order && order.item_id);
  const magName =
    itemId === 22 ? "metalu" : itemId === 23 ? "kryształu" : itemId === 24 ? "deuteru" : "";
  const why = String((order && order.why) || "");
  const resName =
    waitForGenitive(order && order.wait_for) || gapResourceFromStock(order, atSec);
  const lack = resName ? "brak " + resName : "brak surowców";
  if (!magName || why.indexOf("cap") < 0) return lack;
  const stock = selectedPlanetStock();
  if (!stock) return "czekam aż zapełni się magazyn " + magName;
  const covered =
    stock.metal >= (Number(order.metal) || 0) &&
    stock.crystal >= (Number(order.crystal) || 0) &&
    stock.deuterium >= (Number(order.deuterium) || 0);
  if (!covered) return lack;
  return "czekam aż zapełni się magazyn " + magName;
}

function pushPlanGap(parts, gapTips, from, to, reason, live) {
  const gapIdx = gapTips.length;
  gapTips.push({
    kind: "gap",
    start_at: from,
    complete_at: to,
    label: "Przerwa",
    why: reason,
  });
  // Slot: odliczanie do chwili, aż zostaną 2. Surowce: długość przerwy.
  const dur = live ? to - Date.now() / 1000 : to - from;
  const liveAttr = live ? ` data-gap-end="${to}"` : "";
  parts.push(
    `<button type="button" class="build-plan-gap" data-gap-idx="${gapIdx}"${liveAttr} title="${escText(reason)}">` +
      `<span class="bp-name">przerwa · ${escText(reason)}</span>` +
      `<span class="bp-start">${escText(planClock(from))}</span>` +
      `<span class="bp-end">${escText(planClock(to))}</span>` +
      `<span class="bp-dur">${escText(fmtDuration(dur))}</span>` +
      `<span class="bp-cost">—</span>` +
      `</button>`
  );
}

/** Odliczanie na przerwie — bez przebudowy całej listy. */
function patchBuildPlanCountdowns() {
  const box = document.getElementById("planet-build-plan");
  if (!box) return false;
  const now = Date.now() / 1000;
  let expired = false;
  box.querySelectorAll(".plan-row").forEach((row) => {
    const kind = row.getAttribute("data-remain-kind") || "";
    const start = Number(row.getAttribute("data-start"));
    const end = Number(row.getAttribute("data-end"));
    const rem = row.querySelector(".pl-rem");
    if (!rem) return;
    if (kind === "end" && Number.isFinite(end)) {
      const left = end - now;
      if (left <= 0) expired = true;
      rem.textContent = left > 0 ? "za " + dur(left) : "0s";
    } else if (kind === "start" && Number.isFinite(start)) {
      const left = start - now;
      if (left <= 0) expired = true;
      rem.textContent = left > 0 ? "za " + dur(left) : "0s";
    }
    const bar = row.querySelector(".plan-progress i");
    if (bar && Number.isFinite(start) && Number.isFinite(end) && end > start) {
      const pct = Math.max(0, Math.min(100, ((now - start) / (end - start)) * 100));
      bar.style.width = pct.toFixed(1) + "%";
    }
  });
  box.querySelectorAll(".build-plan-gap[data-gap-end]").forEach((btn) => {
    const end = Number(btn.getAttribute("data-gap-end"));
    if (!Number.isFinite(end)) return;
    const left = end - now;
    if (left <= 0) expired = true;
    const durEl = btn.querySelector(".bp-dur");
    if (durEl) durEl.textContent = fmtDuration(Math.max(0, left));
  });
  return expired;
}

/** Sygnatura schodków magazynu — soft nie rusza linii, dopóki cap się nie zmieni. */
function capsSignature(points) {
  if (!points || !points.length) return "";
  const jumps = [];
  let prev = "";
  for (const p of points) {
    const key = `${p.cap_metal}|${p.cap_crystal}|${p.cap_deuterium}`;
    if (key === prev) continue;
    jumps.push(`${Math.round(Number(p.t))}:${key}`);
    prev = key;
  }
  return jumps.join(";");
}

/** Dane pod linię schodkową (step) — płasko, skok tylko gdy cap_*. */
function capStepData(points, key) {
  if (!points || !points.length) return [];
  const out = [];
  let prev = null;
  for (const p of points) {
    const t = Number(p.t) * 1000;
    const v = Number(p[key]) || 0;
    if (!(v > 0)) continue;
    if (prev === null) {
      out.push([t, v]);
      prev = v;
      continue;
    }
    if (v !== prev) {
      out.push([t, v]);
      prev = v;
    }
  }
  if (!out.length) return [];
  const lastT = Number(points[points.length - 1].t) * 1000;
  if (out[out.length - 1][0] < lastT) out.push([lastT, prev]);
  return out;
}

function capStepSeries(name, color, data) {
  return {
    name,
    type: "line",
    step: "end",
    showSymbol: false,
    silent: true,
    legendHoverLink: false,
    showInLegend: false,
    data,
    lineStyle: { color, type: "dashed", width: 1, opacity: 0.85 },
    itemStyle: { color },
    z: 2,
  };
}

function ecoStepId(row) {
  if (!row) return "";
  const marked = String(row.for_step || row.step_id || "").trim();
  if (marked) return marked;
  const id = Number(row.item_id) || 0;
  const to = Number(row.to_level || row.to) || 0;
  if ((id === 1 || id === 2 || id === 3) && to > 0) return `eco:${id}:${to}`;
  return "";
}

function satBelongsToMine(building, sat) {
  if (!building || !sat) return false;
  const mine = Number(building.item_id);
  if (mine !== 1 && mine !== 2 && mine !== 3) return false;
  if (orderKind(sat) !== "ship") return false;
  const bId = ecoStepId(building);
  const sId = ecoStepId(sat);
  return Boolean(bId && sId && bId === sId);
}

function mergeMineSatOrders(orders) {
  const list = Array.isArray(orders) ? orders : [];
  const used = new Set();
  const out = [];
  for (let i = 0; i < list.length; i++) {
    if (used.has(i)) continue;
    const order = list[i];
    if (orderKind(order) !== "building") {
      out.push(order);
      continue;
    }
    const sats = [];
    for (let j = 0; j < list.length; j++) {
      if (j === i || used.has(j)) continue;
      if (!satBelongsToMine(order, list[j])) continue;
      sats.push(list[j]);
      used.add(j);
    }
    if (!sats.length) {
      out.push(order);
      continue;
    }
    const qty = sats.reduce((sum, sat) => sum + Math.max(1, Number(sat.quantity) || 1), 0);
    const metal = Number(order.metal) || 0;
    const crystal =
      (Number(order.crystal) || 0) + sats.reduce((sum, sat) => sum + (Number(sat.crystal) || 0), 0);
    const deuterium =
      (Number(order.deuterium) || 0) + sats.reduce((sum, sat) => sum + (Number(sat.deuterium) || 0), 0);
    const title = String(order.label || order.name || shortBuildTag(order));
    out.push({
      ...order,
      sat_qty: qty,
      metal,
      crystal,
      deuterium,
      label: title.includes("Satelita") ? title : `${title} + Satelita słoneczny ×${qty}`,
    });
  }
  return out;
}

function planDispatchMarks(series) {
  const rows = (((series || {}).plan_list || {}).rows) || [];
  const out = [];
  for (const row of rows) {
    const arr = Number((row.dispatch || {}).arr_at || row.end_at);
    if (!Number.isFinite(arr) || arr <= 0) continue;
    if (row.kind !== "dispatch" && row.kind !== "merged") continue;
    out.push({
      value: [arr * 1000, 0],
      name: (row.dispatch && row.dispatch.step) || row.what || "dosył",
    });
  }
  return out;
}

function planStartMarks(series) {
  const rows = (((series || {}).plan_list || {}).rows) || [];
  const out = [];
  for (const row of rows) {
    if (row.kind !== "plan") continue;
    const start = Number(row.start_at);
    if (!Number.isFinite(start) || start <= 0) continue;
    out.push({ value: [start * 1000, 0], name: row.what || "krok" });
  }
  return out;
}

function planRemainText(row) {
  if (!row) return "—";
  if (row.remain_s == null || row.remain_kind === "none") {
    return row.remain_why ? "— · " + row.remain_why : "—";
  }
  const n = Number(row.remain_s);
  if (!Number.isFinite(n)) return "— · czas nie do policzenia";
  if (row.remain_kind === "duration") return dur(n);
  return "za " + dur(n);
}

function planCostShort(cost) {
  const c = cost || {};
  return fmtShortRes(c.metal) + " / " + fmtShortRes(c.crystal) + " / " + fmtShortRes(c.deuterium);
}

function planImpactHtml(impact) {
  if (!impact) return "";
  const withAt = Number(impact.start_with);
  const withoutAt = Number(impact.start_without);
  let without = "bez dosyłu: nie ruszy w 7 dni";
  if (!impact.without_late && Number.isFinite(withoutAt) && withoutAt > 0) {
    without = "bez dosyłu: " + clock(withoutAt);
  }
  const withTxt = Number.isFinite(withAt) && withAt > 0 ? clock(withAt) : "—";
  return `<div class="plan-impact">↳ wpływ na plan: z dosyłem ruszy ${escText(withTxt)} · ${escText(without)}</div>`;
}

function planRowLane(row) {
  const queue = String((row && row.queue) || "");
  const kind = String((row && row.kind) || "");
  if (queue === "lf_buildings" || queue === "lf_research" || kind === "lf_building" || kind === "lf_research") {
    return "lf";
  }
  const what = String((row && (row.what || row.gap_reason)) || "").toLowerCase();
  const planet = Object.values((store.api.account && store.api.account.planets) || {}).find(
    (p) => String(p.id) === String(planetsObjectsSelectedId)
  );
  const names = []
    .concat((planet && planet.lf_building_rows) || [])
    .concat((planet && planet.lf_tech_rows) || [])
    .map((item) => String((item && item.name) || "").toLowerCase())
    .filter(Boolean);
  if (what && names.some((name) => what.includes(name))) return "lf";
  return "eco";
}

function currentPlanLane() {
  if (String(planetsSelectedId) === "__all__") return "";
  if (planetsObjectsMoonId) return "";
  if (planetSubtab === "lf") return "lf";
  if (planetSubtab === "build") return "eco";
  return "";
}

function filterPlanRows(rows, lane) {
  const list = Array.isArray(rows) ? rows : [];
  if (!lane) return list;
  return list.filter((row) => planRowLane(row) === lane);
}

function renderPlanListFromApi(plan) {
  const box = document.getElementById("planet-build-plan");
  if (!box || !plan) return false;
  const lane = currentPlanLane();
  const rows = filterPlanRows(Array.isArray(plan.rows) ? plan.rows : [], lane);
  const sum = plan.summary || {};
  const sig = JSON.stringify({
    lane,
    n: rows.length,
    flying: sum.flying,
    planned: sum.planned,
    until: sum.plan_until,
    rows: rows.map((r) => [r.kind, r.state, r.what, r.start_at, r.end_at, (r.dispatch || {}).status, r.queue]),
  });
  if (sig === planetsPlanSig && box.querySelector(".plan-build-list")) return true;
  planetsPlanSig = sig;
  const prev = box.querySelector(".plan-build-list");
  const keepScroll = prev ? prev.scrollTop : 0;
  const until = Number(sum.plan_until);
  const badges =
    `<div class="plan-summary">` +
    `<span>dosyły lecą: ${Number(sum.flying) || 0}</span>` +
    `<span>planowane: ${Number(sum.planned) || 0}</span>` +
    `<span>przerwy łącznie: ${escText(dur(Number(sum.gaps_s) || 0))}</span>` +
    `<span>plan do: ${Number.isFinite(until) && until > 0 ? escText(clock(until)) : "—"}</span>` +
    `</div>`;
  const body = rows
    .map((row, idx) => {
      const kind = String(row.kind || "");
      const start = Number(row.start_at);
      const end = Number(row.end_at);
      const startTxt = Number.isFinite(start) && start > 0 ? clock(start) : "—";
      const endTxt = Number.isFinite(end) && end > 0 ? clock(end) : "—";
      let what = escText(row.what || "");
      if (kind === "plan") {
        const src = row.source === "dispatch" ? "z dosyłu" : "z własnych";
        what +=
          ` <span class="plan-cost">${escText(planCostShort(row.cost))}</span>` +
          ` <span class="plan-src">${escText(src)}</span>`;
      }
      if ((kind === "dispatch" || kind === "merged") && row.dispatch) {
        what = dispatchRowBodyHtml(row.dispatch, row.what);
      }
      if (kind === "gap") what = escText(row.gap_reason || row.what || "przerwa");
      if (kind === "skip") what = escText((row.what || "") + " — " + (row.remain_why || row.why || "ponad sufitem zwrotu"));
      const progress =
        kind === "running" && row.progress != null
          ? `<div class="plan-progress"><i style="width:${Math.round(Number(row.progress) * 100)}%"></i></div>`
          : "";
      const impact = kind === "dispatch" || kind === "merged" ? planImpactHtml(row.impact) : "";
      return (
        `<div class="plan-row kind-${escText(kind)}" data-plan-idx="${idx}" data-remain-kind="${escText(
          row.remain_kind || ""
        )}" data-start="${Number.isFinite(start) ? start : ""}" data-end="${Number.isFinite(end) ? end : ""}">` +
        `<div class="plan-line">` +
        `<span class="pl-state">${escText(row.state || "")}</span>` +
        `<span class="pl-what">${what}</span>` +
        `<span class="pl-start">${escText(startTxt)}</span>` +
        `<span class="pl-end">${escText(endTxt)}</span>` +
        `<span class="pl-rem">${escText(planRemainText(row))}</span>` +
        `</div>${progress}${impact}</div>`
      );
    })
    .join("");
  const title = lane === "lf" ? "Plan FŻ" : lane === "eco" ? "Plan budowy eko" : "Plan budów";
  box.innerHTML =
    `<h4>${title}</h4>` +
    badges +
    `<div class="plan-build-list">` +
    `<div class="plan-head"><span>Stan</span><span>Co</span><span>Start</span><span>Koniec</span><span>Za ile / czas</span></div>` +
    (body || '<p class="hint">Brak zaplanowanych budów</p>') +
    `</div>`;
  const list = box.querySelector(".plan-build-list");
  if (list && keepScroll > 0) list.scrollTop = keepScroll;
  return true;
}

function renderBuildPlanList(orders, stop, series) {
  const box = document.getElementById("planet-build-plan");
  if (!box) return;
  const plan = (series && series.plan_list) || null;
  if (series && series.plan_computing) {
    box.innerHTML = '<p class="hint">plan się liczy…</p>';
    return;
  }
  if (plan && Array.isArray(plan.rows)) {
    renderPlanListFromApi(plan);
    return;
  }
  box.innerHTML = '<p class="hint">plan się liczy…</p>';
}

function renderLaneOption({ title, color, orders, xMin, xMax, zoomWin }) {
  const list = (orders || []).filter((order) => orderFitsChart(order, xMin));
  const data = list.map((order, i) => ({
    value: [Number(order.start_at) * 1000, Number(order.complete_at) * 1000, 0.5, i],
    order,
    orders: [order],
  }));
  const edgeData = edgeMarkerData(orders, xMin, xMax, 0.5);
  return {
    animation: false,
    backgroundColor: "transparent",
    grid: { left: 64, right: 28, top: 18, bottom: 6 },
    title: {
      text: title,
      left: 68,
      top: 0,
      textStyle: { color: color, fontSize: 11, fontWeight: 600 },
    },
    // Tooltip wspólny (HTML w stack) — echarts tip wyłączony, żeby nie skakał.
    tooltip: { show: false },
    // Zoom/pan: sync z wykresem surowców (minimapka + kółko) — wspólne okno X.
    dataZoom: sharedDataZoom(zoomWin, { slider: false }),
    xAxis: {
      type: "time",
      min: xMin,
      max: xMax,
      axisLabel: { show: false },
      splitLine: { show: false },
      axisLine: { lineStyle: { color: "#2a3548" } },
      axisTick: { show: false },
    },
    yAxis: { type: "value", min: 0, max: 1, show: false },
    series: [
      {
        name: title,
        type: "custom",
        renderItem(params, api) {
          const start = api.coord([api.value(0), 0.5]);
          const end = api.coord([api.value(1), 0.5]);
          const size = api.size([0, 1]);
          const h = Math.max(14, size[1] * 0.5);
          const w = Math.max(3, Math.min(end[0] - start[0], 8000));
          // order z data item — soft update nie podmienia renderItem / zamknięcia list
          const raw = params.data || {};
          const order = raw.order || list[api.value(3)] || {};
          const tag = shortBuildTag(order);
          const kids = [
            {
              type: "rect",
              shape: { x: start[0], y: start[1] - h / 2, width: w, height: h, r: 3 },
              style: { fill: color, opacity: 0.88 },
            },
          ];
          if (w > 28) {
            kids.push({
              type: "text",
              style: {
                text: tag,
                x: start[0] + 5,
                y: start[1],
                fill: "#0a0e16",
                font: "10px sans-serif",
                textVerticalAlign: "middle",
              },
            });
          }
          return { type: "group", children: kids };
        },
        encode: { x: [0, 1], y: 2 },
        data,
        // clip:false — długie paski nie giną na brzegu przy zoomie / sync torów.
        clip: false,
        markLine: { silent: true, symbol: "none", data: [] },
        markArea: { silent: true, data: [] },
      },
      {
        name: `${title} poza oknem`,
        type: "scatter",
        symbol: "triangle",
        symbolSize: 12,
        symbolRotate: 90,
        data: edgeData,
        itemStyle: { color: color },
        label: {
          show: true,
          formatter(params) {
            return (params.data && params.data.label) || "";
          },
          position: "left",
          color: "#d7deea",
          fontSize: 10,
          offset: [0, 0],
        },
        labelLayout(params) {
          const off = params && params.data && params.data.labelOffset;
          return off ? { dy: off[1] } : {};
        },
        clip: false,
        z: 8,
      },
    ],
  };
}

function bindLaneHover(chart) {
  if (!chart || chart.__laneHoverBound) return;
  chart.__laneHoverBound = true;
  chart.on("mouseover", (params) => {
    if (params && params.data && params.data.orders) showBuildChartTip(params.data.orders);
  });
  chart.on("mouseout", () => clearBuildHighlight());
  chart.on("globalout", () => clearBuildHighlight());
}

function renderPlanetTimelineChart(series, opts = {}) {
  const laneBuildEl = document.getElementById("planet-lane-buildings");
  const laneShipEl = document.getElementById("planet-lane-ships");
  const laneLfEl = document.getElementById("planet-lane-lf");
  const soft = !!opts.soft && !!planetsChart;
  const el = document.getElementById("planet-timeline-chart");
  if (!el || typeof echarts === "undefined") return;
  if (!soft) disposePlanetsChart();
  else rememberPlanetsChartZoom();
  if (!series || !Array.isArray(series.points) || !series.points.length) {
    if (!soft) {
      disposePlanetsChart();
      el.innerHTML = '<p class="fleets-empty" style="padding:1rem">Brak punktów osi</p>';
    }
    return;
  }
  const points = densifyTimelinePoints(clipTimelinePoints(series.points, series.from));
  planetsResourcePoints = points;
  const metal = points.map((p) => [p.t * 1000, p.metal]);
  const crystal = points.map((p) => [p.t * 1000, p.crystal]);
  const deuterium = points.map((p) => [p.t * 1000, p.deuterium]);

  const ecoOrders = buildOrdersForChart(series);
  const lfOrders = lfOrdersForChart(series).concat(lfResearchOrdersForChart(series));
  const orders = mergedPlanOrders(series);
  const buildingOrders = ecoOrders
    .filter((o) => orderKind(o) === "building")
    .concat(researchOrdersForChart(series));
  const shipOrders = ecoOrders.filter((o) => orderKind(o) === "ship");
  let { xMin, xMax } = timelineAxisRange(series, points);
  let softExpandX = false;
  // Soft: trzymaj zakres X (etykiety nie migają). Rozszerz / skróć gdy plan się zmieni.
  if (soft && planetsSoftXRange && planetsSoftXRange.xMax > planetsSoftXRange.xMin) {
    if (xMax > planetsSoftXRange.xMax + 120000) {
      planetsSoftXRange = { xMin: planetsSoftXRange.xMin, xMax };
      softExpandX = true;
    } else if (xMax < planetsSoftXRange.xMax - 120000) {
      planetsSoftXRange = { xMin: planetsSoftXRange.xMin, xMax };
      softExpandX = true;
    }
    xMin = planetsSoftXRange.xMin;
    xMax = planetsSoftXRange.xMax;
  } else {
    planetsSoftXRange = { xMin, xMax };
  }
  const chartOrders = orders.filter((order) => orderFitsChart(order, xMin));
  const dataEndMs = Math.max(
    xMin,
    ...points.map((p) => Number(p.t) * 1000),
    ...chartOrders.map((o) => Number(o.complete_at) * 1000)
  );
  const zoomWin = timelineZoomWindow(xMin, xMax, dataEndMs);
  let yAxisMax = resourceYMaxForWindow(points, zoomWin.startValue, zoomWin.endValue);
  if (soft && planetsSoftYMax > 0) {
    const ratio = yAxisMax / planetsSoftYMax;
    // drobne wahania Y → zostaw; skok >25% → przyjmij nowy max
    if (ratio > 0.75 && ratio < 1.25) yAxisMax = planetsSoftYMax;
    else planetsSoftYMax = yAxisMax;
  } else {
    planetsSoftYMax = yAxisMax;
  }
  // Schodki mag. z cap_* (skok przy complete magazynu w symulacji).
  const capMetalData = capStepData(points, "cap_metal");
  const capCrystalData = capStepData(points, "cap_crystal");
  const capDeutData = capStepData(points, "cap_deuterium");
  const capSig = capsSignature(points);

  const resourceOption = {
    animation: false,
    backgroundColor: "transparent",
    legend: {
      data: ["Metal", "Kryształ", "Deuter"],
      selectedMode: true,
      selected: { ...planetsLegendSelected },
      selector: false,
      textStyle: { color: "#a8b0c0", fontSize: 11 },
      inactiveColor: "#3a4258",
      itemWidth: 18,
      itemHeight: 10,
      top: 4,
      left: 8,
      tooltip: {
        show: true,
        formatter: () => "Kliknij — pokaż / ukryj na osi",
      },
    },
    toolbox: {
      right: 10,
      top: 2,
      iconStyle: { borderColor: "#a8b0c0" },
      emphasis: { iconStyle: { borderColor: "#e8eaf0" } },
      feature: {
        dataZoom: {
          yAxisIndex: "none",
          title: { zoom: "Zaznacz zakres", back: "Cofnij zoom" },
        },
        restore: { title: "Cały zakres (max 2 dni)" },
      },
    },
    grid: { left: 64, right: 28, top: 40, bottom: 44 },
    tooltip: {
      // showContent:false = jeden wspólny tip w stack, bez skakania echarts.
      trigger: "axis",
      showContent: false,
      axisPointer: { type: "line", snap: true },
      formatter(params) {
        if (!params || !params.length) {
          clearBuildHighlight();
          return "";
        }
        const tMs = Number(params[0].axisValue);
        let nearest = null;
        let nearestDt = 90;
        for (const order of orders) {
          const dt = Math.abs(Number(order.start_at) * 1000 - tMs) / 1000;
          if (dt < nearestDt) {
            nearest = order;
            nearestDt = dt;
          }
        }
        if (nearest && nearestDt <= 90) {
          const sameSec = orders.filter(
            (o) => Math.abs(Number(o.start_at) - Number(nearest.start_at)) <= 1
          );
          setBuildHighlight(sameSec);
          showUnifiedTimelineTip(buildTooltipHtml(sameSec), tipTimeForOrders(sameSec));
          return "";
        }
        // Surowce w tym samym miejscu tipu (bez budów w pobliżu).
        const emptyArea = { silent: true, data: [] };
        const emptyLine = { silent: true, symbol: "none", data: [] };
        if (planetsChart) {
          planetsChart.setOption(
            { series: [{ markArea: emptyArea, markLine: emptyLine }, { markArea: emptyArea }] },
            { lazyUpdate: true }
          );
        }
        if (planetsLaneBuildings) {
          planetsLaneBuildings.setOption(
            { series: [{ markArea: emptyArea, markLine: emptyLine }] },
            { lazyUpdate: true }
          );
        }
        if (planetsLaneShips) {
          planetsLaneShips.setOption(
            { series: [{ markArea: emptyArea, markLine: emptyLine }] },
            { lazyUpdate: true }
          );
        }
        if (planetsLaneLf) {
          planetsLaneLf.setOption(
            { series: [{ markArea: emptyArea, markLine: emptyLine }] },
            { lazyUpdate: true }
          );
        }
        const clock = new Date(tMs).toLocaleString("pl-PL", {
          day: "2-digit",
          month: "2-digit",
          hour: "2-digit",
          minute: "2-digit",
          second: "2-digit",
        });
        const byName = new Map();
        for (const item of params) {
          const sn = String(item.seriesName || "");
          if (sn.startsWith("mag.") || sn === "Dolot dosyłu" || sn === "Start kroku" || sn === "Poza oknem") continue;
          const row = byName.get(item.seriesName) || [];
          row.push(item);
          byName.set(item.seriesName, row);
        }
        const idx = params[params.length - 1].dataIndex;
        const point = points[idx] || points[params[0].dataIndex] || {};
        let html = `<div><b>${clock}</b></div>`;
        for (const [name, row] of byName) {
          const first = row[0];
          const last = row[row.length - 1];
          const a = first.data[1];
          const b = last.data[1];
          const marker = last.marker || first.marker;
          if (row.length > 1 && a !== b) {
            html += `<div>${marker}${name}: <b>${fmtNum(a)}</b> → <b>${fmtNum(b)}</b></div>`;
          } else {
            html += `<div>${marker}${name}: <b>${fmtNum(b)}</b></div>`;
          }
        }
        html +=
          `<div class="muted" style="margin-top:4px">prod./h: ` +
          `${fmtNum(point.rate_metal)} / ${fmtNum(point.rate_crystal)} / ${fmtNum(point.rate_deuterium)}</div>`;
        if (point.cap_metal != null) {
          html +=
            `<div class="muted">magazyn: ` +
            `${fmtNum(point.cap_metal)} / ${fmtNum(point.cap_crystal)} / ${fmtNum(point.cap_deuterium)}</div>`;
        }
        showUnifiedTimelineTip(html, tMs / 1000);
        return "";
      },
    },
    dataZoom: sharedDataZoom(zoomWin, { slider: true }),
    xAxis: {
      type: "time",
      min: xMin,
      max: xMax,
      axisLabel: {
        color: "#7a8498",
        fontSize: 10,
        formatter(value) {
          const at = warsawParts(Number(value) / 1000);
          return pad2(at.day) + "." + pad2(at.month) + "\n" + pad2(at.hour) + ":" + pad2(at.minute);
        },
      },
      splitLine: { show: false },
      axisLine: { lineStyle: { color: "#2a3548" } },
    },
    yAxis: {
      type: "value",
      min: 0,
      max: yAxisMax,
      scale: false,
      axisLabel: {
        color: "#7a8498",
        fontSize: 10,
        formatter(v) {
          if (v >= 1e6) return (v / 1e6).toFixed(1) + "M";
          if (v >= 1e3) return (v / 1e3).toFixed(0) + "k";
          return String(v);
        },
      },
      splitLine: { show: false },
      axisLine: { show: false },
    },
    series: [
      {
        name: "Metal",
        type: "line",
        showSymbol: false,
        data: metal,
        lineStyle: { color: "#c9a35a", width: 2 },
        itemStyle: { color: "#c9a35a" },
        markLine: {
          symbol: "none",
          silent: true,
          data: [{ xAxis: Date.now(), label: { formatter: "teraz", color: "#e8eaf0", fontSize: 10 } }],
          lineStyle: { color: "#e8eaf0", type: "solid", width: 1 },
        },
        markArea: { silent: true, data: [] },
      },
      {
        name: "Kryształ",
        type: "line",
        showSymbol: false,
        data: crystal,
        lineStyle: { color: "#5aa6d6", width: 2 },
        itemStyle: { color: "#5aa6d6" },
        markLine: { symbol: "none", silent: true, data: [] },
        markArea: { silent: true, data: [] },
      },
      {
        name: "Deuter",
        type: "line",
        showSymbol: false,
        data: deuterium,
        lineStyle: { color: "#5dca8f", width: 2 },
        itemStyle: { color: "#5dca8f" },
        markLine: { symbol: "none", silent: true, data: [] },
      },
      capStepSeries("mag. M", "#c9a35a", capMetalData),
      capStepSeries("mag. K", "#5aa6d6", capCrystalData),
      capStepSeries("mag. D", "#5dca8f", capDeutData),
      {
        name: "Dolot dosyłu",
        type: "scatter",
        symbol: "triangle",
        symbolSize: 10,
        data: planDispatchMarks(series),
        itemStyle: { color: "#2fe0b4" },
        label: { show: false },
        z: 8,
      },
      {
        name: "Start kroku",
        type: "scatter",
        symbol: "triangle",
        symbolRotate: 180,
        symbolSize: 10,
        data: planStartMarks(series),
        itemStyle: { color: "#8aa0b8" },
        label: { show: false },
        z: 8,
      },
      {
        name: "Poza oknem",
        type: "scatter",
        symbol: "triangle",
        symbolSize: 11,
        symbolRotate: 90,
        data: edgeMarkerData(orders, xMin, xMax, 0),
        itemStyle: { color: "#e8c36a" },
        label: { show: false },
        labelLayout(params) {
          const off = params && params.data && params.data.labelOffset;
          return off ? { dy: off[1] } : {};
        },
        clip: false,
        z: 9,
      },
    ],
  };

  const laneBuildOpt = renderLaneOption({
    title: "Budynki",
    color: BUILD_KIND_STYLE.building.marker,
    orders: buildingOrders,
    xMin,
    xMax,
    zoomWin,
  });
  const laneShipOpt = renderLaneOption({
    title: "Stocznia",
    color: BUILD_KIND_STYLE.ship.marker,
    orders: shipOrders,
    xMin,
    xMax,
    zoomWin,
  });
  const laneLfOpt = renderLaneOption({
    title: "Formy Życia",
    color: BUILD_KIND_STYLE.lf.marker,
    orders: lfOrders,
    xMin,
    xMax,
    zoomWin,
  });

  if (soft) {
    // Tylko dane serii — bez xAxis / replaceMerge / przebudowy opcji (to migało etykiety i linie).
    planetsSoftUpdating = true;
    const tipKeep = planetsTipLock;
    try {
      // Surowce zawsze; mag. tylko gdy schodki cap się zmieniły (bez mrugania co 1 s).
      const seriesPatch = [
        { data: metal },
        { data: crystal },
        { data: deuterium },
      ];
      if (capSig !== planetsCapSig) {
        planetsCapSig = capSig;
        seriesPatch.push(
          { data: capMetalData },
          { data: capCrystalData },
          { data: capDeutData }
        );
      }
      const patch = { series: seriesPatch };
      // Dryf 1 s / expand: trzymaj xAxis w sync z przesuniętymi punktami.
      if (softExpandX || opts.drift) patch.xAxis = { min: xMin, max: xMax };
      const yOpt = planetsChart.getOption().yAxis;
      const prevY = Array.isArray(yOpt) ? Number((yOpt[0] || {}).max) : Number((yOpt || {}).max);
      if (!(prevY > 0) || Math.abs(prevY - yAxisMax) / prevY > 0.2) {
        patch.yAxis = { min: 0, max: yAxisMax, scale: false };
      }
      // Podczas przeciągania suwaka nie ruszamy xAxis/dataZoom — to dawało „toczenie się w smole”.
      if (planetsZoomBusy) {
        planetsChart.setOption({ series: seriesPatch }, { lazyUpdate: true, silent: true });
      } else {
        planetsChart.setOption(patch, { lazyUpdate: true, silent: true });
        const needX = softExpandX || !!opts.drift;
        const lanePatch = needX
          ? {
              xAxis: { min: xMin, max: xMax },
              series: [{ data: laneBuildOpt.series[0].data }, { data: laneBuildOpt.series[1].data }],
            }
          : { series: [{ data: laneBuildOpt.series[0].data }, { data: laneBuildOpt.series[1].data }] };
        if (planetsLaneBuildings) {
          planetsLaneBuildings.setOption(lanePatch, { lazyUpdate: true, silent: true });
        }
        if (planetsLaneShips) {
          planetsLaneShips.setOption(
            needX
              ? {
                  xAxis: { min: xMin, max: xMax },
                  series: [{ data: laneShipOpt.series[0].data }, { data: laneShipOpt.series[1].data }],
                }
              : { series: [{ data: laneShipOpt.series[0].data }, { data: laneShipOpt.series[1].data }] },
            { lazyUpdate: true, silent: true }
          );
        }
        if (planetsLaneLf) {
          planetsLaneLf.setOption(
            needX
              ? {
                  xAxis: { min: xMin, max: xMax },
                  series: [{ data: laneLfOpt.series[0].data }, { data: laneLfOpt.series[1].data }],
                }
              : { series: [{ data: laneLfOpt.series[0].data }, { data: laneLfOpt.series[1].data }] },
            { lazyUpdate: true, silent: true }
          );
        }
        if (needX && planetsChartZoom) {
          applyTimelineZoomWindow(planetsChartZoom.startValue, planetsChartZoom.endValue);
        }
      }
      if (!opts.skipPlanList) renderBuildPlanList(orders, series && series.stop, series);
    } finally {
      planetsSoftUpdating = false;
    }
    if (tipKeep && tipKeep.length) showBuildChartTip(tipKeep);
    return;
  }

  if (!laneBuildEl || !laneShipEl || !laneLfEl) {
    planetsChart = echarts.init(el, null, { renderer: "canvas" });
    planetsChart.setOption(resourceOption);
    planetsCapSig = capSig;
    planetsChart.on("datazoom", () => onTimelineDataZoom(planetsChart));
    renderBuildPlanList(orders, series && series.stop, series);
    const fold = document.querySelector(".planet-axis-fold");
    if (fold && !fold.dataset.bound) {
      fold.dataset.bound = "1";
      fold.addEventListener("toggle", () => {
        if (fold.open && planetsChart) planetsChart.resize();
      });
    }
    requestAnimationFrame(() => {
      if (planetsChart) planetsChart.resize();
    });
    return;
  }

  planetsChart = echarts.init(el, null, { renderer: "canvas" });
  planetsLaneBuildings = echarts.init(laneBuildEl, null, { renderer: "canvas" });
  planetsLaneShips = echarts.init(laneShipEl, null, { renderer: "canvas" });
  planetsLaneLf = echarts.init(laneLfEl, null, { renderer: "canvas" });
  // connect = wspólny axisPointer; okno czasu synchronizujemy ręcznie (datazoom).
  planetsChart.group = TIMELINE_GROUP;
  planetsLaneBuildings.group = TIMELINE_GROUP;
  planetsLaneShips.group = TIMELINE_GROUP;
  planetsLaneLf.group = TIMELINE_GROUP;
  echarts.connect(TIMELINE_GROUP);

  planetsChart.setOption(resourceOption);
  planetsLaneBuildings.setOption(laneBuildOpt);
  planetsLaneShips.setOption(laneShipOpt);
  planetsLaneLf.setOption(laneLfOpt);
  planetsCapSig = capSig;
  applyTimelineZoomWindow(zoomWin.startValue, zoomWin.endValue);

  // Tylko główny wykres (ze suwakiem) — sync torów jest jednokierunkowy.
  planetsChart.on("datazoom", () => onTimelineDataZoom(planetsChart));
  planetsChart.on("legendselectchanged", (ev) => {
    if (!ev || !ev.selected) return;
    planetsLegendSelected = {
      Metal: ev.selected.Metal !== false,
      Kryształ: ev.selected.Kryształ !== false,
      Deuter: ev.selected.Deuter !== false,
    };
  });
  planetsChart.on("globalout", () => clearBuildHighlight());
  bindLaneHover(planetsLaneBuildings);
  bindLaneHover(planetsLaneShips);
  bindLaneHover(planetsLaneLf);

  renderBuildPlanList(orders, series && series.stop);
  requestAnimationFrame(() => {
    if (planetsChart) planetsChart.resize();
    if (planetsLaneBuildings) planetsLaneBuildings.resize();
    if (planetsLaneShips) planetsLaneShips.resize();
    if (planetsLaneLf) planetsLaneLf.resize();
  });
}

function chartsLfSwitchHtml() {
  return (
    `<label class="planet-build-switch planet-lf-switch" title="Włącz / wyłącz plan Form Życia na osi">` +
    `<input type="checkbox" data-charts-lf${chartsIncludeLf ? " checked" : ""} />` +
    `FŻ` +
    `</label>`
  );
}

function planetDetailHtml(planet, isGlobal) {
  if (isGlobal) {
    const series = timelineSeriesPayload("__all__");
    const hourly = (series && series.hourly) || {};
    const effective = (series && series.effective) || {};
    const note =
      "Zoom: kółko / pasek dołu / ikona u góry. Suma planet — pełna dokłada 0/h; piki = floty.";
    return (
      `<article class="planet-detail">` +
      `<h3 class="planet-detail-head"><span>Razem <span class="muted">wszystkie planety</span></span>` +
      chartsLfSwitchHtml() +
      `</h3>` +
      `<dl class="planet-facts">` +
      `<div data-fact="rate-actual"><dt>Prod./h (aktualna)</dt><dd>${escText(prodLine(effective, hourly))}</dd></div>` +
      `<div data-fact="rate-potential"><dt>Potencjał /h</dt><dd>${fmtNum(hourly.metal)} / ${fmtNum(hourly.crystal)} / ${fmtNum(hourly.deuterium)}</dd></div>` +
      cost6hFactHtml(allPlanetsCost6hPack()) +
      `</dl>` +
      timelineStackHtml(note) +
      `</article>`
    );
  }
  if (!planet) return '<p class="fleets-empty">Wybierz planetę</p>';
  const coords = [planet.galaxy, planet.system, planet.position].join(":");
  const note = "Lista planu u góry. Oś surowców zwinięta pod spodem. Zoom: kółko / pasek dołu.";
  return (
    `<article class="planet-detail">` +
    `<h3 class="planet-detail-head">` +
    `<span>${escText(planet.name || "?")} <span class="muted">[${escText(coords)}]</span>${
      planet.mines_max ? ' <span class="mines-max-chip">kopalnie MAX</span>' : ""
    }</span>` +
    chartsLfSwitchHtml() +
    `</h3>` +
    timelineStackHtml(note) +
    `</article>`
  );
}

function timelineStackHtml(note) {
  return (
    `<div class="planet-timeline-wrap">` +
    `<div id="planet-build-plan" class="planet-build-plan"></div>` +
    `<details class="planet-axis-fold">` +
    `<summary>▸ Oś surowców w czasie</summary>` +
    `<div class="planet-timeline-stack">` +
    `<div id="planet-timeline-tip" class="planet-timeline-tip" hidden></div>` +
    `<div id="planet-timeline-chart" class="planet-timeline-chart"></div>` +
    `</div>` +
    `</details>` +
    `<p class="hint planet-timeline-note">${escText(note)}</p>` +
    `</div>`
  );
}

function planetsNavHtml(planets, isGlobal) {
  // Jedna planeta → bez „Razem” (suma = ta sama oś).
  const navAll =
    planets.length > 1
      ? '<button type="button" class="planets-nav-item' +
        (isGlobal ? " is-active" : "") +
        '" data-planets-id="__all__"><span class="planets-nav-name">Razem</span>' +
        '<span class="planets-nav-coords">suma planet</span></button>'
      : "";
  const nav = planets
    .map((p) => {
      const on = String(p.id) === String(planetsSelectedId);
      const coords = p.galaxy + ":" + p.system + ":" + p.position;
      const paused = !planetBuildOn(p.id);
      return (
        '<button type="button" class="planets-nav-item' +
        (on ? " is-active" : "") +
        (paused ? " is-paused" : "") +
        '" data-planets-id="' +
        escText(p.id) +
        '"><span class="planets-nav-name">' +
        escText(p.name) +
        '</span><span class="planets-nav-coords">' +
        escText(coords) +
        "</span>" +
        (paused ? '<span class="planets-nav-off">stop</span>' : "") +
        "</button>"
      );
    })
    .join("");
  return navAll + nav;
}

/** Odświeżenie bez skoku scrolla i bez niszczenia wykresu (ten sam DOM osi). */
function softPatchPlanetsMenu(planets, selected, isGlobal) {
  const body = document.getElementById("planets-body");
  const layout = body && body.querySelector(".planets-layout");
  const detail = layout && layout.querySelector(".planets-detail");
  const aside = layout && layout.querySelector(".planets-nav");
  const article = detail && detail.querySelector(".planet-detail");
  const liveWrap = article && article.querySelector(".planet-timeline-wrap");
  if (!layout || !detail || !aside || !article || !liveWrap || !planetsChart) return false;
  if (!document.getElementById("planet-timeline-chart")) return false;
  if (!document.getElementById("planet-build-plan")) {
    return false;
  }

  // Nie podmieniaj całego article co 1 s — canvas/osie wtedy migają.
  const navScroll = aside.scrollTop;
  const navHtml = planetsNavHtml(planets, isGlobal);
  if (aside.dataset.navSig !== navHtml) {
    aside.innerHTML = navHtml;
    aside.dataset.navSig = navHtml;
    aside.scrollTop = navScroll;
  }

  const series = timelineSeriesPayload(isGlobal ? "__all__" : planetsSelectedId);
  renderPlanetTimelineChart(series, { soft: true });
  patchLivePlanetFacts();
  syncChartsAllBtn(planets.length);
  return true;
}

function syncChartsAllBtn(planetCount) {
  const btn = document.getElementById("charts-all-btn");
  if (!btn) return;
  const n = Number(planetCount) || 0;
  btn.hidden = n < 2;
  btn.classList.toggle("is-active", String(planetsSelectedId) === "__all__");
}

function renderPlanetsMenu(data, opts = {}) {
  const soft = !!opts.soft;
  store.api.account = data || {};
  const body = document.getElementById("planets-body");
  const planets = Object.values(data.planets || {});
  if (!planets.length) {
    disposePlanetsChart();
    planetsRenderedFor = "";
    body.innerHTML = '<p class="fleets-empty">Brak planet — uruchom bota.</p>';
    return;
  }
  if (planets.length === 1) {
    // Solo: zawsze ta planeta, bez widoku „Razem”.
    planetsSelectedId = String(planets[0].id);
  } else {
    if (planetsFollowActive && planetsActiveId) {
      const activeKnown = planets.some(
        (p) => String(p.id) === String(planetsActiveId)
      );
      if (activeKnown) planetsSelectedId = planetsActiveId;
    }
    const known = planets.some((p) => String(p.id) === String(planetsSelectedId));
    if (!planetsSelectedId || (planetsSelectedId !== "__all__" && !known)) {
      // Domyślnie aktywna z gry, nie „Razem”.
      const activeKnown = planets.some(
        (p) => String(p.id) === String(planetsActiveId)
      );
      planetsSelectedId = activeKnown
        ? planetsActiveId
        : String(planets[0].id);
    }
  }
  const isGlobal = String(planetsSelectedId) === "__all__";
  const selected = isGlobal
    ? null
    : planets.find((p) => String(p.id) === String(planetsSelectedId));
  const renderKey = String(planetsSelectedId) + ":" + String(planetSubtab) + ":" + String(planetsObjectsMoonId || "");

  if (
    soft &&
    String(planetsRenderedFor) === renderKey &&
    softPatchPlanetsMenu(planets, selected, isGlobal)
  ) {
    return;
  }

  planetsRenderedFor = renderKey;
  disposePlanetsChart();
  body.innerHTML =
    '<div class="planets-layout"><div class="planets-detail">' +
    planetDetailHtml(selected, isGlobal) +
    '</div><aside class="planets-nav" aria-label="Planety" hidden>' +
    planetsNavHtml(planets, isGlobal) +
    "</aside></div>";
  syncChartsAllBtn(planets.length);
  const series = timelineSeriesPayload(isGlobal ? "__all__" : planetsSelectedId);
  requestAnimationFrame(() => {
    renderPlanetTimelineChart(series);
    resizePlanetsCharts();
  });
}

function mergeScheduleIntoTimeline(timeline, schedule) {
  if (!schedule || !schedule.planets || !timeline || !timeline.planets) return timeline;
  for (const [id, row] of Object.entries(schedule.planets)) {
    if (!row || row.ok === false) continue;
    const orders = Array.isArray(row.orders) ? row.orders : [];
    const lfRows = Array.isArray(row.lf_buildings) ? row.lf_buildings : [];
    const stop = row.stop && row.stop.message ? row.stop : null;
    const hasPoints = Array.isArray(row.points) && row.points.length;
    // Zawsze nadpisuj orders / pasek FŻ / stop — pusta planeta czyści stary cache.
    const base = timeline.planets[id] || {};
    timeline.planets[id] = Object.assign({}, base, row, {
      name: row.name || base.name,
      coords: row.coords || base.coords,
      orders,
      lf_buildings: lfRows,
      buildings: Array.isArray(row.buildings) ? row.buildings : [],
      shipyard: Array.isArray(row.shipyard) ? row.shipyard : [],
      stop,
      points: hasPoints ? row.points : base.points,
      plan_list: row.plan_list || base.plan_list || null,
    });
  }
  if (timeline.global) {
    const allOrders = [];
    const allLf = [];
    for (const prow of Object.values(timeline.planets || {})) {
      const prefix = prow && prow.name ? `${prow.name} · ` : "";
      for (const order of prow.orders || []) {
        allOrders.push({
          ...order,
          label: prefix + (order.label || order.name || ""),
        });
      }
      for (const order of prow.lf_buildings || []) {
        allLf.push({
          ...order,
          kind: "lf_building",
          queue: "lf_buildings",
          label: prefix + (order.label || order.name || ""),
        });
      }
    }
    allOrders.sort((a, b) => Number(a.start_at) - Number(b.start_at));
    allLf.sort((a, b) => Number(a.start_at) - Number(b.start_at));
    timeline.global = Object.assign({}, timeline.global, {
      orders: allOrders,
      lf_buildings: allLf,
    });
  }
  return timeline;
}

async function fetchPlanetsJson(path) {
  // no-store: inaczej Chrome trzyma stary STOP z /schedule po resecie.
  const res = await fetch(path, { cache: "no-store" });
  if (!res.ok) throw new Error("http " + res.status);
  return res.json();
}

async function fetchPlanetsSchedule() {
  try {
    const lf = chartsIncludeLf ? "true" : "false";
    return await fetchPlanetsJson(
      "/api/account/schedule?limit=10&include_lf=" + lf + "&_=" + Date.now()
    );
  } catch (_) {
    return null;
  }
}

async function refreshPlanetsData({ withSchedule = true } = {}) {
  const [account, timeline] = await Promise.all([
    fetchPlanetsJson("/api/account"),
    fetchPlanetsJson("/api/account/timeline"),
  ]);
  store.api.account = account;
  store.api.timeline = timeline;
  syncResearchScanButtons(account);
  syncUniverseScanButtons(account);
  syncLfScanButtons(account);
  if (!withSchedule) {
    // Zachowaj stary plan ROI na osi — goła timeline bez schedule miga STOP/pustką.
    planetsTimeline = mergeScheduleIntoTimeline(timeline, {
      planets: (planetsTimeline && planetsTimeline.planets) || {},
    });
    return;
  }
  // Najpierw schedule, potem atomowo podmiana timeline — soft nie widzi osi bez planu.
  const schedule = await fetchPlanetsSchedule();
  planetsSchedule = schedule || planetsSchedule;
  store.api.schedule = planetsSchedule;
  planetsTimeline = schedule
    ? mergeScheduleIntoTimeline(timeline, schedule)
    : timeline;
  planetsDriftAt = Date.now() / 1000;
  planetsPlanSig = "";
}

/** Przesuń absolutne czasy serii o dt (s) — lokalny dryf bez API. */
function shiftTimelineSeries(series, dt) {
  if (!series || !(dt > 0)) return;
  if (series.from != null) series.from = Number(series.from) + dt;
  for (const p of series.points || []) {
    if (p && p.t != null) p.t = Number(p.t) + dt;
  }
  for (const e of series.events || []) {
    if (e && e.t != null) e.t = Number(e.t) + dt;
  }
  for (const o of series.orders || []) {
    if (!o) continue;
    if (o.start_at != null) o.start_at = Number(o.start_at) + dt;
    if (o.complete_at != null) o.complete_at = Number(o.complete_at) + dt;
    if (o.idle_from != null) o.idle_from = Number(o.idle_from) + dt;
    if (o.idle_to != null) o.idle_to = Number(o.idle_to) + dt;
  }
  for (const o of series.lf_buildings || []) {
    if (!o) continue;
    if (o.start_at != null) o.start_at = Number(o.start_at) + dt;
    if (o.complete_at != null) o.complete_at = Number(o.complete_at) + dt;
  }
}

function driftPlanetsTimeline(dt) {
  if (!planetsTimeline || !(dt > 0)) return;
  if (planetsTimeline.from != null) {
    planetsTimeline.from = Number(planetsTimeline.from) + dt;
  }
  for (const row of Object.values(planetsTimeline.planets || {})) {
    shiftTimelineSeries(row, dt);
  }
  if (planetsTimeline.global) shiftTimelineSeries(planetsTimeline.global, dt);
  const dMs = dt * 1000;
  if (planetsSoftXRange) {
    planetsSoftXRange.xMin += dMs;
    planetsSoftXRange.xMax += dMs;
  }
  if (planetsChartZoom) {
    planetsChartZoom.startValue += dMs;
    planetsChartZoom.endValue += dMs;
  }
}

function clearPlanetsPulls() {
  if (planetsPullSoft) planetsPullSoft();
  if (planetsPullHeavy) planetsPullHeavy();
  planetsPullSoft = null;
  planetsPullHeavy = null;
}

/** 1 s: dryf osi + przyrost kupki w nagłówku (bez API). */
function softDriftPlanetsTick() {
  if (!isPlanetDataTab() || planetsHeavyBusy) return;
  const now = Date.now() / 1000;
  if (!planetsDriftAt) {
    planetsDriftAt = now;
    return;
  }
  const dt = now - planetsDriftAt;
  if (dt < 0.25) return;
  planetsDriftAt = now;

  const isGlobal = String(planetsSelectedId) === "__all__";
  if (!isGlobal && store.api.account) {
    const planet = Object.values(store.api.account.planets || {}).find(
      (p) => String(p.id) === String(planetsSelectedId)
    );
    if (planet) {
      const series = timelineSeriesPayload(planetsSelectedId);
      ensurePlanetsLiveFloat(planet, series);
      // Odśwież tempo (magazyn pełny → 0) przed krokiem.
      if (planetsLiveFloat) {
        const stock = {
          metal: planetsLiveFloat.metal,
          crystal: planetsLiveFloat.crystal,
          deuterium: planetsLiveFloat.deuterium,
        };
        const live = planetLiveRates(planet, series, stock);
        planetsLiveFloat.rates = live.rates;
        planetsLiveFloat.caps = live.caps;
      }
      advancePlanetsLiveFloat(dt);
      if (isChartsTab()) patchLivePlanetFacts();
    }
  }

  if (isChartsTab() && planetsTimeline && planetsChart) {
    if (planetsZoomBusy) {
      // Mysz na suwaku / panie — nie dryfuj okna ani nie setOption dataZoom.
    } else {
      driftPlanetsTimeline(dt);
      const series = timelineSeriesPayload(isGlobal ? "__all__" : planetsSelectedId);
      renderPlanetTimelineChart(series, { soft: true, drift: true, skipPlanList: true });
    }
    patchBuildPlanCountdowns();
  }
  if (isPlanetsTab()) patchPlanetObjectFacts();
}

/** Co kilka s: pełne account + timeline + schedule (atomowo). */
async function heavyRefreshPlanetsTick() {
  if (!isPlanetDataTab() || planetsHeavyBusy) return;
  planetsHeavyBusy = true;
  const epoch = planetsChartsEpoch;
  try {
    await refreshPlanetsData({ withSchedule: true });
    if (epoch !== planetsChartsEpoch) return;
    if (isChartsTab()) {
      planetsPlanSig = "";
      const sid = String(planetsSelectedId) === "__all__" ? "__all__" : planetsSelectedId;
      const series = timelineSeriesPayload(sid);
      const nOrders =
        ((series && series.orders) || []).length + ((series && series.lf_buildings) || []).length;
      const hasStop = !!(series && series.stop && series.stop.message);
      // STOP↔plan: pełny redraw (soft custom czasem zostawia puste tory + stary STOP).
      const flip =
        nOrders !== planetsLastOrderCount || hasStop !== planetsLastHadStop;
      if (flip) {
        rememberPlanetsChartZoom();
        const keepUserZoom = planetsZoomUserSet;
        const keepZoom = planetsChartZoom
          ? { startValue: planetsChartZoom.startValue, endValue: planetsChartZoom.endValue }
          : null;
        planetsLastOrderCount = nOrders;
        planetsLastHadStop = hasStop;
        planetsRenderedFor = "";
        planetsSoftXRange = null;
        disposePlanetsChart();
        renderPlanetsMenu(store.api.account);
        if (keepUserZoom && keepZoom) {
          requestAnimationFrame(() => {
            planetsZoomUserSet = true;
            applyTimelineZoomWindow(keepZoom.startValue, keepZoom.endValue, { immediate: true });
          });
        }
      } else {
        renderPlanetsMenu(store.api.account, { soft: true });
        if (series) renderPlanetTimelineChart(series, { soft: true });
      }
      patchLivePlanetFacts();
    }
    if (isPlanetsTab() && !planetGoalFormBusy()) {
      renderPlanetObjectDetail(planetsObjectsSelectedId);
    }
    if (isResearchTab()) refreshResearchBoard();
  } catch (_) {
  } finally {
    planetsHeavyBusy = false;
  }
}

function startPlanetsPulls() {
  clearPlanetsPulls();
  planetsDriftAt = Date.now() / 1000;
  planetsPullSoft = startSerialPoll(softDriftPlanetsTick, PLANETS_SOFT_MS);
  planetsPullHeavy = startSerialPoll(heavyRefreshPlanetsTick, PLANETS_HEAVY_MS);
}

async function openPlanetsMenu() {
  const body = document.getElementById("planets-body");
  if (body && !body.querySelector(".planets-layout")) {
    body.innerHTML = '<p class="fleets-empty">Ładuję…</p>';
  }
  planetsHeavyBusy = true;
  try {
    // Od razu z planem ROI — bez migania STOP / pustej osi.
    await refreshPlanetsData({ withSchedule: true });
  } catch (_) {
    if (body) body.innerHTML = '<p class="fleets-empty">Brak połączenia</p>';
    planetsHeavyBusy = false;
    return;
  }
  planetsHeavyBusy = false;
  planetsSoftXRange = null;
  planetsSoftYMax = 0;
  planetsPlanSig = "";
  planetsRenderedFor = "";
  planetsLastOrderCount = -1;
  planetsLastHadStop = false;
  renderPlanetsMenu(store.api.account);
  startPlanetsPulls();
}

function closePlanetsMenu() {
  clearPlanetsPulls();
  disposePlanetsChart();
  planetsRenderedFor = "";
  planetsChartZoom = null;
  planetsChartZoomFor = "";
  planetsDriftAt = 0;
  planetsLiveFloat = null;
}

/** Nazwy PL z gry (ID jak w Origin / calc/data). */
const GAME_ITEM_NAMES = {
  1: "Kopalnia metalu",
  2: "Kopalnia kryształu",
  3: "Ekstraktor deuteru",
  4: "Elektrownia słoneczna",
  12: "Elektrownia fuzyjna",
  14: "Fabryka robotów",
  15: "Fabryka nanitów",
  21: "Stocznia",
  22: "Magazyn metalu",
  23: "Magazyn kryształu",
  24: "Zbiornik deuteru",
  31: "Laboratorium badawcze",
  33: "Terraformer",
  34: "Depozyt sojuszniczy",
  36: "Dok kosmiczny",
  41: "Stacja księżycowa",
  42: "Falanga czujników",
  43: "Teleporter",
  44: "Silos rakietowy",
  106: "Technologia szpiegowska",
  108: "Technologia komputerowa",
  109: "Technologia bojowa",
  110: "Technologia ochronna",
  111: "Opancerzenie",
  113: "Technologia energetyczna",
  114: "Technologia nadprzestrzenna",
  115: "Napęd spalinowy",
  117: "Napęd impulsowy",
  118: "Napęd nadprzestrzenny",
  120: "Technologia laserowa",
  121: "Technologia jonowa",
  122: "Technologia plazmowa",
  123: "Międzygalaktyczna sieć badań",
  124: "Astrofizyka",
  199: "Rozwój grawitonów",
  202: "Mały transporter",
  203: "Duży transporter",
  204: "Lekki myśliwiec",
  205: "Ciężki myśliwiec",
  206: "Krążownik",
  207: "Okręt wojenny",
  208: "Statek kolonizacyjny",
  209: "Recykler",
  210: "Sonda szpiegowska",
  211: "Bombowiec",
  212: "Satelita słoneczny",
  213: "Niszczyciel",
  214: "Gwiazda Śmierci",
  215: "Pancernik",
  217: "Pełzacz",
  218: "Rozpruwacz",
  219: "Pionier",
  401: "Wyrzutnia rakiet",
  402: "Lekkie działo laserowe",
  403: "Ciężkie działo laserowe",
  404: "Działo Gaussa",
  405: "Działo jonowe",
  406: "Wyrzutnia plazmy",
  407: "Mała powłoka ochronna",
  408: "Duża powłoka ochronna",
  502: "Przeciwrakieta",
  503: "Rakieta międzyplanetarna",
};

function gameItemName(id) {
  const n = Number(id);
  return GAME_ITEM_NAMES[n] || `#${id}`;
}

const BUILD_GOAL_IDS = [1, 2, 3, 4, 12, 14, 15, 21, 22, 23, 24, 31, 33, 34, 36, 44];
let buildGoalDraft = { planetId: "", itemId: 31, to: "", focus: "" };

function planetGoalFormBusy() {
  const box = document.getElementById("planet-object-detail");
  const el = document.activeElement;
  if (!box || !el || !box.contains(el)) return false;
  return !!(el.closest("[data-build-goal-form]") || el.closest("[data-lf-goal-form]") || el.closest("[data-lf-caps]"));
}

function readBuildGoalDraft(box) {
  const form = box && box.querySelector("[data-build-goal-form]");
  if (!form) return;
  const idEl = form.querySelector("[data-build-goal-id]");
  const toEl = form.querySelector("[data-build-goal-to]");
  const el = document.activeElement;
  const focus = el === toEl ? "to" : el === idEl ? "id" : "";
  buildGoalDraft = {
    planetId: String(form.getAttribute("data-planet-id") || ""),
    itemId: Number(idEl && idEl.value) || 31,
    to: toEl ? String(toEl.value) : "",
    focus,
  };
}

function applyBuildGoalDraft(box, planet) {
  const form = box && box.querySelector("[data-build-goal-form]");
  if (!form || !planet) return;
  if (String(buildGoalDraft.planetId) !== String(planet.id)) {
    buildGoalDraft = { planetId: String(planet.id), itemId: 31, to: "", focus: "" };
  }
  const idEl = form.querySelector("[data-build-goal-id]");
  const toEl = form.querySelector("[data-build-goal-to]");
  const itemId = Number(buildGoalDraft.itemId) || 31;
  if (idEl) idEl.value = String(itemId);
  if (toEl) {
    toEl.value =
      buildGoalDraft.to !== ""
        ? buildGoalDraft.to
        : String(planetBuildingLevel(planet, itemId) + 1);
  }
}

function planetBuildingLevel(planet, itemId) {
  const map = (planet && planet.buildings) || {};
  return Number(map[itemId] != null ? map[itemId] : map[String(itemId)]) || 0;
}

function buildGoalsHtml(planet) {
  const goals = Array.isArray(planet.build_goals) ? planet.build_goals : [];
  const list = goals.length
    ? `<div class="build-goal-list">` +
      goals
        .map((row, i) => {
          const id = Number(row.id);
          const have = planetBuildingLevel(planet, id);
          const name = row.name || gameItemName(id);
          return (
            `<div class="build-goal-row">` +
            `<span>${i + 1}</span>` +
            `<span><b>${escText(name)}</b> ${escText(String(have))} → ${escText(
              String(row.to)
            )}</span>` +
            `<span class="build-goal-acts">` +
            `<button type="button" data-build-goal-move="${i}" data-delta="-1" ${
              i === 0 ? "disabled" : ""
            }>↑</button>` +
            `<button type="button" data-build-goal-move="${i}" data-delta="1" ${
              i === goals.length - 1 ? "disabled" : ""
            }>↓</button>` +
            `<button type="button" class="research-plan-remove" data-build-goal-remove="${i}">×</button>` +
            `</span></div>`
          );
        })
        .join("") +
      `</div>`
    : '<p class="muted object-empty">Brak celów — ROI układa eko.</p>';
  const opts = BUILD_GOAL_IDS.map((id) => {
    const have = planetBuildingLevel(planet, id);
    const sel = id === 31 ? " selected" : "";
    return (
      `<option value="${id}"${sel}>${escText(gameItemName(id))} (teraz ${have})</option>`
    );
  }).join("");
  const defaultTo = planetBuildingLevel(planet, 31) + 1;
  return (
    `<h4>Cele budowy</h4>` +
    `<p class="hint object-section-hint">Kolejność = priorytet. Bot buduje to przed kopalniami, aż dojdzie poziom.</p>` +
    list +
    `<form class="build-goal-form" data-build-goal-form data-planet-id="${escText(
      planet.id
    )}">` +
    `<select data-build-goal-id>${opts}</select>` +
    `<input type="number" min="1" max="60" step="1" data-build-goal-to value="${defaultTo}" />` +
    `<button type="submit">Dodaj</button>` +
    `</form>`
  );
}

function objectLevelRows(map, asLevel) {
  const rows = Object.entries(map || {})
    .filter(([, v]) => Number(v) > 0)
    .sort((a, b) => Number(a[0]) - Number(b[0]));
  if (!rows.length) return '<p class="muted object-empty">brak</p>';
  const grid = rows.length >= 6 ? " is-grid" : "";
  return (
    `<ul class="object-level-list${grid}">` +
    rows
      .map(([id, v]) => {
        const label = asLevel ? "poz." : "szt.";
        return (
          `<li class="object-level-row">` +
          `<span class="object-level-name">${escText(gameItemName(id))}</span>` +
          `<span class="object-level-val" title="${escText(label)}">${escText(
            asLevel ? String(v) : fmtNum(v)
          )}</span>` +
          `</li>`
        );
      })
      .join("") +
    `</ul>`
  );
}

function moonStockTitle(moonId) {
  const stocks = (store.api.account && store.api.account.moon_stocks) ||
    (store.api.account && store.api.account.moon_stocks) ||
    {};
  const row = stocks[String(moonId || "")] || {};
  const ships = row.ships || {};
  const mt = ships["202"] != null ? ships["202"] : ships[202];
  const dt = ships["203"] != null ? ships["203"] : ships[203];
  const bits = [
    `M ${fmtNum(row.metal)}`,
    `K ${fmtNum(row.crystal)}`,
    `D ${fmtNum(row.deuterium)}`,
  ];
  if (mt != null || dt != null) {
    bits.push(`MT ${fmtNum(mt)}`, `DT ${fmtNum(dt)}`);
  }
  return bits.join(" · ");
}

let planetObjectDetailSig = "";
let planetObjectDetailShownId = "";

function capturePlanetDetailScroll() {
  const box = document.getElementById("planet-object-detail");
  const pane = document.getElementById("pane-planets");
  return {
    box: box ? box.scrollTop : 0,
    pane: pane ? pane.scrollTop : 0,
    win: window.scrollY || window.pageYOffset || 0,
  };
}

function restorePlanetDetailScroll(pos) {
  if (!pos) return;
  const box = document.getElementById("planet-object-detail");
  const pane = document.getElementById("pane-planets");
  if (box) box.scrollTop = pos.box;
  if (pane) pane.scrollTop = pos.pane;
  window.scrollTo(0, pos.win);
}

function planetObjectDetailSignature(planet) {
  if (!planet) return "";
  return JSON.stringify({
    id: planet.id,
    name: planet.name,
    galaxy: planet.galaxy,
    system: planet.system,
    position: planet.position,
    resources: planet.resources || {},
    hourly: planet.hourly || planet.production || {},
    effective: planet.effective || {},
    storage: planet.storage || {},
    temperature_max: planet.temperature_max,
    fields_used: planet.fields_used,
    fields_total: planet.fields_total,
    build_queue: planet.build_queue || [],
    frozen_queue: planet.frozen_queue || {},
    build_goals: planet.build_goals || [],
    buildings: planet.buildings || {},
    ships: planet.ships || {},
    research_queue: (store.api.account && store.api.account.research_queue) || [],
    buildOn: planetBuildOn(planet.id),
    lf_race: planet.lf_race || "",
    lf_population: planet.lf_population || 0,
    lf_food: planet.lf_food || 0,
    lf_buildings: planet.lf_buildings || {},
    lf_building_queue: planet.lf_building_queue || [],
    lf_technologies: planet.lf_technologies || {},
    lf_research_queue: planet.lf_research_queue || [],
    lf_scanned_at: planet.lf_scanned_at || 0,
    lf_building_rows: planet.lf_building_rows || [],
    lf_tech_rows: planet.lf_tech_rows || [],
    lf_autobuild: !!planet.lf_autobuild,
    lf_target_housing: planet.lf_target_housing,
    lf_target_lab: planet.lf_target_lab,
    lf_target_t2: planet.lf_target_t2,
    lf_target_tier: planet.lf_target_tier || "",
    lf_caps_override: !!planet.lf_caps_override,
    lf_caps_effective: planet.lf_caps_effective || {},
    lf_auto_research_target: planet.lf_auto_research_target,
    lf_goals: planet.lf_goals || [],
    lf_tier_populations: planet.lf_tier_populations || {},
    lf_artifacts: (store.api.account && store.api.account.lf_artifacts) || 0,
    lf_artifacts_cap: (store.api.account && store.api.account.lf_artifacts_cap) || 0,
    dispatchOn: planetDispatchOn(planet.id),
    ship_queue: planet.ship_queue || [],
    qstat: planetQueueStatuses(planet.id, queueStatusCtx(store.api.account, planetsSchedule, store.api.dispatch)),
    subtab: planetSubtab,
  });
}

function lfHasNoRace(planet) {
  const scanned = Number((planet && planet.lf_scanned_at) || 0) > 0;
  const race = String((planet && planet.lf_race) || "").trim();
  if (!scanned || race) return false;
  const buildings = (planet && planet.lf_buildings) || {};
  const techs = (planet && planet.lf_technologies) || {};
  const buildingRows = (planet && planet.lf_building_rows) || [];
  const techRows = (planet && planet.lf_tech_rows) || [];
  const noBuildings = !Object.keys(buildings).length && !buildingRows.length;
  const noTechs = !Object.keys(techs).length && !techRows.length;
  return noBuildings && noTechs;
}

function lfRaceLabel(planet) {
  const named = String((planet && planet.lf_race_name) || "").trim();
  if (named) return named;
  const race = String((planet && planet.lf_race) || "").trim();
  const map = {
    humans: "Ludzie",
    rocktal: "Rock'talowie",
    mecha: "Mechy",
    kaelesh: "Kaeleshowie",
  };
  if (map[race]) return map[race];
  if (lfHasNoRace(planet)) return "Nie wybrano formy życia";
  return "brak skanu";
}

function lfQueueHtml(rows, emptyText) {
  const list = Array.isArray(rows) ? rows : [];
  if (!list.length) return `<p class="muted object-empty">${escText(emptyText)}</p>`;
  return (
    `<ol class="planet-queue">` +
    list
      .map((row, i) => {
        const name = row.name || "#" + (row.id || "?");
        const to = row.to != null ? " → " + row.to : "";
        return (
          `<li class="planet-queue-slot is-paid"><span class="slot-n">${i + 1}</span>` +
          `<span class="slot-body"><b>${escText(name)}</b>${escText(to)}</span></li>`
        );
      })
      .join("") +
    `</ol>`
  );
}

function lfLevelRows(rows, emptyText) {
  const list = Array.isArray(rows) ? rows.filter((row) => Number(row.level) > 0) : [];
  if (!list.length) return `<p class="muted object-empty">${escText(emptyText)}</p>`;
  const grid = list.length >= 6 ? " is-grid" : "";
  return (
    `<ul class="object-level-list${grid}">` +
    list
      .map((row) => {
        const slot = row.slot != null ? `${row.slot}. ` : "";
        return (
          `<li class="object-level-row">` +
          `<span class="object-level-name">${escText(slot + (row.name || "#" + (row.id || row.tech_id || "?")))}</span>` +
          `<span class="object-level-val" title="poz.">${escText(String(row.level))}</span>` +
          `</li>`
        );
      })
      .join("") +
    `</ul>`
  );
}

function lfTechRaceLabel(race) {
  const map = {
    humans: "Ludzie",
    rocktal: "Rock'talowie",
    mecha: "Mechy",
    kaelesh: "Kaeleshowie",
  };
  return map[String(race || "").trim()] || "";
}

function lfTechRowsHtml(planet, emptyText) {
  const rows = Array.isArray(planet && planet.lf_tech_rows) ? planet.lf_tech_rows : [];
  const selected = rows.filter((row) => {
    const techId = Number((row && (row.tech_id || row.id)) || 0);
    const state = String((row && row.state) || "selected");
    return techId > 0 && state === "selected";
  });
  if (!selected.length) return `<p class="muted object-empty">${escText(emptyText)}</p>`;
  const planetRace = String((planet && planet.lf_race) || "").trim();
  const grid = selected.length >= 6 ? " is-grid" : "";
  return (
    `<ul class="object-level-list${grid}">` +
    selected
      .map((row) => {
        const slot = Number(row.slot || 0);
        const tier = slot > 0 ? Math.ceil(slot / 6) : 0;
        const prefix = slot > 0 ? `T${tier} · ${slot}. ` : "";
        const race = String(row.race || "").trim();
        const foreign = race && planetRace && race !== planetRace;
        const raceBit = foreign
          ? `<span class="object-lf-tech-race">${escText(lfTechRaceLabel(race) || race)}</span>`
          : "";
        const level = row.level != null ? row.level : 0;
        return (
          `<li class="object-level-row">` +
          `<span class="object-level-name">${escText(prefix + (row.name || "#" + (row.tech_id || "?")))}${raceBit}</span>` +
          `<span class="object-level-val" title="poz.">${escText(String(level))}</span>` +
          `</li>`
        );
      })
      .join("") +
    `</ul>`
  );
}

function lfAccountArtifacts() {
  const acc = store.api.account || {};
  const have = Number(acc.lf_artifacts || 0);
  const cap = Number(acc.lf_artifacts_cap || 0) || 3600;
  return `${fmtNum(have)} / ${fmtNum(cap)}`;
}

function lfTierPop(planet, tier) {
  const map = (planet && planet.lf_tier_populations) || {};
  const raw = map[tier] != null ? map[tier] : map[String(tier)];
  return Number(raw || 0);
}

function lfCapsEffective(planet) {
  const caps = (planet && planet.lf_caps_effective) || {};
  if (caps && (caps.housing != null || caps.enabled != null || caps.tier != null)) {
    return {
      housing: Number(caps.housing || 0),
      food: Number(caps.food || 0),
      lab: Number(caps.lab || 0),
      t2: Number(caps.t2 || 0),
      enabled: caps.enabled !== false,
    };
  }
  return { housing: 0, food: 0, lab: 0, t2: 0, enabled: false };
}

function lfCapsLine(planet) {
  const caps = lfCapsEffective(planet);
  if (caps.enabled === false) return "FŻ wyłączone";
  return (
    `Mieszkania ${caps.housing} · Jedzenie ${caps.food} · Lab ${caps.lab} · T2 ${caps.t2}`
  );
}

function lfCapsHtml(planet) {
  const housing = planet.lf_target_housing != null ? planet.lf_target_housing : 50;
  const lab = planet.lf_target_lab != null ? planet.lf_target_lab : 5;
  const t2 = planet.lf_target_t2 != null ? planet.lf_target_t2 : 7;
  const autoR = planet.lf_auto_research_target != null ? planet.lf_auto_research_target : 0;
  const on = !!planet.lf_autobuild;
  const tier = String(planet.lf_target_tier || "");
  const override = !!planet.lf_caps_override;
  const tierOpts = [
    ["", "Ręcznie (stary zapis)"],
    ["off", "Wył."],
    ["start", "Start (Posłańcy)"],
    ["tier1", "Tier 1"],
    ["tier2", "Tier 2"],
  ]
    .filter((row) => row[0] !== "" || !tier)
    .map(
      (row) =>
        `<option value="${escText(row[0])}"${tier === row[0] ? " selected" : ""}>${escText(
          row[1]
        )}</option>`
    )
    .join("");
  return (
    `<div class="object-lf-caps" data-lf-caps data-planet-id="${escText(planet.id)}">` +
    `<label class="object-lf-auto"><input type="checkbox" data-lf-autobuild="${escText(
      planet.id
    )}"${on ? " checked" : ""} /> Autobudowa FŻ</label>` +
    `<div class="object-lf-tier">` +
    `<label>Tier FŻ <select data-lf-tier>${tierOpts}</select></label>` +
    `</div>` +
    `<p class="object-lf-caps-line">${escText(lfCapsLine(planet))}</p>` +
    `<details class="object-lf-override"${override ? " open" : ""}>` +
    `<summary>Nadpisz ręcznie</summary>` +
    `<div class="object-lf-override-body">` +
    `<label><input type="checkbox" data-lf-override${override ? " checked" : ""} /> Nadpisz preset</label>` +
    `<label>Mieszkania <input type="number" min="0" max="99" step="1" data-lf-cap="housing" value="${escText(
      String(housing)
    )}" /></label>` +
    `<label>Labo FŻ <input type="number" min="0" max="99" step="1" data-lf-cap="lab" value="${escText(
      String(lab)
    )}" /></label>` +
    `<label>Konwerter T2 <input type="number" min="0" max="99" step="1" data-lf-cap="t2" value="${escText(
      String(t2)
    )}" /></label>` +
    `</div></details>` +
    `<label>Auto badania FŻ <input type="number" min="0" max="99" step="1" data-lf-cap="research" value="${escText(
      String(autoR)
    )}" /></label>` +
    `</div>`
  );
}

function lfGoalsHtml(planet) {
  const goals = Array.isArray(planet.lf_goals) ? planet.lf_goals : [];
  const list = goals.length
    ? `<div class="build-goal-list">` +
      goals
        .map((row, i) => {
          const name = row.name || (row.kind === "tech" ? `#${row.tech_id}` : `Slot ${row.slot}`);
          return (
            `<div class="build-goal-row">` +
            `<span>${i + 1}</span>` +
            `<span><b>${escText(name)}</b> → ${escText(String(row.to))}</span>` +
            `<span class="build-goal-acts">` +
            `<button type="button" data-lf-goal-move="${i}" data-delta="-1" ${
              i === 0 ? "disabled" : ""
            }>↑</button>` +
            `<button type="button" data-lf-goal-move="${i}" data-delta="1" ${
              i === goals.length - 1 ? "disabled" : ""
            }>↓</button>` +
            `<button type="button" class="research-plan-remove" data-lf-goal-remove="${i}">×</button>` +
            `</span></div>`
          );
        })
        .join("") +
      `</div>`
    : '<p class="muted object-empty">Brak ręcznych celów — automat bazy.</p>';
  const bOpts = [];
  for (let slot = 1; slot <= 12; slot += 1) {
    bOpts.push(`<option value="building:${slot}">Budynek ${String(slot).padStart(2, "0")}</option>`);
  }
  const techs = Array.isArray(planet.lf_tech_rows) ? planet.lf_tech_rows : [];
  const tOpts = techs
    .filter((row) => Number(row.tech_id || 0) > 0)
    .map(
      (row) =>
        `<option value="tech:${Number(row.tech_id)}">${escText(
          row.name || "#" + row.tech_id
        )} (teraz ${Number(row.level || 0)})</option>`
    )
    .join("");
  return (
    `<h4>Cele FŻ</h4>` +
    `<p class="hint object-section-hint">Ręczne cele są przed automatem bazy. Bot nie wybiera nowych technologii.</p>` +
    list +
    `<form class="build-goal-form" data-lf-goal-form data-planet-id="${escText(planet.id)}">` +
    `<select data-lf-goal-id>${bOpts.join("")}${tOpts}</select>` +
    `<input type="number" min="1" max="99" step="1" data-lf-goal-to value="1" />` +
    `<button type="submit">Dodaj</button>` +
    `</form>`
  );
}

function lifeformsSectionHtml(planet) {
  const scanned = Number(planet.lf_scanned_at || 0) > 0;
  const noRace = lfHasNoRace(planet);
  const scanHint = scanned ? "odczyt z gry" : "brak skanu — użyj Skan FŻ";
  const head =
    `<div class="object-lf-section">` +
    `<div class="object-lf-head">` +
    `<h4>Formy Życia</h4>` +
    `<button type="button" class="btn calc-btn planets-sync-btn lf-scan-btn" data-lf-scan="${escText(
      planet.id
    )}" title="W wolnej chwili: odczyt budynków i badań FŻ tej planety">Skan FŻ</button>` +
    `</div>`;
  const arts =
    `<div class="object-kpi" data-kpi="lf-art"><span class="k">Artefakty</span><span class="v">${escText(
      lfAccountArtifacts()
    )}</span><span class="s">konto</span></div>`;
  if (noRace) {
    return (
      head +
      `<p class="hint object-section-hint">${escText(scanHint)}</p>` +
      `<div class="object-kpi-grid object-lf-kpis">${arts}</div>` +
      `<p class="object-lf-none"><span class="pill object-lf-none-pill">Nie wybrano formy życia</span></p>` +
      `</div>`
    );
  }
  return (
    head +
    `<p class="hint object-section-hint">${escText(scanHint)}</p>` +
    `<div class="object-kpi-grid object-lf-kpis">` +
    `<div class="object-kpi" data-kpi="lf-race"><span class="k">Rasa</span><span class="v">${escText(
      lfRaceLabel(planet)
    )}</span><span class="s">forma życia planety</span></div>` +
    arts +
    `<div class="object-kpi" data-kpi="lf-pop"><span class="k">Populacja</span><span class="v">${fmtNum(
      planet.lf_population
    )}</span><span class="s">T1 ${fmtNum(lfTierPop(planet, 1))} · T2 ${fmtNum(
      lfTierPop(planet, 2)
    )} · T3 ${fmtNum(lfTierPop(planet, 3))}</span></div>` +
    `<div class="object-kpi" data-kpi="lf-food"><span class="k">Żywność</span><span class="v">${fmtNum(
      planet.lf_food
    )}</span><span class="s">zapas na planecie</span></div>` +
    `</div>` +
    lfCapsHtml(planet) +
    lfGoalsHtml(planet) +
    `<div class="object-detail-cols object-lf-cols">` +
    `<div class="object-detail-col">` +
    `<h4>Budynki FŻ</h4>` +
    lfQueueHtml(planet.lf_building_queue, "brak budowy FŻ") +
    lfLevelRows(planet.lf_building_rows, "brak budynków FŻ") +
    `</div>` +
    `<div class="object-detail-col">` +
    `<h4>Technologie FŻ</h4>` +
    lfQueueHtml(planet.lf_research_queue, "brak badań FŻ") +
    lfTechRowsHtml(planet, "brak wybranych technologii") +
    `</div>` +
    `</div>` +
    `</div>`
  );
}

function planetPanelView(planet) {
  const id = String((planet && planet.id) || "");
  const cached = ((store.api.account && store.api.account.planet_panel) || {})[id];
  if (cached && typeof cached === "object") return cached;
  return null;
}

function lfMissingText() {
  return "brak danych (skan FŻ)";
}

function planetLfScanned(planet) {
  return Number((planet && planet.lf_scanned_at) || 0) > 0;
}

function lfFoodHousingState(planet) {
  const view = planetPanelView(planet);
  if (view && view.food_housing) return view.food_housing;
  if (!planetLfScanned(planet) || !String((planet && planet.lf_race) || "").trim()) {
    return { missing: true, ok: false, text: lfMissingText() };
  }
  const race = String(planet.lf_race || "");
  const housingId = { humans: 11101, rocktal: 12101, mecha: 13101, kaelesh: 14101 }[race] || 0;
  const foodId = housingId ? housingId + 1 : 0;
  const buildings = planet.lf_buildings || {};
  const housing = Number(buildings[housingId] != null ? buildings[housingId] : buildings[String(housingId)]) || 0;
  const food = Number(buildings[foodId] != null ? buildings[foodId] : buildings[String(foodId)]) || 0;
  const ok = food === housing + 1;
  return {
    missing: false,
    ok,
    food,
    housing,
    text: ok
      ? `Żywność ${food} / Mieszkania ${housing} ✓`
      : `Żywność ${food} / Mieszkania ${housing} — powinno być Żywność = Mieszkania + 1`,
  };
}

function planRowsForPlanet(pid) {
  const series = timelineSeriesPayload(pid);
  return (((series || {}).plan_list || {}).rows) || [];
}

function laneBadgeText(lane, pid, queue) {
  if (Array.isArray(queue) && queue.length) return "W TOKU";
  const rows = filterPlanRows(planRowsForPlanet(pid), lane);
  for (const row of rows) {
    if (String(row.kind || "") === "running" || String(row.state || "") === "W TOKU") return "W TOKU";
  }
  for (const row of rows) {
    const state = String(row.state || "");
    const status = String((row.dispatch || {}).status || "");
    if (state === "CZEKA NA DOSYŁ" || status === "planowany") return "czeka na dosył";
    if (state === "DOSYŁ LECI" || status === "leci") return "leci";
    if (String(row.gap_reason || row.what || "").includes("bez pokrycia")) return "bez pokrycia";
  }
  return "";
}

function badgeClass(text) {
  if (text === "W TOKU") return "is-run";
  if (text === "czeka na dosył") return "is-wait";
  if (text === "leci") return "is-fly";
  if (text === "bez pokrycia") return "is-gap";
  return "";
}

function savePlanetSubtab(id) {
  const next = PLANET_SUBTABS.includes(id) ? id : "overview";
  planetSubtab = next;
  try {
    localStorage.setItem(PLANET_SUBTAB_KEY, next);
  } catch (_) {}
}

function syncPlanetSubtabChrome() {
  const moon = !!planetsObjectsMoonId;
  const all = String(planetsSelectedId) === "__all__";
  const bar = document.getElementById("planet-subtabs");
  if (bar) {
    bar.hidden = moon;
    bar.querySelectorAll("[data-planet-subtab]").forEach((btn) => {
      const id = btn.getAttribute("data-planet-subtab");
      const on = !moon && !all && id === planetSubtab;
      btn.classList.toggle("is-active", on || (moon && id === "overview"));
      btn.setAttribute("aria-selected", on || (moon && id === "overview") ? "true" : "false");
      if (moon && id !== "overview") btn.hidden = true;
      else btn.hidden = false;
    });
  }
  const roiSettings = document.getElementById("planet-roi-settings");
  if (roiSettings) roiSettings.hidden = moon || all || planetSubtab !== "build";
  const plan = document.getElementById("planets-plan-section");
  if (plan) plan.hidden = !(all || (!moon && (planetSubtab === "build" || planetSubtab === "lf")));
  const detail = document.getElementById("planet-object-detail");
  if (detail) detail.hidden = all;
  const title = document.getElementById("planets-title");
  if (title) {
    title.textContent = all ? "Plan budów" : planetSubtab === "lf" ? "Plan FŻ" : "Plan budowy eko";
  }
  const pid = String(planetsObjectsSelectedId || "");
  const planet = Object.values((store.api.account && store.api.account.planets) || {}).find(
    (p) => String(p.id) === pid
  );
  const buildBadge = moon || all ? "" : laneBadgeText("eco", pid, planet && planet.build_queue);
  const lfQueue = planet && Array.isArray(planet.lf_building_queue) ? planet.lf_building_queue : [];
  const lfBadge = moon || all ? "" : laneBadgeText("lf", pid, lfQueue);
  document.querySelectorAll("[data-subtab-badge]").forEach((el) => {
    const key = el.getAttribute("data-subtab-badge");
    let text = "";
    if (key === "build") text = buildBadge;
    if (key === "lf") text = lfBadge;
    if (key === "lf-research") {
      const view = planetPanelView(planet);
      text = view && view.research && view.research.length ? String(view.research.length) : "";
    }
    el.hidden = !text;
    el.textContent = text;
    el.className = "planet-subtab-badge" + (text ? " " + badgeClass(text) : "");
  });
}

function planetOverviewHtml(planet) {
  const coords = [planet.galaxy, planet.system, planet.position].join(":");
  const res = planet.resources || {};
  const hourly = planet.hourly || planet.production || {};
  const effective = planet.effective || {};
  const rate = {
    metal: effective.metal != null ? effective.metal : hourly.metal,
    crystal: effective.crystal != null ? effective.crystal : hourly.crystal,
    deuterium: effective.deuterium != null ? effective.deuterium : hourly.deuterium,
  };
  const storage = planet.storage || {};
  const temp =
    planet.temperature_max == null ? "brak skanu" : String(planet.temperature_max) + "°C";
  const fields =
    planet.fields_used != null || planet.fields_total != null
      ? `${planet.fields_used ?? "?"} / ${planet.fields_total ?? "?"}`
      : "";
  return (
    `<article class="planet-detail object-detail">` +
    `<h3 class="planet-detail-head">` +
    `<span>${escText(planet.name || "?")} <span class="muted">[${escText(coords)}]</span></span>` +
    `</h3>` +
    planetQueuePillsHtml(planet.id, queueStatusCtx(store.api.account, planetsSchedule, store.api.dispatch)) +
    `<div class="object-kpi-grid">` +
    `<div class="object-kpi" data-kpi="temp"><span class="k">Temperatura</span><span class="v">${escText(temp)}</span>` +
    `<span class="s">max. na planecie</span></div>` +
    (fields
      ? `<div class="object-kpi" data-kpi="fields"><span class="k">Pola</span><span class="v">${escText(fields)}</span>` +
        `<span class="s">zajęte / max</span></div>`
      : "") +
    `<div class="object-kpi is-metal" data-kpi="metal"><span class="k">Metal</span><span class="v">${fmtNum(res.metal)}</span>` +
    `<span class="s">na kupce` +
    (storage.metal ? ` · mag. ${fmtNum(storage.metal)}` : "") +
    `</span></div>` +
    `<div class="object-kpi is-crystal" data-kpi="crystal"><span class="k">Kryształ</span><span class="v">${fmtNum(res.crystal)}</span>` +
    `<span class="s">na kupce` +
    (storage.crystal ? ` · mag. ${fmtNum(storage.crystal)}` : "") +
    `</span></div>` +
    `<div class="object-kpi is-deut" data-kpi="deuterium"><span class="k">Deuter</span><span class="v">${fmtNum(res.deuterium)}</span>` +
    `<span class="s">na kupce` +
    (storage.deuterium ? ` · mag. ${fmtNum(storage.deuterium)}` : "") +
    `</span></div>` +
    `<div class="object-kpi is-rate" data-kpi="rate-actual"><span class="k">Produkcja / h</span>` +
    `<span class="v object-rate" data-raw="${escText(objectRateRaw(rate.metal, rate.crystal, rate.deuterium))}">` +
    objectRateBitsHtml(rate.metal, rate.crystal, rate.deuterium) +
    `</span>` +
    `<span class="s">aktualna (M / K / D) — z energii i bonusów</span></div>` +
    `<div class="object-kpi is-rate" data-kpi="rate-potential"><span class="k">Potencjał / h</span>` +
    `<span class="v object-rate" data-raw="${escText(objectRateRaw(hourly.metal, hourly.crystal, hourly.deuterium))}">` +
    objectRateBitsHtml(hourly.metal, hourly.crystal, hourly.deuterium) +
    `</span>` +
    `<span class="s">przy pełnej energii (wzór z poziomów)</span></div>` +
    `</div>` +
    `<div class="object-detail-cols">` +
    `<div class="object-detail-col">` +
    `<h4>Budynki</h4>` +
    `<p class="hint object-section-hint">Poziomy z obiektu planety (skan).</p>` +
    objectLevelRows(planet.buildings, true) +
    `</div>` +
    `<div class="object-detail-col">` +
    `<h4>Statki i obrona</h4>` +
    objectLevelRows(planet.ships, false) +
    `</div>` +
    `</div>` +
    `</article>`
  );
}

function planetBuildHtml(planet) {
  const coords = [planet.galaxy, planet.system, planet.position].join(":");
  const buildOn = planetBuildOn(planet.id);
  return (
    `<article class="planet-detail object-detail">` +
    `<h3 class="planet-detail-head">` +
    `<span>${escText(planet.name || "?")} <span class="muted">[${escText(coords)}]</span>${
      planet.mines_max ? ' <span class="mines-max-chip">kopalnie MAX</span>' : ""
    }</span>` +
    `<label class="planet-build-switch" title="Plan liczy się dalej; wyłączone = bez dodawania do kolejki">` +
    `<input type="checkbox" data-planet-build="${escText(planet.id)}"${buildOn ? " checked" : ""} />` +
    `Budowa` +
    `</label>` +
    `</h3>` +
    `<h4>Kolejka budowy</h4>` +
    `<p class="hint object-section-hint">Slot 1 = opłacony w grze; 2–5 = koszt przy starcie. Koniec = godzina ukończenia; zostanie = kupka po zapłacie.</p>` +
    frozenQueueHint(planet) +
    queueSlotsHtml(planet) +
    buildGoalsHtml(planet) +
    `</article>`
  );
}

function lfQueueOrMissing(planet, rows, emptyText) {
  if (!planetLfScanned(planet)) {
    return `<p class="muted object-empty">${escText(lfMissingText())}</p>`;
  }
  return lfQueueHtml(rows, emptyText);
}

function lfLevelsOrMissing(planet) {
  if (!planetLfScanned(planet)) {
    return `<p class="muted object-empty">${escText(lfMissingText())}</p>`;
  }
  const rows = Array.isArray(planet.lf_building_rows) ? planet.lf_building_rows : [];
  if (!rows.length && !(planet.lf_buildings && Object.keys(planet.lf_buildings).length)) {
    return `<p class="muted object-empty">${escText(lfMissingText())}</p>`;
  }
  return lfLevelRows(rows, lfMissingText());
}

function lfGatherHtml(planet) {
  if (!planetLfScanned(planet)) {
    return `<p class="planet-lf-gather">${escText(lfMissingText())}</p>`;
  }
  const st = lfQueueStatus(planet, planet.id, queueStatusCtx(store.api.account, planetsSchedule, store.api.dispatch));
  let text = String((st && (st.prefix || st.text)) || "—");
  if (text.toLowerCase().startsWith("zbiera:")) text = text.slice(7).trim();
  return `<p class="planet-lf-gather"><b>FŻ zbiera:</b> ${escText(text)}</p>`;
}

function lfRuleHtml(planet) {
  const rule = lfFoodHousingState(planet);
  const cls = rule.missing ? "is-miss" : rule.ok ? "is-ok" : "is-warn";
  return `<p class="planet-lf-rule ${cls}">${escText(rule.text || lfMissingText())}</p>`;
}

function planetLfBuildHtml(planet) {
  const coords = [planet.galaxy, planet.system, planet.position].join(":");
  const lfOn = !!(planet && planet.lf_autobuild);
  const scanned = planetLfScanned(planet);
  return (
    `<article class="planet-detail object-detail">` +
    `<h3 class="planet-detail-head">` +
    `<span>${escText(planet.name || "?")} <span class="muted">[${escText(coords)}]</span></span>` +
    `<label class="planet-build-switch planet-lf-switch" title="Autobudowa FŻ na tej planecie">` +
    `<input type="checkbox" data-planet-lf="${escText(planet.id)}"${lfOn ? " checked" : ""} />` +
    `FŻ` +
    `</label>` +
    `</h3>` +
    lfRuleHtml(planet) +
    lfGatherHtml(planet) +
    `<p class="hint object-section-hint">${scanned ? "odczyt z gry" : lfMissingText()}</p>` +
    `<h4>Kolejka FŻ</h4>` +
    lfQueueOrMissing(planet, planet.lf_building_queue, "brak budowy FŻ") +
    `<h4>Budynki FŻ</h4>` +
    lfLevelsOrMissing(planet) +
    `<details class="more">` +
    `<summary>▸ Więcej FŻ</summary>` +
    `<button type="button" class="btn calc-btn planets-sync-btn lf-scan-btn" data-lf-scan="${escText(
      planet.id
    )}" title="W wolnej chwili: odczyt budynków i badań FŻ tej planety">Skan FŻ</button>` +
    (scanned ? lfCapsHtml(planet) + lfGoalsHtml(planet) : `<p class="muted">${escText(lfMissingText())}</p>`) +
    `</details>` +
    `</article>`
  );
}

function planetLfResearchHtml(planet) {
  const coords = [planet.galaxy, planet.system, planet.position].join(":");
  const scanned = planetLfScanned(planet);
  const view = planetPanelView(planet);
  const rows = (view && view.research) || (Array.isArray(planet.lf_tech_rows) ? planet.lf_tech_rows : []);
  let list = `<p class="hint">wkrótce</p>`;
  if (!scanned) {
    list += `<p class="muted object-empty">${escText(lfMissingText())}</p>`;
  } else if (!rows.length) {
    list += `<p class="muted object-empty">brak wybranych technologii</p>`;
  } else {
    list += lfTechRowsHtml(planet, "brak wybranych technologii");
  }
  return (
    `<article class="planet-detail object-detail">` +
    `<h3 class="planet-detail-head">` +
    `<span>${escText(planet.name || "?")} <span class="muted">[${escText(coords)}]</span></span>` +
    `</h3>` +
    `<h4>Badania FŻ</h4>` +
    list +
    `</article>`
  );
}

function renderMoonObjectDetail(moonId) {
  const box = document.getElementById("planet-object-detail");
  if (!box) return;
  const shown = "moon:" + String(moonId || "");
  const keepScroll = planetObjectDetailShownId === shown;
  const scrollPos = keepScroll ? capturePlanetDetailScroll() : null;
  const mid = String(moonId || "");
  const snapPlanets = Array.isArray(rightRailPlanets) ? rightRailPlanets : [];
  let moon = null;
  let parent = null;
  for (const p of snapPlanets) {
    if (p && p.moon && String(p.moon.planet_id || "") === mid) {
      moon = p.moon;
      parent = p;
      break;
    }
  }
  const account = store.api.account || {};
  const stocks = (account.moon_stocks || {})[mid] || {};
  const ships = stocks.ships || {};
  const coords = moon
    ? String(moon.coords || (parent && parent.coords) || "?")
    : "?";
  const baseName = (parent && parent.name) || (moon && moon.name) || "Księżyc";
  const name = String(baseName).includes("(k)") ? baseName : `${baseName} (k)`;
  const hubId = String(account.active_hub_id || "");
  const fsId = String(account.hub_fs_target_id || "");
  const fsEta = Number(account.hub_fs_eta_ts || 0);
  const badges = [];
  if (hubId && hubId === mid) badges.push("HUB");
  if (fsId === mid && fsEta > Date.now() / 1000) badges.push("FS →");
  box.innerHTML =
    `<article class="planet-detail object-detail">` +
    `<h3 class="planet-detail-head">` +
    `<span>${escText(name)} <span class="muted">[${escText(coords)}] księżyc</span></span>` +
    (badges.length ? `<span class="muted">${escText(badges.join(" · "))}</span>` : "") +
    `</h3>` +
    `<div class="object-kpi-grid">` +
    `<div class="object-kpi is-metal"><span class="k">Metal</span><span class="v">${fmtNum(stocks.metal)}</span><span class="s">na księżycu</span></div>` +
    `<div class="object-kpi is-crystal"><span class="k">Kryształ</span><span class="v">${fmtNum(stocks.crystal)}</span><span class="s">na księżycu</span></div>` +
    `<div class="object-kpi is-deut"><span class="k">Deuter</span><span class="v">${fmtNum(stocks.deuterium)}</span><span class="s">na księżycu</span></div>` +
    `<div class="object-kpi"><span class="k">MT / DT</span><span class="v">${fmtNum(ships["202"] != null ? ships["202"] : ships[202])} / ${fmtNum(ships["203"] != null ? ships["203"] : ships[203])}</span><span class="s">transportery, jeśli znane</span></div>` +
    `</div>` +
    `<p class="hint">Księżyc z paska. Kupka z ostatniego skanu huba.</p>` +
    `</article>`;
  planetObjectDetailShownId = shown;
  planetObjectDetailSig = "";
  syncPlanetSubtabChrome();
  if (keepScroll) restorePlanetDetailScroll(scrollPos);
}

function renderPlanetObjectDetail(planetId, opts) {
  const box = document.getElementById("planet-object-detail");
  if (!box) return;
  syncPlanetSubtabChrome();
  if (String(planetsSelectedId) === "__all__") {
    box.innerHTML = "";
    planetObjectDetailShownId = "__all__";
    planetObjectDetailSig = "";
    return;
  }
  if (planetsObjectsMoonId) {
    renderMoonObjectDetail(planetsObjectsMoonId);
    return;
  }
  const force = !!(opts && opts.force);
  if (!force && planetGoalFormBusy()) return;
  readBuildGoalDraft(box);
  const id = String(planetId || "");
  if (!id || !store.api.account) {
    box.innerHTML = '<p class="fleets-empty">Wybierz planetę</p>';
    planetObjectDetailShownId = "";
    planetObjectDetailSig = "";
    return;
  }
  const planet = Object.values(store.api.account.planets || {}).find(
    (p) => String(p.id) === id
  );
  if (!planet) {
    box.innerHTML =
      '<p class="fleets-empty">Brak danych obiektu — odczekaj skan / pasek.</p>';
    planetObjectDetailShownId = "";
    planetObjectDetailSig = "";
    return;
  }
  const nextSig = planetObjectDetailSignature(planet);
  const samePlanet = planetObjectDetailShownId === id;
  if (!force && samePlanet && nextSig === planetObjectDetailSig && box.querySelector(".object-detail")) {
    patchPlanetObjectFacts();
    syncPlanetSubtabChrome();
    return;
  }
  const scrollPos = samePlanet ? capturePlanetDetailScroll() : null;
  if (planetSubtab === "build") box.innerHTML = planetBuildHtml(planet);
  else if (planetSubtab === "lf") box.innerHTML = planetLfBuildHtml(planet);
  else if (planetSubtab === "lf-research") box.innerHTML = planetLfResearchHtml(planet);
  else box.innerHTML = planetOverviewHtml(planet);
  if (planetSubtab === "build") applyBuildGoalDraft(box, planet);
  planetObjectDetailShownId = id;
  planetObjectDetailSig = nextSig;
  syncLfScanButtons(store.api.account);
  syncPlanetSubtabChrome();
  if (scrollPos) restorePlanetDetailScroll(scrollPos);
}

document.addEventListener("change", (ev) => {
  const el = ev.target;
  if (el instanceof HTMLInputElement && el.hasAttribute("data-planet-dispatch")) {
    const id = String(el.getAttribute("data-planet-dispatch") || "");
    if (!id) return;
    const paused = store.pausedIds("dispatch");
    if (el.checked) paused.delete(id);
    else paused.add(id);
    patchSettings({ dispatch_paused_planets: Array.from(paused) }).then(() => {
      if (activeTab === "dispatch") refreshDispatch();
      refreshRightPlanetsRail();
    });
    return;
  }
  if (el instanceof HTMLInputElement && el.hasAttribute("data-charts-lf")) {
    chartsIncludeLf = !!el.checked;
    try {
      localStorage.setItem("ogameChartsIncludeLf", chartsIncludeLf ? "1" : "0");
    } catch (_) {}
    planetsPlanSig = "";
    rememberPlanetsChartZoom();
    const keepUserZoom = planetsZoomUserSet;
    const keepZoom = planetsChartZoom
      ? { startValue: planetsChartZoom.startValue, endValue: planetsChartZoom.endValue }
      : null;
    const list = document.querySelector(".build-plan-list");
    const keepScroll = list ? list.scrollTop : 0;
    planetsChartsEpoch += 1;
    planetsHeavyBusy = true;
    refreshPlanetsData({ withSchedule: true })
      .then(() => {
        if (store.api.account && isChartsTab()) {
          const sid = String(planetsSelectedId) === "__all__" ? "__all__" : planetsSelectedId;
          const series = timelineSeriesPayload(sid);
          planetsLastOrderCount =
            ((series && series.orders) || []).length +
            ((series && series.lf_buildings) || []).length;
          planetsLastHadStop = !!(series && series.stop && series.stop.message);
          renderPlanetsMenu(store.api.account, { soft: true });
          if (keepUserZoom && keepZoom) {
            planetsZoomUserSet = true;
            applyTimelineZoomWindow(keepZoom.startValue, keepZoom.endValue, { immediate: true });
          }
          const nextList = document.querySelector(".build-plan-list");
          if (nextList) nextList.scrollTop = keepScroll;
        }
      })
      .catch(() => {})
      .finally(() => {
        planetsHeavyBusy = false;
      });
    return;
  }
  if (el instanceof HTMLInputElement && el.hasAttribute("data-planet-lf")) {
    const id = String(el.getAttribute("data-planet-lf") || "");
    if (!id) return;
    patchLfGoals({ action: "save", planet_id: id, lf_autobuild: !!el.checked }).then(() => {
      if (store.api.account) {
        const live = Object.values(store.api.account.planets || {}).find((p) => String(p.id) === id);
        if (live) live.lf_autobuild = !!el.checked;
      }
      if (store.api.account && isPlanetsTab()) renderPlanetObjectDetail(planetsObjectsSelectedId, { force: true });
    });
    return;
  }
  if (!(el instanceof HTMLInputElement) || !el.hasAttribute("data-planet-build")) return;
  const id = String(el.getAttribute("data-planet-build") || "");
  if (!id) return;
  const pausedBuild = store.pausedIds("autobuild");
  if (el.checked) pausedBuild.delete(id);
  else pausedBuild.add(id);
  patchSettings({ autobuild_paused_planets: Array.from(pausedBuild) });
  if (store.api.account && isChartsTab()) renderPlanetsMenu(store.api.account, { soft: true });
  if (store.api.account && isPlanetsTab()) renderPlanetObjectDetail(planetsObjectsSelectedId, { force: true });
  document.querySelectorAll("#planets-list .planet-card").forEach((card) => {
    const pid = card.getAttribute("data-planet-id");
    card.classList.toggle("is-paused", !planetBuildOn(pid));
  });
  refreshRightPlanetsRail();
});
async function patchLfGoals(body) {
  try {
    const res = await (
      await fetch("/api/account/lf-goals", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
      })
    ).json();
    if (!res || !res.ok) return;
    const pid = String(res.planet_id || body.planet_id || "");
    if (store.api.account && store.api.account.planets && pid) {
      const planet = Object.values(store.api.account.planets).find((p) => String(p.id) === pid);
      if (planet) {
        planet.lf_autobuild = !!res.lf_autobuild;
        planet.lf_target_housing = res.lf_target_housing;
        planet.lf_target_lab = res.lf_target_lab;
        planet.lf_target_t2 = res.lf_target_t2;
        planet.lf_target_tier = res.lf_target_tier || "";
        planet.lf_caps_override = !!res.lf_caps_override;
        planet.lf_caps_effective = res.lf_caps_effective || {};
        planet.lf_auto_research_target = res.lf_auto_research_target;
        planet.lf_goals = res.lf_goals || [];
      }
    }
    if (planetsObjectsSelectedId) renderPlanetObjectDetail(planetsObjectsSelectedId, { force: true });
    if (isOverviewTab()) {
      overviewGridSig = "";
      refreshOverviewData({ withSchedule: true });
    }
  } catch (_) {}
}

async function patchBuildGoals(body) {
  try {
    const res = await (
      await fetch("/api/account/build-goals", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
      })
    ).json();
    if (!res || !res.ok) return;
    const pid = String(res.planet_id || body.planet_id || "");
    if (store.api.account && store.api.account.planets && pid) {
      const planet = Object.values(store.api.account.planets).find(
        (p) => String(p.id) === pid
      );
      if (planet) planet.build_goals = res.build_goals || [];
    }
    buildGoalDraft.to = "";
    buildGoalDraft.focus = "";
    renderPlanetObjectDetail(planetsObjectsSelectedId, { force: true });
    refreshPlanetsData({ withSchedule: true }).catch(() => {});
  } catch (_) {}
}

document.getElementById("planet-object-detail").addEventListener("submit", (ev) => {
  const lfForm = ev.target.closest("[data-lf-goal-form]");
  if (lfForm) {
    ev.preventDefault();
    const pid = String(lfForm.getAttribute("data-planet-id") || "");
    const idEl = lfForm.querySelector("[data-lf-goal-id]");
    const toEl = lfForm.querySelector("[data-lf-goal-to]");
    const raw = String((idEl && idEl.value) || "");
    const toLevel = Number(toEl && toEl.value);
    const parts = raw.split(":");
    const kind = parts[0] === "tech" ? "tech" : "building";
    const itemId = Number(parts[1] || 0);
    if (!pid || !itemId || !(toLevel > 0)) return;
    patchLfGoals({ action: "add", planet_id: pid, kind, id: itemId, to: toLevel });
    return;
  }
  const form = ev.target.closest("[data-build-goal-form]");
  if (!form) return;
  ev.preventDefault();
  const pid = String(form.getAttribute("data-planet-id") || "");
  const idEl = form.querySelector("[data-build-goal-id]");
  const toEl = form.querySelector("[data-build-goal-to]");
  const itemId = Number(idEl && idEl.value);
  const toLevel = Number(toEl && toEl.value);
  if (!pid || !itemId || !(toLevel > 0)) return;
  patchBuildGoals({ action: "add", planet_id: pid, id: itemId, to: toLevel });
});

document.getElementById("planet-object-detail").addEventListener("click", (ev) => {
  const scanBtn = ev.target.closest("[data-lf-scan]");
  if (scanBtn) {
    requestLfScan(String(scanBtn.getAttribute("data-lf-scan") || planetsObjectsSelectedId || ""));
    return;
  }
  const lfRm = ev.target.closest("[data-lf-goal-remove]");
  if (lfRm) {
    const pid = String(planetsObjectsSelectedId || "");
    if (!pid) return;
    patchLfGoals({
      action: "remove",
      planet_id: pid,
      index: Number(lfRm.getAttribute("data-lf-goal-remove") || 0),
    });
    return;
  }
  const lfMv = ev.target.closest("[data-lf-goal-move]");
  if (lfMv && !lfMv.disabled) {
    const pid = String(planetsObjectsSelectedId || "");
    if (!pid) return;
    patchLfGoals({
      action: "move",
      planet_id: pid,
      index: Number(lfMv.getAttribute("data-lf-goal-move") || 0),
      delta: Number(lfMv.getAttribute("data-delta") || 0),
    });
    return;
  }
  const planet = Object.values((store.api.account && store.api.account.planets) || {}).find(
    (p) => String(p.id) === String(planetsObjectsSelectedId)
  );
  const pid = planet ? String(planet.id) : "";
  if (!pid) return;
  const rm = ev.target.closest("[data-build-goal-remove]");
  if (rm) {
    patchBuildGoals({
      action: "remove",
      planet_id: pid,
      index: Number(rm.getAttribute("data-build-goal-remove") || 0),
    });
    return;
  }
  const mv = ev.target.closest("[data-build-goal-move]");
  if (mv && !mv.disabled) {
    patchBuildGoals({
      action: "move",
      planet_id: pid,
      index: Number(mv.getAttribute("data-build-goal-move") || 0),
      delta: Number(mv.getAttribute("data-delta") || 0),
    });
  }
});

document.getElementById("planet-object-detail").addEventListener("change", (ev) => {
  const el = ev.target;
  if (!(el instanceof HTMLElement)) return;
  const caps = el.closest("[data-lf-caps]");
  if (!caps) return;
  const pid = String(caps.getAttribute("data-planet-id") || planetsObjectsSelectedId || "");
  if (!pid) return;
  const housing = caps.querySelector('[data-lf-cap="housing"]');
  const lab = caps.querySelector('[data-lf-cap="lab"]');
  const t2 = caps.querySelector('[data-lf-cap="t2"]');
  const research = caps.querySelector('[data-lf-cap="research"]');
  const auto = caps.querySelector("[data-lf-autobuild]");
  const tierEl = caps.querySelector("[data-lf-tier]");
  const overrideEl = caps.querySelector("[data-lf-override]");
  let override = !!(overrideEl && overrideEl.checked);
  if (
    el.matches('[data-lf-cap="housing"]') ||
    el.matches('[data-lf-cap="lab"]') ||
    el.matches('[data-lf-cap="t2"]')
  ) {
    override = true;
  }
  patchLfGoals({
    action: "save",
    planet_id: pid,
    lf_autobuild: !!(auto && auto.checked),
    lf_target_housing: Number(housing && housing.value),
    lf_target_lab: Number(lab && lab.value),
    lf_target_t2: Number(t2 && t2.value),
    lf_target_tier: String((tierEl && tierEl.value) || ""),
    lf_caps_override: override,
    lf_auto_research_target: Number(research && research.value),
  });
});

document.getElementById("planet-object-detail").addEventListener("input", (ev) => {
  if (!ev.target.closest("[data-build-goal-form]")) return;
  const box = document.getElementById("planet-object-detail");
  readBuildGoalDraft(box);
});

document.getElementById("planet-object-detail").addEventListener("change", (ev) => {
  const sel = ev.target.closest("[data-build-goal-id]");
  if (!sel) return;
  const form = sel.closest("[data-build-goal-form]");
  const toEl = form && form.querySelector("[data-build-goal-to]");
  if (!toEl) return;
  const planet = Object.values((store.api.account && store.api.account.planets) || {}).find(
    (p) => String(p.id) === String(planetsObjectsSelectedId)
  );
  if (!planet) return;
  toEl.value = String(planetBuildingLevel(planet, Number(sel.value)) + 1);
  readBuildGoalDraft(document.getElementById("planet-object-detail"));
});

document.getElementById("planets-body").addEventListener("mouseover", (ev) => {
  const box = ev.target.closest('[data-fact="cost-6h"]');
  if (!box) return;
  showCost6hTip(box);
});
document.getElementById("planets-body").addEventListener("mouseout", (ev) => {
  const box = ev.target.closest('[data-fact="cost-6h"]');
  if (!box) return;
  const next = ev.relatedTarget;
  if (next && box.contains(next)) return;
  hideCost6hTip();
});
function selectChartsPlanet(nextId) {
  if (!store.api.account) return;
  if (String(nextId) !== String(planetsSelectedId)) {
    planetsChartZoom = null;
    planetsChartZoomFor = "";
    planetsZoomUserSet = false;
  }
  planetsFollowActive = false;
  planetsSelectedId = nextId;
  if (nextId && nextId !== "__all__") {
    planetsObjectsSelectedId = String(nextId);
    planetsObjectsMoonId = "";
  }
  planetsPlanSig = "";
  renderPlanetsMenu(store.api.account);
  if (isPlanetsTab()) renderPlanetObjectDetail(planetsObjectsSelectedId, { force: true });
  syncPlanetSubtabChrome();
  highlightRightRail();
}

document.getElementById("planets-body").addEventListener("click", (ev) => {
  if (ev.target.closest("[data-planet-build]")) return;
  const btn = ev.target.closest("[data-planets-id]");
  if (!btn || !store.api.account) return;
  selectChartsPlanet(btn.getAttribute("data-planets-id"));
});

const chartsAllBtn = document.getElementById("charts-all-btn");
if (chartsAllBtn) {
  chartsAllBtn.addEventListener("click", () => {
    planetsObjectsMoonId = "";
    selectChartsPlanet("__all__");
    syncPlanetSubtabChrome();
    renderPlanetObjectDetail(planetsObjectsSelectedId, { force: true });
  });
}
const planetSubtabsEl = document.getElementById("planet-subtabs");
if (planetSubtabsEl) {
  planetSubtabsEl.addEventListener("click", (ev) => {
    const btn = ev.target.closest("[data-planet-subtab]");
    if (!btn || planetsObjectsMoonId) return;
    const next = String(btn.getAttribute("data-planet-subtab") || "overview");
    savePlanetSubtab(next);
    if (String(planetsSelectedId) === "__all__" && planetsObjectsSelectedId) {
      planetsSelectedId = planetsObjectsSelectedId;
    }
    planetsPlanSig = "";
    planetsRenderedFor = "";
    syncPlanetSubtabChrome();
    renderPlanetObjectDetail(planetsObjectsSelectedId, { force: true });
    if (store.api.account) renderPlanetsMenu(store.api.account);
  });
}
let researchBoardData = null;
let researchPlanetId = "";
let researchTick = null;
let researchBoardSig = "";
const researchOpenCards = new Set();

function researchAccountPlanets() {
  const raw = store.api.account && store.api.account.planets;
  if (!raw || typeof raw !== "object") return [];
  return Object.values(raw);
}

function pickResearchPlanet() {
  const planets = researchAccountPlanets();
  if (!planets.length) return null;
  const wanted = String(researchPlanetId || "");
  const hit = wanted && planets.find((p) => String(p.id) === wanted);
  const planet = hit || planets[0];
  researchPlanetId = String(planet.id || "");
  return planet;
}

function researchStock(planet) {
  const res = (planet && planet.resources) || {};
  return {
    metal: Number(res.metal || 0),
    crystal: Number(res.crystal || 0),
    deuterium: Number(res.deuterium || 0),
    energy: Number(res.energy || 0),
  };
}

function researchCanPay(stock, metal, crystal, deuterium, energy) {
  if (Number(metal || 0) > stock.metal) return false;
  if (Number(crystal || 0) > stock.crystal) return false;
  if (Number(deuterium || 0) > stock.deuterium) return false;
  if (Number(energy || 0) > 0 && Number(energy) > stock.energy) return false;
  return true;
}

function researchAfford(stock, steps) {
  const one = steps && steps[0];
  const five = steps && steps[4];
  const can1 = !!(
    one &&
    researchCanPay(stock, one.metal, one.crystal, one.deuterium, one.energy)
  );
  const can5 = !!(
    five &&
    one &&
    researchCanPay(
      stock,
      five.sum_metal,
      five.sum_crystal,
      five.sum_deuterium,
      one.energy
    )
  );
  return { can1, can5 };
}

const AUTO_RESEARCH_IDS = [113, 120, 121, 114, 122, 115, 117, 118, 106, 108, 124, 199, 109, 110, 111];
let autoResearchLevels = {};
let autoResearchMsbnCap = 0;

function autoResearchLevelsBusy() {
  const box = document.getElementById("research-auto-levels");
  const el = document.activeElement;
  return !!(box && el && box.contains(el));
}

function renderAutoResearchLevels(levels) {
  const box = document.getElementById("research-auto-levels");
  if (!box) return;
  if (levels && typeof levels === "object") autoResearchLevels = { ...levels };
  if (autoResearchLevelsBusy()) return;
  const rows = AUTO_RESEARCH_IDS.map((id) => {
    const cap = autoResearchLevels[String(id)];
    const val = cap == null ? 0 : Number(cap);
    return (
      `<label>${escText(gameItemName(id))}` +
      `<input type="number" min="0" max="99" step="1" data-auto-level="${id}" value="${escText(val)}" title="0 = wyłączone" />` +
      `</label>`
    );
  });
  rows.push(
    `<p class="muted research-msbn-cap">Międzygalaktyczna sieć badań: limit auto: ${escText(autoResearchMsbnCap)} (planety − 1)</p>`
  );
  box.innerHTML = rows.join("");
}

function renderAutoResearchStatus(data) {
  const el = document.getElementById("research-auto-status");
  if (!el) return;
  const auto = (data && data.auto) || {};
  if (auto.msbn_cap != null) autoResearchMsbnCap = Number(auto.msbn_cap) || 0;
  if (auto.max_levels) renderAutoResearchLevels(auto.max_levels);
  const wait = String(auto.wait || "");
  const nxt = auto.next;
  if (wait === "czeka na Laby w planie" || wait === "czeka na budowę labu") {
    el.textContent = wait;
    return;
  }
  if (wait === "kolejka ręczna") {
    el.textContent = nxt
      ? `kolejka ręczna: ${nxt.name || gameItemName(nxt.id)} → ${nxt.to}`
      : "kolejka ręczna";
    return;
  }
  if (nxt) {
    el.textContent = `następne: ${nxt.name || gameItemName(nxt.id)} → ${nxt.to}`;
    return;
  }
  el.textContent = wait || "—";
}

function researchLabMetaText(planet) {
  if (!planet) return "Lab: —";
  const pid = String(planet.id || "");
  const lab = researchBoardData && researchBoardData.labs ? researchBoardData.labs[pid] : null;
  const res = planet.resources || {};
  const labTxt = lab != null ? `łączny lab ${lab}` : "lab ?";
  return (
    `${labTxt} · M ${fmtShortRes(res.metal)} / K ${fmtShortRes(res.crystal)} / D ${fmtShortRes(res.deuterium)}`
  );
}

function fillResearchLabSelect() {
  const sel = document.getElementById("research-lab-select");
  const meta = document.getElementById("research-lab-meta");
  const planets = researchAccountPlanets();
  researchPlanetId = String(store.settings.research_lab_planet_id || researchPlanetId || "");
  pickResearchPlanet();
  if (meta) {
    const planet = pickResearchPlanet();
    meta.textContent = researchLabMetaText(planet);
    if (planet) {
      const res = planet.resources || {};
      meta.title =
        `M ${fmtNum(res.metal)} / K ${fmtNum(res.crystal)} / D ${fmtNum(res.deuterium)}`;
    }
  }
  if (!sel) return;
  if (document.activeElement === sel) return;
  const opts = planets
    .map((p) => {
      const pid = String(p.id || "");
      const coords = [p.galaxy, p.system, p.position].join(":");
      const lab = researchBoardData && researchBoardData.labs ? researchBoardData.labs[pid] : null;
      const labTxt = lab != null ? ` · lab ${lab}` : "";
      const selAttr = pid === String(researchPlanetId) ? " selected" : "";
      return `<option value="${escText(pid)}"${selAttr}>${escText(p.name || "?")} [${escText(
        coords
      )}]${escText(labTxt)}</option>`;
    })
    .join("");
  if (sel.innerHTML !== opts) sel.innerHTML = opts || '<option value="">—</option>';
  if (researchPlanetId) sel.value = String(researchPlanetId);
}

function renderResearchLabPill() {
  fillResearchLabSelect();
}

function renderResearchPlanetList() {
  fillResearchLabSelect();
  const list = document.getElementById("research-planet-list");
  if (!list) return;
  const planets = researchAccountPlanets();
  if (!planets.length) {
    list.innerHTML = '<p class="fleets-empty">Brak planet</p>';
    return;
  }
  pickResearchPlanet();
  list.innerHTML = planets
    .map((p) => {
      const pid = String(p.id || "");
      const res = p.resources || {};
      const selected = pid === String(researchPlanetId) ? " is-selected" : "";
      const coords = [p.galaxy, p.system, p.position].join(":");
      const lab = researchBoardData && researchBoardData.labs ? researchBoardData.labs[pid] : null;
      const labTxt = lab != null ? ` · lab ${lab}` : "";
      return (
        `<article class="planet-card${selected}" data-research-planet="${escText(pid)}" role="button" tabindex="0">` +
        `<div class="planet-info">` +
        `<span class="name">${escText(p.name || "?")}</span>` +
        `<span class="coords">[${escText(coords)}]${escText(labTxt)}</span>` +
        `<span class="research-planet-res">${fmtNum(res.metal)} / ${fmtNum(res.crystal)} / ${fmtNum(res.deuterium)}</span>` +
        `</div></article>`
      );
    })
    .join("");
}

function researchCostLine(row, prefix) {
  const pack = prefix
    ? {
        metal: row.sum_metal,
        crystal: row.sum_crystal,
        deuterium: row.sum_deuterium,
        energy: row.sum_energy,
      }
    : row;
  const bits = [];
  if (Number(pack.metal)) bits.push(fmtNum(pack.metal) + " M");
  if (Number(pack.crystal)) bits.push(fmtNum(pack.crystal) + " K");
  if (Number(pack.deuterium)) bits.push(fmtNum(pack.deuterium) + " D");
  if (Number(pack.energy)) bits.push(`<span class="e">${fmtNum(pack.energy)} E</span>`);
  if (!bits.length) bits.push("0");
  return bits.join(" · ");
}

function researchFmtTime(totalS) {
  let s = Math.max(0, Math.round(Number(totalS) || 0));
  const d = Math.floor(s / 86400);
  s %= 86400;
  const h = Math.floor(s / 3600);
  const m = Math.floor((s % 3600) / 60);
  const r = s % 60;
  if (d) return `${d}d ${h}h ${m}m`;
  if (h) return `${h}h ${m}m`;
  if (m) return `${m}m ${r}s`;
  return `${r}s`;
}

function researchStepSeconds(step, planetId, sum) {
  const pack = sum ? step.sum_seconds : step.seconds;
  if (pack == null) return 0;
  if (typeof pack === "number") return Number(pack) || 0;
  const pid = String(planetId || "");
  if (pack[pid] != null) return Number(pack[pid]) || 0;
  if (pack[""] != null) return Number(pack[""]) || 0;
  const first = Object.values(pack)[0];
  return Number(first) || 0;
}

function researchPlanCost(row, prefix) {
  const pack = prefix
    ? {
        metal: row.sum_metal,
        crystal: row.sum_crystal,
        deuterium: row.sum_deuterium,
      }
    : row;
  return researchCostLine(
    {
      metal: pack.metal,
      crystal: pack.crystal,
      deuterium: pack.deuterium,
      energy: pack.energy,
      sum_metal: pack.metal,
      sum_crystal: pack.crystal,
      sum_deuterium: pack.deuterium,
      sum_energy: 0,
    },
    false
  );
}

function researchCostShort(row) {
  return (
    `${fmtShortRes(row.metal)} / ${fmtShortRes(row.crystal)} / ${fmtShortRes(row.deuterium)}`
  );
}

function researchCostFullTitle(row) {
  let txt = `${fmtNum(row.metal)} M / ${fmtNum(row.crystal)} K / ${fmtNum(row.deuterium)} D`;
  if (Number(row.energy)) txt += ` · ${fmtNum(row.energy)} E`;
  return txt;
}

function captureResearchScroll() {
  const pane = document.getElementById("pane-research");
  return {
    pane: pane ? pane.scrollTop : 0,
    win: window.scrollY || window.pageYOffset || 0,
  };
}

function restoreResearchScroll(pos) {
  if (!pos) return;
  const pane = document.getElementById("pane-research");
  if (pane) pane.scrollTop = pos.pane;
  window.scrollTo(0, pos.win);
}

function researchBoardSignature(data) {
  const planet = pickResearchPlanet();
  return JSON.stringify({
    groups: (data && data.groups) || [],
    plan: (data && data.plan) || [],
    queue: (data && data.queue) || [],
    auto: (data && data.auto) || {},
    labs: (data && data.labs) || {},
    planet: researchPlanetId,
    stock: planet ? planet.resources || {} : {},
    plan_metal: data && data.plan_metal,
    plan_crystal: data && data.plan_crystal,
    plan_deuterium: data && data.plan_deuterium,
    plan_seconds: data && data.plan_seconds,
  });
}

async function setResearchLabPlanet(pid) {
  pid = String(pid || "");
  if (!pid) return;
  researchPlanetId = pid;
  await patchSettings({ research_lab_planet_id: pid });
  await refreshResearchBoard();
}

function renderResearchManualPlan(data) {
  const box = document.getElementById("research-manual-plan");
  if (!box) return;
  const plan = (data && data.plan) || [];
  const sumLine = plan.length
    ? `<p class="research-plan-sum" title="${escText(
        `${fmtNum(data.plan_metal)} M / ${fmtNum(data.plan_crystal)} K / ${fmtNum(
          data.plan_deuterium
        )} D`
      )}">Suma: ${escText(researchCostShort({
        metal: data.plan_metal,
        crystal: data.plan_crystal,
        deuterium: data.plan_deuterium,
      }))} · ${escText(researchFmtTime(data.plan_seconds))}` +
      ` <button type="button" class="research-plan-remove" data-research-plan-clear="1">wyczyść</button></p>`
    : "";
  const list = plan.length
    ? `<div class="research-plan-list">` +
      plan
        .map((row, i) => {
          const kind = row.kind === "plus5" ? "+5" : "+1";
          const started = row.started ? " is-started" : "";
          return (
            `<div class="research-plan-row${started}">` +
            `<span>${i + 1}</span>` +
            `<span><b>${escText(row.name || "")}</b> ${escText(kind)} → ${escText(
              row.to
            )}</span>` +
            `<span title="${escText(researchCostFullTitle(row))}">${escText(
              researchCostShort(row)
            )}</span>` +
            `<span>${escText(researchFmtTime(row.seconds))}</span>` +
            `<button type="button" class="research-plan-remove" data-research-plan-remove="${i}">×</button>` +
            `</div>`
          );
        })
        .join("") +
      `</div>`
    : '<p class="research-plan-empty">Pusty — dodaj +1 albo +5 przy badaniu.</p>';
  box.innerHTML =
    `<div class="research-queue-head"><h3>Plan ręczny</h3></div>` + sumLine + list;
}

function researchPad2(n) {
  return String(n).padStart(2, "0");
}

function researchDayClock(ts) {
  if (ts == null || ts === "") return "—";
  const n = Number(ts);
  if (!Number.isFinite(n) || n <= 0) return "—";
  const d = new Date(n * 1000);
  if (!Number.isFinite(d.getTime())) return "—";
  return `${researchPad2(d.getDate())}.${researchPad2(d.getMonth() + 1)}, ${researchPad2(d.getHours())}:${researchPad2(d.getMinutes())}`;
}

function researchDayClockShort(ts) {
  if (ts == null || ts === "") return "—";
  const n = Number(ts);
  if (!Number.isFinite(n) || n <= 0) return "—";
  const d = new Date(n * 1000);
  if (!Number.isFinite(d.getTime())) return "—";
  return `${researchPad2(d.getDate())}.${researchPad2(d.getMonth() + 1)} ${researchPad2(d.getHours())}:${researchPad2(d.getMinutes())}`;
}

function researchWaitHm(ts) {
  const left = Math.max(0, Math.floor(Number(ts) - Date.now() / 1000));
  const h = Math.floor(left / 3600);
  const m = Math.floor((left % 3600) / 60);
  if (h > 0) return `${h}h ${m}m`;
  if (m > 0) return `${m}m`;
  return `${left}s`;
}

function researchLiveClock(endTs) {
  const left = Math.max(0, Math.floor(Number(endTs) - Date.now() / 1000));
  const h = Math.floor(left / 3600);
  const m = Math.floor((left % 3600) / 60);
  const s = left % 60;
  if (h > 0) return `${h}:${researchPad2(m)}:${researchPad2(s)}`;
  return `${researchPad2(m)}:${researchPad2(s)}`;
}

function researchBlockingLabs(data) {
  const auto = (data && data.auto) || {};
  return Array.isArray(auto.blocking_labs) ? auto.blocking_labs : [];
}

function researchHeaderNote(data) {
  const queue = (data && data.queue) || [];
  if (queue.length) {
    const row = queue[0] || {};
    const name = row.name || gameItemName(row.id);
    const end = Number(row.end) || 0;
    const eta = end > Date.now() / 1000 ? ` · ${researchLiveClock(end)}` : "";
    return `${name} → ${row.to || "?"}${eta}`;
  }
  const labs = researchBlockingLabs(data);
  if (labs.length) return `wstrzymane — laby (${labs.length})`;
  const wait = String(((data && data.auto) || {}).wait || "");
  if (wait) return wait;
  return "lab wolny";
}

function researchPlanLineHtml(row, label) {
  const name = label || `${row.name || gameItemName(row.id) || "?"} ${row.from != null ? row.from : row.from_level}→${row.to != null ? row.to : row.to_level}`;
  const start = Number(row.est_start);
  const end = Number(row.est_end);
  const startTxt = start > 0 ? planClock(start) : "—";
  const endTxt = end > 0 ? planClock(end) : "—";
  const dur = researchFmtTime(row.seconds);
  const cost = `${fmtNum(row.metal)} / ${fmtNum(row.crystal)} / ${fmtNum(row.deuterium)}`;
  const autoCls = row.autoRank ? " is-auto" : "";
  return (
    `<div class="research-plan-line${autoCls}">` +
    `<span class="bp-name">${escText(name)}</span>` +
    `<span class="bp-start">${escText(startTxt)}</span>` +
    `<span class="bp-end">${escText(endTxt)}</span>` +
    `<span class="bp-dur">${escText(dur)}</span>` +
    `<span class="bp-cost">${cost}</span>` +
    `</div>`
  );
}

function renderResearchQueueCard(data) {
  const statusEl = document.getElementById("research-queue-status");
  const pillsEl = document.getElementById("research-lab-pills");
  const tableEl = document.getElementById("research-plan-table");
  const note = document.getElementById("research-queue-note");
  if (note) note.textContent = researchHeaderNote(data);
  if (!statusEl || !tableEl) return;
  const queue = (data && data.queue) || [];
  const auto = (data && data.auto) || {};
  const labs = researchBlockingLabs(data);
  const now = Date.now() / 1000;
  if (queue.length) {
    const row = queue[0] || {};
    const name = row.name || gameItemName(row.id) || "Badanie";
    const to = row.to != null ? row.to : "?";
    const start = Number(row.start) || 0;
    const end = Number(row.end) || 0;
    let pct = 0;
    if (end > start && start > 0) pct = Math.min(100, Math.max(0, ((now - start) / (end - start)) * 100));
    const eta = end > now ? researchLiveClock(end) : "w toku";
    statusEl.innerHTML =
      `<span class="rq-name">${escText(name)} → ${escText(to)}</span>` +
      `<span class="rq-eta" data-rq-end="${escText(String(end))}">${escText(eta)}</span>` +
      `<span class="research-queue-bar" aria-hidden="true"><span data-rq-bar="1" data-rq-start="${escText(String(start))}" data-rq-end="${escText(String(end))}" style="width:${pct.toFixed(1)}%"></span></span>`;
  } else if (labs.length) {
    const doneAt = Number(auto.labs_done_at) || 0;
    const when =
      doneAt > now
        ? `Badania ruszą ok. ${researchDayClock(doneAt)} (za ${researchWaitHm(doneAt)})`
        : "Badania ruszą po zejściu Labów";
    statusEl.innerHTML =
      `<span class="research-hold-pill">Wstrzymane — Laby w planie (${labs.length} planet)</span>` +
      `<span class="research-hold-when" data-rq-labs-done="${escText(String(doneAt))}">${escText(when)}</span>`;
  } else {
    const wait = String(auto.wait || "");
    if (wait === "czeka na Laby w planie" || wait === "czeka na budowę labu") {
      statusEl.innerHTML = `<span class="research-hold-pill">Wstrzymane — Laby w planie</span>`;
    } else {
      statusEl.textContent = "Lab wolny";
    }
  }
  if (pillsEl) {
    if (!labs.length) {
      pillsEl.hidden = true;
      pillsEl.innerHTML = "";
    } else {
      pillsEl.hidden = false;
      pillsEl.innerHTML = labs
        .map((lab) => {
          const title = `${lab.name || "?"}: Lab ${lab.current_level}→${lab.target_level}`;
          const end = Number(lab.est_done_at) || 0;
          if (lab.in_queue && end > now) {
            return `<span class="research-lab-pill-item is-live" data-rq-lab-end="${escText(String(end))}" data-rq-lab-title="${escText(title)}">${escText(title)} (trwa · ${escText(researchLiveClock(end))})</span>`;
          }
          const when = end > 0 ? `ok. ${researchDayClockShort(end)}` : "w planie";
          return `<span class="research-lab-pill-item">${escText(title)} (${escText(when)})</span>`;
        })
        .join("");
    }
  }
  const planRows = Array.isArray(data && data.plan) ? data.plan : [];
  const cands = Array.isArray(auto.candidates) ? auto.candidates : [];
  const lines = [];
  planRows.forEach((row) => {
    const label = `${row.name || gameItemName(row.id) || "?"} ${row.from}→${row.to}`;
    lines.push(researchPlanLineHtml(row, label));
  });
  cands.forEach((row, i) => {
    const label = `#${i + 1} ${row.name || gameItemName(row.id) || "?"} ${row.from_level}→${row.to_level}`;
    lines.push(researchPlanLineHtml({ ...row, autoRank: i + 1 }, label));
  });
  if (!lines.length) {
    tableEl.innerHTML = '<p class="research-plan-empty">Brak zaplanowanych badań</p>';
    return;
  }
  tableEl.innerHTML =
    `<div class="build-plan-head" aria-hidden="true">` +
    `<span class="bp-name">Co</span>` +
    `<span class="bp-start">Start</span>` +
    `<span class="bp-end">Koniec</span>` +
    `<span class="bp-dur">Czas</span>` +
    `<span class="bp-cost">M / K / D</span>` +
    `</div>` +
    lines.slice(0, 5).join("");
}

function tickResearchQueueCard() {
  if (!isResearchTab()) return;
  const now = Date.now() / 1000;
  const note = document.getElementById("research-queue-note");
  if (note && researchBoardData) note.textContent = researchHeaderNote(researchBoardData);
  document.querySelectorAll("#research-queue-card [data-rq-end]").forEach((el) => {
    const end = Number(el.getAttribute("data-rq-end") || 0);
    if (!(end > 0) || el.hasAttribute("data-rq-bar")) return;
    el.textContent = end > now ? researchLiveClock(end) : "w toku";
  });
  document.querySelectorAll("#research-queue-card [data-rq-bar]").forEach((el) => {
    const start = Number(el.getAttribute("data-rq-start") || 0);
    const end = Number(el.getAttribute("data-rq-end") || 0);
    let pct = 0;
    if (end > start && start > 0) pct = Math.min(100, Math.max(0, ((now - start) / (end - start)) * 100));
    el.style.width = `${pct.toFixed(1)}%`;
  });
  document.querySelectorAll("#research-queue-card [data-rq-labs-done]").forEach((el) => {
    const doneAt = Number(el.getAttribute("data-rq-labs-done") || 0);
    el.textContent =
      doneAt > now
        ? `Badania ruszą ok. ${researchDayClock(doneAt)} (za ${researchWaitHm(doneAt)})`
        : "Badania ruszą po zejściu Labów";
  });
  document.querySelectorAll("#research-queue-card [data-rq-lab-end]").forEach((el) => {
    const end = Number(el.getAttribute("data-rq-lab-end") || 0);
    const title = el.getAttribute("data-rq-lab-title") || "";
    el.textContent = end > now ? `${title} (trwa · ${researchLiveClock(end)})` : `${title} (w planie)`;
  });
}

function startResearchTick() {
  startPageClock();
}

function stopResearchTick() {
  if (!researchTick) return;
  clearInterval(researchTick);
  researchTick = null;
}

function researchCardHtml(item, planet, stock, activeId) {
  const on = Number(item.id) === activeId;
  const steps = item.steps || [];
  const one = steps[0] || null;
  const aff = planet ? researchAfford(stock, steps) : { can1: false, can5: false };
  const pid = planet ? String(planet.id || "") : "";
  const open = researchOpenCards.has(String(item.id));
  const rows = steps
    .map((step) => {
      const mark =
        Number(step.step) === 1 && aff.can1
          ? " can-pay"
          : Number(step.step) === 5 && aff.can5
            ? " can-pay-five"
            : "";
      return (
        `<tr class="${mark.trim()}">` +
        `<td class="col-step">+${escText(step.step)}</td>` +
        `<td class="col-to">${escText(step.to)}</td>` +
        `<td><span class="research-cost">${researchCostLine(step, false)}` +
        `<span class="sum">suma ${researchCostLine(step, true)}</span></span></td>` +
        `<td><span class="research-cost">${escText(researchFmtTime(researchStepSeconds(step, pid, false)))}` +
        `<span class="sum">suma ${escText(researchFmtTime(researchStepSeconds(step, pid, true)))}</span></span></td>` +
        `</tr>`
      );
    })
    .join("");
  const nextTo = one ? one.to : Number(item.level || 0) + 1;
  const nextCost = one
    ? `<span title="${escText(researchCostFullTitle(one))}">${escText(researchCostShort(one))}</span>`
    : "";
  const nextTime = one
    ? `<span class="muted">${escText(researchFmtTime(researchStepSeconds(one, pid, false)))}</span>`
    : "";
  const cardCls =
    (on ? " is-active" : "") +
    (aff.can1 ? " can-start" : "") +
    (aff.can5 ? " can-five" : "") +
    (open ? " is-open" : "");
  return (
    `<article class="research-card${cardCls}" data-research-card="${escText(item.id)}">` +
    `<div class="research-card-head">` +
    `<span class="research-card-name">${escText(item.name)}</span>` +
    `<span class="research-card-lvl">poz. ${escText(item.level)}</span>` +
    `</div>` +
    `<div class="research-card-next">` +
    `<span>+1 → poz. ${escText(nextTo)}</span>` +
    nextCost +
    nextTime +
    `</div>` +
    `<div class="research-card-foot">` +
    `<button type="button" data-research-add="${escText(item.id)}" data-kind="one" title="Dodaj +1 do planu ręcznego">+1</button>` +
    `<button type="button" data-research-add="${escText(item.id)}" data-kind="plus5" title="Dodaj +5 do planu ręcznego">+5</button>` +
    `<button type="button" class="research-card-more" data-research-details="${escText(
      item.id
    )}" aria-expanded="${open ? "true" : "false"}">Szczegóły (+1..+5) ${open ? "▴" : "▾"}</button>` +
    `</div>` +
    `<table class="research-steps"><thead><tr>` +
    `<th class="col-step"></th><th class="col-to">poz.</th>` +
    `<th>ten poziom · suma</th><th>czas · suma</th>` +
    `</tr></thead><tbody>${rows}</tbody></table></article>`
  );
}

function renderResearchBoard(data) {
  const box = document.getElementById("research-board");
  if (!box) return;
  researchBoardData = data;
  renderAutoResearchStatus(data);
  renderResearchQueueCard(data);
  renderResearchManualPlan(data);
  renderResearchTab(data);
  startResearchTick();
  renderResearchPlanetList();
  const nextSig = researchBoardSignature(data);
  if (nextSig === researchBoardSig && box.querySelector(".research-card")) {
    return;
  }
  const scrollPos = captureResearchScroll();
  const queue = (data && data.queue) || [];
  const activeId = queue.length ? Number(queue[0].id || 0) : 0;
  const groups = (data && data.groups) || [];
  const planet = pickResearchPlanet();
  const stock = researchStock(planet);
  if (!groups.length) {
    box.innerHTML = '<p class="fleets-empty">Brak danych — zrób skan badań.</p>';
    researchBoardSig = nextSig;
    restoreResearchScroll(scrollPos);
    return;
  }
  box.innerHTML = groups
    .map((group) => {
      const cards = (group.items || [])
        .map((item) => researchCardHtml(item, planet, stock, activeId))
        .join("");
      return `<section class="research-group"><h3>${escText(group.title)}</h3><div class="research-grid">${cards}</div></section>`;
    })
    .join("");
  researchBoardSig = nextSig;
  restoreResearchScroll(scrollPos);
}

async function refreshResearchBoard() {
  try {
    const data = await (await fetch("/api/account/research", { cache: "no-store" })).json();
    if (data && data.ok) {
      renderResearchBoard(data);
      return;
    }
  } catch (_) {}
  renderResearchPlanetList();
}

async function openResearchTab() {
  if (!store.api.account) {
    try {
      await refreshPlanetsData({ withSchedule: false });
    } catch (_) {}
  }
  if (!planetsPullSoft) startPlanetsPulls();
  startResearchTick();
  await refreshResearchBoard();
}

function researchQueueHtml(account) {
  const rows = account && Array.isArray(account.research_queue) ? account.research_queue : [];
  if (!rows.length) return '<p class="muted object-empty">lab wolny</p>';
  return (
    `<ol class="planet-queue">` +
    rows
      .map((row, i) => {
        const name = row.name || gameItemName(row.id) || "#" + (row.id || "?");
        const to = row.to != null ? " → " + row.to : "";
        return (
          `<li class="planet-queue-slot is-paid"><span class="slot-n">${i + 1}</span>` +
          `<span class="slot-body"><b>${escText(name)}</b>${escText(to)}` +
          ` <span class="muted">(gra)</span></span></li>`
        );
      })
      .join("") +
    `</ol>`
  );
}

function syncResearchScanButtons(account) {
  const scanned = Number((account && account.research_scanned_at) || 0);
  if (researchScanWaitAt && scanned >= researchScanWaitAt - 1) researchScanWaitAt = 0;
  const pending = researchScanWaitAt > 0;
  document.querySelectorAll(".research-scan-btn").forEach((btn) => {
    btn.disabled = pending;
    btn.textContent = pending ? "Skan w kolejce…" : "Skan badań";
  });
}

async function requestResearchScan() {
  researchScanWaitAt = Date.now() / 1000;
  syncResearchScanButtons(store.api.account);
  try {
    const res = await (
      await fetch("/api/account/research-scan-now", { method: "POST", cache: "no-store" })
    ).json();
    if (!res || !res.ok) researchScanWaitAt = 0;
  } catch (_) {
    researchScanWaitAt = 0;
  }
  syncResearchScanButtons(store.api.account);
}

document.querySelectorAll(".research-scan-btn").forEach((btn) => {
  btn.addEventListener("click", requestResearchScan);
});

let lfScanWaitAt = 0;

function syncLfScanButtons(account) {
  const planets = Object.values((account && account.planets) || {});
  const scanned = planets.reduce(
    (best, row) => Math.max(best, Number((row && row.lf_scanned_at) || 0)),
    0
  );
  if (lfScanWaitAt && scanned >= lfScanWaitAt - 1) lfScanWaitAt = 0;
  const pending = lfScanWaitAt > 0;
  document.querySelectorAll(".lf-scan-btn").forEach((btn) => {
    btn.disabled = pending;
    btn.textContent = pending ? "Skan w kolejce…" : "Skan FŻ";
  });
}

async function requestLfScan(planetId) {
  lfScanWaitAt = Date.now() / 1000;
  syncLfScanButtons(store.api.account);
  try {
    const res = await (
      await fetch("/api/account/lf-scan-now", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        cache: "no-store",
        body: JSON.stringify({ planet_id: String(planetId || "") }),
      })
    ).json();
    if (!res || !res.ok) lfScanWaitAt = 0;
  } catch (_) {
    lfScanWaitAt = 0;
  }
  syncLfScanButtons(store.api.account);
}

function syncUniverseScanButtons(account) {
  const scanned = Number((account && account.universe_scanned_at) || 0);
  if (universeScanWaitAt && scanned >= universeScanWaitAt - 1) {
    universeScanWaitAt = 0;
    calcParamsFilled = false;
    if (activeTab === "fs") openCalc();
  }
  const pending = universeScanWaitAt > 0;
  document.querySelectorAll(".universe-scan-btn").forEach((btn) => {
    btn.disabled = pending;
    btn.textContent = pending ? "Skan w kolejce…" : "Skan ustawień serwera";
  });
}

async function requestUniverseScan() {
  universeScanWaitAt = Date.now() / 1000;
  syncUniverseScanButtons(store.api.account);
  try {
    const res = await (
      await fetch("/api/account/universe-scan-now", { method: "POST", cache: "no-store" })
    ).json();
    if (!res || !res.ok) universeScanWaitAt = 0;
  } catch (_) {
    universeScanWaitAt = 0;
  }
  syncUniverseScanButtons(store.api.account);
}

document.querySelectorAll(".universe-scan-btn").forEach((btn) => {
  btn.addEventListener("click", requestUniverseScan);
});

document.getElementById("research-planet-list").addEventListener("click", (ev) => {
  const card = ev.target.closest("[data-research-planet]");
  if (!card) return;
  const pid = String(card.getAttribute("data-research-planet") || "");
  if (!pid || pid === String(researchPlanetId)) return;
  setResearchLabPlanet(pid);
  highlightRightRail();
});


const researchAutoToggle = document.getElementById("research-auto-toggle");
if (researchAutoToggle) {
  researchAutoToggle.addEventListener("click", () => {
    const box = document.getElementById("research-auto-levels");
    const open = researchAutoToggle.getAttribute("aria-expanded") === "true";
    researchAutoToggle.setAttribute("aria-expanded", open ? "false" : "true");
    if (box) box.hidden = open;
    researchAutoToggle.textContent = open
      ? "Limity poziomów (3:2:1)"
      : "Limity poziomów (3:2:1) ▴";
  });
}

async function patchResearchPlan(body) {
  try {
    const res = await (
      await fetch("/api/account/research-plan", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
      })
    ).json();
    if (res && res.ok) {
      await refreshResearchBoard();
    }
  } catch (_) {}
}

document.getElementById("research-board").addEventListener("click", (ev) => {
  const more = ev.target.closest("[data-research-details]");
  if (more) {
    const id = String(more.getAttribute("data-research-details") || "");
    const card = more.closest(".research-card");
    if (!id || !card) return;
    const open = !card.classList.contains("is-open");
    card.classList.toggle("is-open", open);
    more.setAttribute("aria-expanded", open ? "true" : "false");
    more.textContent = open ? "Szczegóły (+1..+5) ▴" : "Szczegóły (+1..+5) ▾";
    if (open) researchOpenCards.add(id);
    else researchOpenCards.delete(id);
    return;
  }
  const add = ev.target.closest("[data-research-add]");
  if (add) {
    patchResearchPlan({
      action: "add",
      id: Number(add.getAttribute("data-research-add") || 0),
      kind: String(add.getAttribute("data-kind") || "one"),
    });
  }
});

document.getElementById("research-manual-plan").addEventListener("click", (ev) => {
  const rm = ev.target.closest("[data-research-plan-remove]");
  if (rm) {
    patchResearchPlan({
      action: "remove",
      index: Number(rm.getAttribute("data-research-plan-remove") || 0),
    });
    return;
  }
  if (ev.target.closest("[data-research-plan-clear]")) {
    patchResearchPlan({ action: "clear" });
  }
});

let rightRailPlanets = [];
let rightRailSig = "";

function shortRailEta(endTs) {
  const left = Math.max(0, Math.floor(Number(endTs) - Date.now() / 1000));
  if (left <= 0) return "";
  const h = Math.floor(left / 3600);
  const m = Math.floor((left % 3600) / 60);
  if (h > 0) return `${h}h ${m}m`;
  if (m > 0) return `${m}m`;
  return `${left}s`;
}

function accountPlanetById(account, planetId) {
  const planets = (account && account.planets) || {};
  const id = String(planetId || "");
  if (planets[id]) return planets[id];
  return Object.values(planets).find((p) => String(p.id) === id) || null;
}

function planetBuildEta(accountPlanet, watchPlanet) {
  const queue = (accountPlanet && accountPlanet.build_queue) || [];
  const now = Date.now() / 1000;
  let end = 0;
  let name = "";
  for (const row of queue) {
    const rowEnd = Number(row && row.end) || 0;
    if (rowEnd > now && rowEnd >= end) {
      end = rowEnd;
      name = String((row && row.name) || "");
    }
  }
  if (!name && watchPlanet && watchPlanet.building && watchPlanet.building !== true) {
    name = String(watchPlanet.building);
  }
  const busy = Boolean(name) || Boolean(watchPlanet && watchPlanet.building);
  return { busy, name, eta: end > now ? shortRailEta(end) : "" };
}

function pendingHubFlight(account, planetId, coords) {
  const trans = ((account && account.pending_transports) || {}).transports || {};
  const now = Date.now() / 1000;
  const pid = String(planetId || "");
  const keyCoords = String(coords || "");
  for (const row of Object.values(trans)) {
    if (!row || typeof row !== "object") continue;
    const eta = Number(row.eta || row.at || 0);
    if (eta && eta <= now) continue;
    if (pid && String(row.planet_id || "") === pid) return row;
    if (keyCoords && String(row.coords || "") === keyCoords) return row;
  }
  return null;
}

function railSelectedPlanetId() {
  if (planetsObjectsMoonId) return "";
  if (isResearchTab()) return String(researchPlanetId || "");
  if (isChartsTab() && planetsSelectedId && planetsSelectedId !== "__all__") {
    return String(planetsSelectedId);
  }
  return String(planetsObjectsSelectedId || "");
}

function highlightRightRail() {
  const list = document.getElementById("right-planets-list");
  if (!list) return;
  const selectedPlanet = railSelectedPlanetId();
  const selectedMoon = String(planetsObjectsMoonId || "");
  list.querySelectorAll(".right-planet-row").forEach((row) => {
    const pid = String(row.getAttribute("data-planet-id") || "");
    row.classList.toggle("is-selected", Boolean(selectedPlanet) && pid === selectedPlanet);
  });
  list.querySelectorAll(".right-moon-btn").forEach((btn) => {
    const mid = String(btn.getAttribute("data-moon-id") || "");
    btn.classList.toggle("is-selected", Boolean(selectedMoon) && mid === selectedMoon);
  });
}

function rightRailSignature(planets, account) {
  const pausedA = Array.from(store.pausedIds("autobuild")).sort().join(",");
  const pausedD = Array.from(store.pausedIds("dispatch")).sort().join(",");
  const hub = String((account && account.active_hub_id) || "");
  const fs = String((account && account.hub_fs_target_id) || "");
  const fsEta = Number((account && account.hub_fs_eta_ts) || 0) > Date.now() / 1000 ? "1" : "0";
  const rows = (planets || [])
    .filter((p) => !p.is_moon)
    .map((p) => {
      const moon = p.moon || {};
      const acc = accountPlanetById(account, p.planet_id);
      const build = planetBuildEta(acc, p);
      const flight = pendingHubFlight(account, p.planet_id, p.coords);
      return [
        p.planet_id,
        p.name,
        p.coords,
        p.img,
        moon.planet_id || "",
        moon.img || "",
        build.busy ? "1" : "0",
        build.name,
        flight ? "1" : "0",
        acc && acc.mines_max ? "1" : "0",
      ].join(":");
    })
    .join("|");
  return [pausedA, pausedD, hub, fs, fsEta, rows].join("#");
}

function renderRightPlanetsRail(planetsData, account) {
  const list = document.getElementById("right-planets-list");
  const limitEl = document.getElementById("right-rail-limit");
  if (!list) return;
  const planets = Array.isArray(planetsData && planetsData.planets)
    ? planetsData.planets
    : Array.isArray(planetsData)
      ? planetsData
      : [];
  rightRailPlanets = planets;
  if (account) store.api.account = account;
  syncDispatchHubSelect();
  const used = (planetsData && planetsData.used) || planets.filter((p) => !p.is_moon).length;
  const max = (planetsData && planetsData.max) || used;
  if (limitEl) limitEl.textContent = used || max ? `${used}/${max}` : "—";

  const rows = planets.filter((p) => !p.is_moon);
  if (!rows.length) {
    if (list.dataset.empty !== "1") {
      list.innerHTML = '<p class="fleets-empty">Brak planet</p>';
      list.dataset.empty = "1";
      rightRailSig = "";
    }
    return;
  }
  list.dataset.empty = "0";

  const sig = rightRailSignature(planets, store.api.account);
  const scroll = list.scrollTop;
  if (sig !== rightRailSig) {
    rightRailSig = sig;
    list.innerHTML = rows
      .map((p) => {
        const pid = String(p.planet_id || p.id || "");
        const moon = p.moon;
        const mid = moon ? String(moon.planet_id || "") : "";
        const acc = accountPlanetById(store.api.account, pid);
        const paused = !planetBuildOn(pid) || !planetDispatchOn(pid);
        const img = p.img
          ? `<img src="${esc(p.img)}" alt="" loading="lazy" referrerpolicy="no-referrer" />`
          : `<span class="right-planet-ph" aria-hidden="true"></span>`;
        let moonHtml = "";
        if (moon && mid) {
          const moonImg = moon.img
            ? `<img src="${esc(moon.img)}" alt="" loading="lazy" referrerpolicy="no-referrer" />`
            : `<span class="right-moon-ph" aria-hidden="true"></span>`;
          const hubId = String((store.api.account && store.api.account.active_hub_id) || "");
          const fsId = String((store.api.account && store.api.account.hub_fs_target_id) || "");
          const fsEta = Number((store.api.account && store.api.account.hub_fs_eta_ts) || 0);
          const badges = [];
          if (hubId && hubId === mid) {
            badges.push('<span class="right-moon-badge is-hub">HUB</span>');
          }
          if (fsId === mid && fsEta > Date.now() / 1000) {
            badges.push('<span class="right-moon-badge is-fs">FS →</span>');
          }
          moonHtml =
            `<div class="right-moon-wrap">` +
            `<button type="button" class="right-moon-btn" data-moon-id="${esc(mid)}" data-parent-id="${esc(pid)}" title="${esc(moonStockTitle(mid))}">` +
            moonImg +
            `</button>` +
            badges.join("") +
            `</div>`;
        }
        return (
          `<article class="right-planet-row${paused ? " is-paused" : ""}" data-planet-id="${esc(pid)}">` +
          `<button type="button" class="right-planet-main" data-rail-planet="${esc(pid)}">` +
          img +
          `<span class="right-planet-meta">` +
          `<span class="right-planet-name">${esc(p.name || "?")}${
            acc && acc.mines_max ? ' <span class="mines-max-chip">kopalnie MAX</span>' : ""
          }</span>` +
          `<span class="right-planet-coords">[${esc(p.coords || "?")}]</span>` +
          `</span></button>` +
          moonHtml +
          `<div class="right-planet-status" data-rail-status="${esc(pid)}"></div>` +
          `</article>`
        );
      })
      .join("");
    list.scrollTop = scroll;
  }

  for (const p of rows) {
    const pid = String(p.planet_id || p.id || "");
    const statusEl = list.querySelector(`[data-rail-status="${pid}"]`);
    if (!statusEl) continue;
    const acc = accountPlanetById(store.api.account, pid);
    const build = planetBuildEta(acc, p);
    const flight = pendingHubFlight(store.api.account, pid, p.coords);
    const paused = !planetBuildOn(pid) || !planetDispatchOn(pid);
    const bits = [];
    if (build.busy) {
      const label = build.name ? esc(build.name) : "budowa";
      bits.push(`<span>${label}${build.eta ? " · " + esc(build.eta) : ""}</span>`);
    }
    if (flight) {
      const eta = shortRailEta(flight.eta || flight.at);
      bits.push(`<span class="hub-in">hub${eta ? " · " + esc(eta) : ""}</span>`);
    }
    if (paused) bits.push('<span class="right-pause-badge">pauza</span>');
    statusEl.innerHTML = bits.join("");
    statusEl.hidden = !bits.length;
    const moonBtn = list.querySelector(`.right-moon-btn[data-moon-id="${(p.moon && p.moon.planet_id) || ""}"]`);
    if (moonBtn && p.moon) moonBtn.title = moonStockTitle(p.moon.planet_id);
  }
  highlightRightRail();
}

async function refreshRightPlanetsRail() {
  try {
    const [planetsData, account] = await Promise.all([
      fetch("/api/planets", { cache: "no-store" }).then((r) => r.json()),
      fetch("/api/account", { cache: "no-store" }).then((r) => r.json()),
    ]);
    store.api.planets = planetsData;
    if (account) store.api.account = account;
    renderRightPlanetsRail(planetsData, account);
  } catch (_) {
    /* pasek może poczekać na kolejne odświeżenie */
  }
}

async function selectPlanetFromRail(planetId) {
  const pid = String(planetId || "");
  if (!pid) return;
  planetsObjectsMoonId = "";
  if (isPlanetsTab()) {
    selectPlanetsObject(pid);
    return;
  }
  if (isChartsTab()) {
    planetsFollowActive = false;
    planetsSelectedId = pid;
    planetsObjectsSelectedId = pid;
    if (!store.api.account) {
      try {
        await refreshPlanetsData({ withSchedule: true });
      } catch (_) {}
    }
    if (store.api.account) renderPlanetsMenu(store.api.account);
    highlightRightRail();
    return;
  }
  if (isResearchTab()) {
    await setResearchLabPlanet(pid);
    highlightRightRail();
    return;
  }
  planetsObjectsSelectedId = pid;
  showTab("planets");
  await ensurePlanetsObjectTab();
  selectPlanetsObject(pid);
}

async function openMoonFromRail(moonId, parentId) {
  const mid = String(moonId || "");
  if (!mid) return;
  planetsObjectsMoonId = mid;
  if (parentId) planetsObjectsSelectedId = String(parentId);
  if (!isPlanetsTab()) showTab("planets");
  await ensurePlanetsObjectTab();
  renderMoonObjectDetail(mid);
  syncPlanetSubtabChrome();
  highlightRightRail();
}

document.getElementById("right-planets-rail").addEventListener("click", (ev) => {
  const moonBtn = ev.target.closest("[data-moon-id]");
  if (moonBtn) {
    openMoonFromRail(
      moonBtn.getAttribute("data-moon-id"),
      moonBtn.getAttribute("data-parent-id")
    );
    return;
  }
  const planetBtn = ev.target.closest("[data-rail-planet]");
  if (!planetBtn) return;
  selectPlanetFromRail(planetBtn.getAttribute("data-rail-planet"));
});

let planetsSchedule = null;

function queueDur(sec) {
  return fmtDispatchDur(sec);
}

function queueLeft(endTs) {
  const end = Number(endTs) || 0;
  if (!(end > 0)) return "";
  return shortRailEta(end);
}

function queueLackText(need, have) {
  const bits = [];
  const m = Math.max(0, (Number(need && need.metal) || 0) - (Number(have && have.metal) || 0));
  const k = Math.max(0, (Number(need && need.crystal) || 0) - (Number(have && have.crystal) || 0));
  const d = Math.max(0, (Number(need && need.deuterium) || 0) - (Number(have && have.deuterium) || 0));
  if (m) bits.push(`${fmtDispatchRes(m)} M`);
  if (k) bits.push(`${fmtDispatchRes(k)} K`);
  if (d) bits.push(`${fmtDispatchRes(d)} D`);
  return bits.length ? `brakuje ${bits.join(" / ")}` : "";
}

function queueShortName(name, to, qty) {
  return overviewShortBuildName(name, to, qty);
}

function lfCurrentTierLabel(planet) {
  if (!planet || !String(planet.lf_race || "").trim()) return "";
  if (lfTierPop(planet, 2) > 0) return "T2";
  const race = String(planet.lf_race || "");
  const housingId = { humans: 11101, rocktal: 12101, mecha: 13101, kaelesh: 14101 }[race] || 0;
  const foodId = housingId ? housingId + 1 : 0;
  const buildings = planet.lf_buildings || {};
  const housing = Number(buildings[housingId] != null ? buildings[housingId] : buildings[String(housingId)]) || 0;
  const food = Number(buildings[foodId] != null ? buildings[foodId] : buildings[String(foodId)]) || 0;
  const t2Need = { humans: 40, rocktal: 41, mecha: 38, kaelesh: 40 }[race] || 40;
  const t2Food = { humans: 37, rocktal: 38, mecha: 35, kaelesh: 37 }[race] || 37;
  if (housing >= t2Need && food >= t2Food) return "T2";
  if (housing > 0 || lfTierPop(planet, 1) > 0) return "T1";
  return "Start";
}

function queueLiveRow(rows) {
  const now = Date.now() / 1000;
  const list = Array.isArray(rows) ? rows : rows ? [rows] : [];
  for (const row of list) {
    if (!row) continue;
    const end = Number(row.end || row.ready_at || 0);
    if (end > now) return row;
  }
  return list[0] && Number(list[0].end || 0) > now ? list[0] : null;
}

function schedulePlanetRow(schedule, pid) {
  const planets = (schedule && schedule.planets) || {};
  return planets[pid] || planets[String(pid)] || null;
}

function dispatchRowsForPlanet(pid, ctx) {
  const id = String(pid || "");
  const out = [];
  const seen = new Set();
  const push = (row) => {
    if (!row || typeof row !== "object") return;
    const key = `${row.planet_id || id}:${row.pack_kind || ""}:${row.skip_code || ""}:${row.send_at || ""}:${row.lf_label || ""}`;
    if (seen.has(key)) return;
    seen.add(key);
    out.push(row);
    if (row.followup) push(row.followup);
  };
  const sch = ctx && ctx.schedule;
  if (sch && sch.dispatch) push(sch.dispatch[id] || sch.dispatch[pid]);
  const srow = schedulePlanetRow(sch, id);
  if (srow && srow.dispatch) push(srow.dispatch);
  const board = (ctx && ctx.dispatch && ctx.dispatch.rows) || [];
  for (const row of board) {
    if (String((row && row.planet_id) || "") === id) push(row);
  }
  return out;
}

function dispatchRowForQueue(pid, queue, ctx) {
  const rows = dispatchRowsForPlanet(pid, ctx);
  if (queue === "lf") {
    return (
      rows.find((r) => String(r.pack_kind || "") === "lf" || String(r.purpose || "") === "lf") ||
      rows.find((r) => String(r.lf_label || "").trim() || String(r.lf_hold || "").trim()) ||
      rows[0] ||
      null
    );
  }
  return (
    rows.find((r) => String(r.pack_kind || "") !== "lf" && String(r.purpose || "") !== "lf") ||
    rows[0] ||
    null
  );
}

function queueIncoming(account, pid, coords) {
  return pendingHubFlight(account, pid, coords);
}

function queuePackStep(row, fallback) {
  const names = dispatchPackNames(row);
  if (names) return names;
  const lf = String((row && row.lf_label) || "").trim();
  if (lf) return lf;
  const next = String((row && row.next_label) || "").trim();
  if (next) return queueShortName(next, null, 0);
  return fallback || "";
}

function queueStatusObj(kind, text, tip, extra) {
  return Object.assign(
    {
      kind: kind,
      text: text,
      tip: tip || text,
      end: 0,
      start: 0,
    },
    extra || {}
  );
}

function queueDispatchWaitStatus(row, step, incoming) {
  if (incoming) {
    const eta = Number(incoming.eta || incoming.at || 0);
    const left = queueLeft(eta);
    const label = step ? `Dolot w drodze · ${left || "w locie"} → ${step}` : `Dolot w drodze · ${left || "w locie"}`;
    return queueStatusObj("fly", label, `${label}. Transport z huba już leci na tę planetę.`, {
      end: eta,
      prefix: step ? `Dolot w drodze` : "Dolot w drodze",
      step: step || "",
    });
  }
  if (!row) return null;
  const code = String(row.skip_code || row.skip || "");
  const sendAt = Number(row.send_at) || 0;
  if (code === "tam_w_locie" || code === "TAM w locie") {
    const arr = dispatchFlyingArrive(row);
    const left = queueLeft(arr);
    const label = step ? `Dolot w drodze · ${left || "w locie"} → ${step}` : `Dolot w drodze · ${left || "w locie"}`;
    return queueStatusObj("fly", label, label, { end: arr, prefix: "Dolot w drodze", step: step || "" });
  }
  if (code === "hub_w_drodze" || code === "po_ladowaniu") {
    const clk = sendAt ? formatClockHm(sendAt) : "";
    const label = clk ? `Wysyłka po lądowaniu · ${clk}` : "Wysyłka po lądowaniu";
    return queueStatusObj("sched", label, `${label}. Dosył ruszy po lądowaniu FS.`, { end: sendAt });
  }
  if (row.can_send || code === "za_wczesnie" || code === "za wcześnie") {
    const clk = sendAt ? formatClockHm(sendAt) : "";
    const label = clk
      ? `Dosył start ${clk}${step ? ` → ${step}` : ""}`
      : `Zaplanowany dosył${step ? ` → ${step}` : ""}`;
    return queueStatusObj("sched", label, `${label}. Paczka czeka w kolejce startu huba.`, { end: sendAt });
  }
  const hold = dispatchHoldLabel(code, row);
  if (hold) {
    const lack = queueLackText(
      { metal: row.metal, crystal: row.crystal, deuterium: row.deuterium },
      { metal: row.local_metal, crystal: row.local_crystal, deuterium: row.local_deuterium }
    );
    const tip = [hold, step, lack, dispatchMissingHub(row, null)].filter(Boolean).join(" · ");
    return queueStatusObj("hold", step ? `${hold} → ${step}` : hold, tip);
  }
  return null;
}

function nextBuildOrder(srow, queue) {
  const orders = (srow && srow.orders) || [];
  for (const order of orders) {
    if (!order || String(order.kind || "building") === "gap") continue;
    const ship = String(order.kind || "") === "ship" || Number(order.item_id) === 212;
    if (queue === "yard" && ship) return order;
    if (queue === "build" && !ship) return order;
  }
  return null;
}

function gatherEtaText(order) {
  if (!order) return "";
  const start = Number(order.start_at || order.idle_to || 0);
  const left = start > Date.now() / 1000 ? queueLeft(start) : "";
  if (left) return `~${left}`;
  return "";
}

function buildQueueStatus(planet, pid, ctx) {
  const srow = schedulePlanetRow(ctx.schedule, pid);
  const live = queueLiveRow(planet.build_queue);
  if (live) {
    const name = queueShortName(live.name, live.to, live.quantity);
    const left = queueLeft(live.end);
    const text = left ? `${name} · ${left}` : name;
    return queueStatusObj("run", text, `Trwa budowa: ${name}. Koniec ${live.end ? formatClockHm(live.end) : "wkrótce"}.`, {
      end: Number(live.end) || 0,
      start: Number(live.start) || 0,
      prefix: name,
    });
  }
  if (!store.flag("autobuild_enabled") || !planetBuildOn(pid)) {
    const why = !store.flag("autobuild_enabled") ? "Autobudowa OFF" : "pauza budowy na tej planecie";
    return queueStatusObj("off", "Wyłączona", `Budowa wyłączona: ${why}.`);
  }
  const row = dispatchRowForQueue(pid, "build", ctx);
  const next = nextBuildOrder(srow, "build");
  const step = next
    ? queueShortName(next.name, next.to_level, next.quantity)
    : queuePackStep(row, "");
  const incoming = queueIncoming(ctx.account, pid, planetCoords(planet));
  const packLf = row && (String(row.pack_kind || "") === "lf" || String(row.purpose || "") === "lf");
  const wait = queueDispatchWaitStatus(row, step, incoming && !packLf ? incoming : null);
  if (wait && (wait.kind === "fly" || wait.kind === "sched" || (wait.kind === "hold" && !packLf))) {
    return wait;
  }
  if (next) {
    const eta = gatherEtaText(next);
    const lack = queueLackText(next, planet.resources);
    const text = eta ? `Zbiera: ${step} · ${eta}` : `Zbiera: ${step}`;
    const tip = [`Następny krok eko: ${step}`, lack, next.wait_for ? `czeka na ${next.wait_for}` : "", next.why || ""]
      .filter(Boolean)
      .join(" · ");
    return queueStatusObj("gather", text, tip, { end: Number(next.start_at) || 0, prefix: `Zbiera: ${step}` });
  }
  if (srow && srow.stop && srow.stop.message) {
    return queueStatusObj("idle", "Bezczynna", String(srow.stop.message));
  }
  return queueStatusObj("idle", "Cel osiągnięty", "Kolejka budowy wolna i nie ma kolejnego zadania w planie.");
}

function yardQueueStatus(planet, pid, ctx) {
  const srow = schedulePlanetRow(ctx.schedule, pid);
  const live = queueLiveRow(planet.ship_queue);
  if (live) {
    const qty = Number(live.quantity || live.qty) || 1;
    const name = queueShortName(live.name || "Satelita", 0, qty);
    const left = queueLeft(live.end);
    const text = left ? `${name} · ${left}` : name;
    return queueStatusObj("run", text, `Stocznia pracuje: ${name}.`, {
      end: Number(live.end) || 0,
      start: Number(live.start) || 0,
      prefix: name,
    });
  }
  if (!store.flag("autobuild_enabled") || !planetBuildOn(pid)) {
    return queueStatusObj("off", "Wyłączona", "Stocznia stoi, bo Autobudowa albo pauza budowy jest wyłączona.");
  }
  const next = nextBuildOrder(srow, "yard") || ((srow && srow.shipyard) || [])[0] || null;
  const satNeed = Number((dispatchRowForQueue(pid, "lf", ctx) || {}).lf_sat_qty) || 0;
  const step = next ? queueShortName(next.name, next.to_level, next.quantity) : satNeed ? `Satelita ×${satNeed}` : "";
  if (satNeed > 0 && !next) {
    return queueStatusObj("hold", `Brak energii (+${satNeed} sat.)`, `FŻ czeka na energię — potrzeba ${satNeed} satelit.`);
  }
  if (next) {
    const eta = gatherEtaText(next);
    const lack = queueLackText(next, planet.resources);
    const text = eta ? `Zbiera: ${step} · ${eta}` : satNeed ? `Czeka: ${step}` : `Zbiera: ${step}`;
    const tip = [`Stocznia: ${step}`, lack, next.why || "", satNeed ? `energia FŻ: +${satNeed} sat.` : ""]
      .filter(Boolean)
      .join(" · ");
    return queueStatusObj(satNeed ? "hold" : "gather", satNeed && !eta ? `Brak energii (+${satNeed} sat.)` : text, tip, {
      end: Number(next.start_at) || 0,
      prefix: satNeed && !eta ? "" : `Zbiera: ${step}`,
    });
  }
  return queueStatusObj("idle", "Bezczynna", "Stocznia wolna i nie ma satelit w planie.");
}

function lfQueueStatus(planet, pid, ctx) {
  const srow = schedulePlanetRow(ctx.schedule, pid);
  const lfPlan = (srow && srow.lf) || ((ctx.schedule && ctx.schedule.lf) || {})[pid] || {};
  const live = queueLiveRow(planet.lf_building_queue) || queueLiveRow(planet.lf_research_queue);
  const tier = lfCurrentTierLabel(planet);
  if (live) {
    const plus = live.to != null && live.from != null ? ` +${Math.max(1, Number(live.to) - Number(live.from || live.to - 1))}` : live.to != null ? ` ${live.to}` : "";
    const name = `${live.name || "FŻ"}${plus}`.replace("  ", " ");
    const short = live.to != null ? `${live.name || "FŻ"} ${live.to}` : String(live.name || "FŻ");
    const left = queueLeft(live.end);
    const text = left ? `${short} · ${left}` : short;
    return queueStatusObj("run", text, `Trwa FŻ: ${name}.`, {
      end: Number(live.end) || 0,
      start: Number(live.start) || 0,
      prefix: short,
      tier,
    });
  }
  if (!planetLfOn(planet)) {
    const why = !store.flag("lf_build_enabled") ? "FŻ OFF" : "Autobudowa FŻ wyłączona na tej planecie";
    return queueStatusObj("off", "Wyłączona", `Formy Życia wyłączone: ${why}.`, { tier });
  }
  if (lfHasNoRace(planet) || String(lfPlan.reason || "") === "no_race") {
    return queueStatusObj("hold", "Brak rasy FŻ", "Na planecie nie wybrano Formy Życia.", { tier });
  }
  const row = dispatchRowForQueue(pid, "lf", ctx);
  const nextBuild = lfPlan.build || null;
  const nextRes = lfPlan.research || null;
  const nextLf = ((srow && srow.lf_buildings) || [])[0] || null;
  const step =
    (nextBuild && (nextBuild.label || nextBuild.name)) ||
    (nextRes && (nextRes.label || nextRes.name)) ||
    (nextLf && (nextLf.label || nextLf.name)) ||
    queuePackStep(row, "");
  const incoming = queueIncoming(ctx.account, pid, planetCoords(planet));
  const lfIncoming = incoming && row && (String(row.pack_kind || "") === "lf" || String(row.lf_label || "").trim());
  const wait = queueDispatchWaitStatus(row, step, lfIncoming ? incoming : null);
  if (wait && (String(row && row.pack_kind) === "lf" || String(row && row.lf_label) || wait.kind === "fly")) {
    wait.tier = tier;
    return wait;
  }
  const satNeed = Number((row && row.lf_sat_qty) || 0);
  if (satNeed > 0 || String((row && row.lf_hold) || "") === "energia") {
    const n = satNeed || 0;
    return queueStatusObj("hold", n ? `Brak energii (+${n} sat.)` : "Brak energii", `Następny krok FŻ ${step || ""} czeka na satelity.`, { tier });
  }
  if (String((row && row.lf_hold) || "") === "limit_fz") {
    return queueStatusObj("hold", step ? `Limit FŻ % → ${step}` : "Limit FŻ %", `Dosył FŻ zatrzymany limitem budżetu. Krok: ${step || "—"}.`, { tier });
  }
  if (step) {
    const cost = nextBuild || nextRes || nextLf || {};
    const lack = queueLackText(cost, planet.resources);
    const eta = gatherEtaText(nextLf);
    const text = eta ? `Zbiera: ${step} · ${eta}` : `Zbiera: ${step}`;
    return queueStatusObj("gather", text, [`Następny krok FŻ: ${step}`, lack].filter(Boolean).join(" · "), {
      end: Number((nextLf && nextLf.start_at) || 0),
      prefix: `Zbiera: ${step}`,
      tier,
    });
  }
  return queueStatusObj("idle", "Cel osiągnięty", "Kolejka FŻ wolna i cele są domknięte.", { tier });
}

function planetCoords(planet) {
  if (!planet) return "";
  if (planet.coords) return String(planet.coords);
  return [planet.galaxy, planet.system, planet.position].join(":");
}

function planetQueueStatuses(pid, ctx) {
  const account = (ctx && ctx.account) || {};
  const planet = accountPlanetById(account, pid) || {};
  const pack = ctx || {};
  return {
    build: buildQueueStatus(planet, pid, pack),
    yard: yardQueueStatus(planet, pid, pack),
    lf: lfQueueStatus(planet, pid, pack),
  };
}

function queueStatusCtx(account, schedule, dispatch) {
  return {
    account: account || store.api.account,
    schedule: schedule || overviewSchedule || planetsSchedule,
    dispatch: dispatch || store.api.dispatch || store.api.dispatch,
  };
}

function queueRowHtml(label, status, extraClass) {
  const st = status || queueStatusObj("idle", "—", "");
  const tier = st.tier ? ` <span class="q-tier">${esc(st.tier)}</span>` : "";
  const etaAttr = st.end ? ` data-ov-end="${esc(String(st.end))}" data-q-eta="1"` : "";
  const bar =
    st.kind === "run"
      ? `<span class="ov-bar-track"><span class="ov-bar-fill is-qrun" data-ov-build-fill data-ov-start="${esc(String(st.start || 0))}" data-ov-end="${esc(String(st.end || 0))}"></span></span>`
      : "";
  return (
    `<div class="ov-q is-${esc(st.kind)}${extraClass ? " " + extraClass : ""}" data-tip="${esc(st.tip || st.text)}">` +
    `<span class="ov-q-k">${esc(label)}${tier}</span>` +
    `<span class="ov-q-v"${etaAttr}${st.prefix ? ` data-q-prefix="${esc(st.prefix)}"` : ""}${st.step ? ` data-q-step="${esc(st.step)}"` : ""}>${esc(st.text)}</span>` +
    bar +
    `</div>`
  );
}

function planetQueuePillsHtml(pid, ctx) {
  const st = planetQueueStatuses(pid, ctx || queueStatusCtx());
  const pill = (lab, row) =>
    `<span class="dispatch-pill is-${esc(row.kind === "run" ? "now" : row.kind === "fly" ? "fly" : row.kind === "sched" ? "sched" : row.kind === "hold" ? "hold" : row.kind === "off" || row.kind === "idle" ? "idle" : "gather")}" data-tip="${esc(row.tip || row.text)}">${esc(lab)}: ${esc(row.text)}</span>`;
  return `<div class="planet-q-pills">${pill("Budowa", st.build)}${pill("Stocznia", st.yard)}${pill("FŻ", st.lf)}</div>`;
}

let overviewSchedule = null;
let overviewGridSig = "";
let overviewPullSoft = null;
let overviewPullSchedule = null;
let overviewTick = null;
let overviewScheduleAt = 0;

function overviewWatchPlanets() {
  const payload = store.api.planets;
  const list = Array.isArray(payload)
    ? payload
    : Array.isArray(payload && payload.planets)
      ? payload.planets
      : [];
  if (list.length) return list;
  if (rightRailPlanets.length) return rightRailPlanets;
  return [];
}

function overviewFindMoon(moonId) {
  const id = String(moonId || "");
  if (!id) return null;
  for (const p of overviewWatchPlanets()) {
    if (p && p.moon && String(p.moon.planet_id || "") === id) {
      return { moon: p.moon, parent: p };
    }
  }
  return null;
}

function overviewMoonLabel(moonId) {
  const hit = overviewFindMoon(moonId);
  if (!hit) return String(moonId || "?");
  const name = hit.moon.name || hit.parent.name || "Księżyc";
  const coords = hit.moon.coords || hit.parent.coords || "?";
  return `${name} [${coords}]`;
}

function overviewFillClass(pct) {
  const shown = Math.round(Number(pct) || 0);
  if (shown >= 95) return " is-hot";
  if (shown >= 80) return " is-warn";
  return "";
}

function overviewResPct(value, cap) {
  const max = Number(cap) || 0;
  if (max <= 0) return 0;
  return Math.max(0, Math.min(100, (Number(value) || 0) / max * 100));
}

function overviewLayoutForCount(n) {
  const count = Math.max(0, Number(n) || 0);
  if (count <= 4) return { cols: 2, rows: Math.max(1, Math.ceil(count / 2) || 1), fit: true };
  if (count <= 6) return { cols: 3, rows: 2, fit: true };
  if (count <= 9) return { cols: 3, rows: 3, fit: true };
  if (count <= 12) return { cols: 4, rows: 3, fit: true };
  return { cols: 4, rows: 0, fit: false };
}

function applyOverviewGridLayout() {
  const grid = document.getElementById("overview-grid");
  if (!grid) return;
  const n = grid.querySelectorAll(".ov-tile").length;
  const narrow = window.innerWidth < 1100;
  const layout = overviewLayoutForCount(n);
  grid.style.setProperty("--ov-cols", String(layout.cols));
  grid.style.setProperty("--ov-rows", String(layout.rows || 1));
  grid.classList.toggle("is-fit", !narrow && layout.fit);
  grid.classList.toggle("is-scroll", narrow || !layout.fit);
}

function overviewResearchInfo() {
  const queue = (store.api.account && store.api.account.research_queue) || [];
  if (queue.length) {
    const row = queue[0] || {};
    return {
      name: row.name || gameItemName(row.id) || "Badanie",
      to: row.to,
      end: Number(row.end) || 0,
    };
  }
  const sch = overviewSchedule && overviewSchedule.research;
  const job = sch && sch.job;
  if (job && !sch.idle) {
    let end = 0;
    const remain = Number(sch.remain_s) || 0;
    const fetchedAt = overviewScheduleAt ? overviewScheduleAt / 1000 : Date.now() / 1000;
    if (remain > 0) end = fetchedAt + remain;
    else if (Number(sch.research_blocked_until) > Date.now() / 1000) {
      end = Number(sch.research_blocked_until);
    }
    return {
      name: job.name || gameItemName(job.id) || "Badanie",
      to: job.to,
      end,
    };
  }
  return null;
}

function overviewHasAttack() {
  const eb = store.api.status && store.api.status.eventbox;
  if (eb && (Number(eb.hostile) > 0 || eb.alert_mode)) return true;
  const trips = (store.api.fleets && store.api.fleets.trips) || (store.api.fleets && store.api.fleets.trips) || [];
  return trips.some((t) => String(t.relation || "") === "hostile");
}

function renderOverviewEmpireBar() {
  const bar = document.getElementById("overview-empire-bar");
  if (!bar) return;
  const account = store.api.account || {};
  const hubId = String(account.active_hub_id || "");
  const stock = ((account.moon_stocks || {})[hubId]) || {};
  const ships = stock.ships || {};
  const mt = ships["202"] != null ? ships["202"] : ships[202];
  const dt = ships["203"] != null ? ships["203"] : ships[203];
  const fsId = String(account.hub_fs_target_id || "");
  const fsEta = Number(account.hub_fs_eta_ts) || 0;
  const fsLive = fsId && fsEta > Date.now() / 1000;
  const fsHtml = fsLive
    ? `<span class="fs-flight" data-ov-end="${esc(String(fsEta))}">FS W LOCIE → ${esc(overviewMoonLabel(fsId))} za ${esc(shortRailEta(fsEta))}</span>`
    : "";

  const fleets = store.api.fleets || store.api.fleets || {};
  const c = fleets.counts || {};
  const fUsed = Number(c.fleet_used) || 0;
  const fMax = Number(c.fleet_max) || 0;
  const expoN = Number(c.expedition_used != null ? c.expedition_used : c.own_expo) || 0;
  const transN = Number(c.own_transport) || 0;
  const research = overviewResearchInfo();
  let researchEnd = 0;
  if (research) {
    researchEnd = Number(research.end) || 0;
  }

  const attack = overviewHasAttack();
  const hubName = hubId ? overviewMoonLabel(hubId) : "brak";
  const hubStock = hubId
    ? `${fmtShortRes(stock.metal)} / ${fmtShortRes(stock.crystal)} / ${fmtShortRes(stock.deuterium)} · DT ${fmtShortRes(dt)} / MT ${fmtShortRes(mt)}`
    : "—";
  bar.innerHTML =
    `<div class="ov-bar">` +
    `<div class="ov-pill ov-pill-hub">` +
    `<span class="k">HUB</span>` +
    `<span class="v">${esc(hubName)}</span>` +
    `<span class="s">${esc(hubStock)}</span>` +
    fsHtml +
    `</div>` +
    `<div class="ov-pill">` +
    `<span class="k">FLOTY</span>` +
    `<span class="v">${esc(fMax > 0 ? `${fUsed}/${fMax}` : String(fUsed))}</span>` +
    `<span class="s">ekspo ${esc(String(expoN))} · transport ${esc(String(transN))}</span>` +
    `</div>` +
    `<div class="ov-pill" data-ov-research="1"${researchEnd ? ` data-ov-end="${esc(String(researchEnd))}"` : ""}>` +
    `<span class="k">BADANIE</span>` +
    `<span class="v">${esc(research ? `${research.name}${research.to != null ? " " + research.to : ""}` : "Brak")}</span>` +
    `<span class="s">${esc(researchEnd > Date.now() / 1000 ? shortRailEta(researchEnd) : research ? "w toku" : "—")}</span>` +
    `</div>` +
    `<span class="ov-fs-pill ${attack ? "is-alert" : "is-ok"}">${attack ? "ATAK!" : "FS OK"}</span>` +
    `</div>`;
}

function overviewShortBuildName(name, to, qty) {
  let n = String(name || "cel");
  n = n.replace("Laboratorium badawcze", "Lab");
  n = n.replace("Kopalnia metalu", "Kopalnia M");
  n = n.replace("Kopalnia kryształu", "Kopalnia K");
  n = n.replace("Ekstraktor deuteru", "Ekstraktor D");
  n = n.replace("Satelita słoneczny", "Satelita");
  n = n.replace("Fabryka nanitów", "Nanity");
  n = n.replace("Fabryka robotów", "Roboty");
  n = n.replace("Elektrownia słoneczna", "Elektrownia");
  const q = Number(qty) || 0;
  const level = Number(to);
  if (q > 1) return `${n} ×${q}`;
  if (q === 1 && !(level > 0)) return `${n} ×1`;
  if (level > 0) return `${n} ${level}`;
  return n;
}

function overviewNextSteps(planet, queue) {
  const out = [];
  const seen = new Set();
  const push = (label) => {
    if (!label || seen.has(label) || out.length >= 3) return;
    seen.add(label);
    out.push(label);
  };
  for (let i = 1; i < queue.length; i++) {
    const row = queue[i] || {};
    push(overviewShortBuildName(row.name, row.to, row.quantity));
  }
  const pid = String((planet && planet.id) || "");
  const row = overviewSchedule && overviewSchedule.planets && overviewSchedule.planets[pid];
  const orders = (row && row.orders) || [];
  const currentName = queue[0] ? String(queue[0].name || "") : "";
  const currentTo = queue[0] ? Number(queue[0].to) || 0 : 0;
  for (const order of orders) {
    if (!order || String(order.kind || "building") === "gap") continue;
    if (
      currentName &&
      String(order.name || "") === currentName &&
      Number(order.to_level) === currentTo
    ) {
      continue;
    }
    push(overviewShortBuildName(order.name, order.to_level, order.quantity));
  }
  return out;
}

function overviewTileHtml(watchPlanet) {
  const pid = String(watchPlanet.planet_id || watchPlanet.id || "");
  const planet = accountPlanetById(store.api.account, pid) || {};
  const coords = watchPlanet.coords || [planet.galaxy, planet.system, planet.position].join(":");
  const res = planet.resources || {};
  const storage = planet.storage || {};
  const queue = Array.isArray(planet.build_queue) ? planet.build_queue : [];
  const moon = watchPlanet.moon;
  const mid = moon ? String(moon.planet_id || "") : "";
  const hubId = String((store.api.account && store.api.account.active_hub_id) || "");
  const paused = !planetBuildOn(pid) || !planetDispatchOn(pid) || !planetLfOn(planet);
  const img = watchPlanet.img
    ? `<img src="${esc(watchPlanet.img)}" alt="" loading="lazy" referrerpolicy="no-referrer" />`
    : `<span class="ov-ph" aria-hidden="true"></span>`;
  let moonHtml = "";
  if (moon && mid) {
    const moonImg = moon.img
      ? `<img src="${esc(moon.img)}" alt="" loading="lazy" referrerpolicy="no-referrer" />`
      : `<span class="ov-ph" aria-hidden="true"></span>`;
    moonHtml =
      `<span class="ov-moon" title="Księżyc">` +
      moonImg +
      (hubId && hubId === mid ? `<span class="ov-moon-hub">HUB</span>` : "") +
      `</span>`;
  }
  const bars = [
    ["metal", "M", "is-metal"],
    ["crystal", "K", "is-crystal"],
    ["deuterium", "D", "is-deut"],
  ]
    .map(([key, lab, cls]) => {
      const val = Number(res[key]) || 0;
      const cap = Number(storage[key]) || 0;
      const pct = overviewResPct(val, cap);
      return (
        `<div class="ov-res-row ${cls}" data-ov-res="${esc(pid)}-${key}">` +
        `<span class="lab">${lab}</span>` +
        `<span class="ov-bar-track"><span class="ov-bar-fill is-${cls.replace("is-", "")}${overviewFillClass(pct)}" data-ov-fill style="width:${pct.toFixed(1)}%"></span></span>` +
        `<span class="pct" data-ov-res-val>${esc(fmtShortRes(val))} · ${Math.round(pct)}%</span>` +
        `</div>`
      );
    })
    .join("");

  const qstat = planetQueueStatuses(pid, queueStatusCtx(store.api.account, overviewSchedule, store.api.dispatch));
  const q0 = queue[0] || {};
  const qStart = Number(q0.start_at || q0.start) || 0;
  const qEnd = Number(q0.end_at || q0.end) || 0;
  const barHtml = qEnd > 0 ? timebarHtml(qStart, qEnd, "var(--crystal)") : "";
  const buildHtml =
    `<div class="ov-queues">` +
    barHtml +
    queueRowHtml("Budowa", qstat.build) +
    queueRowHtml("Stocznia", qstat.yard) +
    queueRowHtml("FŻ", qstat.lf) +
    `</div>`;
  const hourly = planet.hourly || planet.production || {};
  const effective = planet.effective || {};
  const prod = {
    metal: effective.metal != null ? effective.metal : hourly.metal,
    crystal: effective.crystal != null ? effective.crystal : hourly.crystal,
    deuterium: effective.deuterium != null ? effective.deuterium : hourly.deuterium,
  };
  const prodLineTxt = `/h ${fmtShortRes(prod.metal)} / ${fmtShortRes(prod.crystal)} / ${fmtShortRes(prod.deuterium)}`;
  const flight = pendingHubFlight(store.api.account, pid, coords);
  let hubPill = "";
  if (flight) {
    const eta = shortRailEta(flight.eta || flight.at);
    hubPill =
      `<span class="ov-hub-pill" data-ov-hub-eta="${esc(pid)}" data-ov-end="${esc(String(flight.eta || flight.at || 0))}">` +
      `↓ Hub: ${esc(fmtShortRes(flight.metal))} M · ${esc(fmtShortRes(flight.crystal))} K` +
      (eta ? ` • za ${esc(eta)}` : "") +
      `</span>`;
  }
  const nextPack = nextDispatchForPlanet(pid);
  let dispatchHtml = "";
  if (nextPack) {
    const dep = nextPack.dep;
    const at = nextPack.at;
    const txt =
      dep > Date.now() / 1000
        ? `dosył: wylot ${clock(dep)} za ${dur(dep - Date.now() / 1000)}`
        : `dosył: lądowanie ${clock(at)} za ${dur(Math.max(0, at - Date.now() / 1000))}`;
    dispatchHtml =
      `<span class="ov-dispatch" data-ov-dispatch-at="${esc(String(at))}" data-ov-dispatch-dep="${esc(String(dep))}">` +
      `${esc(txt)}</span>`;
  }
  const readHtml = overviewReadHtml(planet);

  return (
    `<article class="ov-tile${paused ? " is-paused" : ""}" data-ov-planet="${esc(pid)}" role="button" tabindex="0">` +
    `<div class="ov-tile-head">` +
    img +
    `<span class="ov-tile-id"><span class="ov-tile-name">${esc(watchPlanet.name || planet.name || "?")}</span>` +
    `<span class="ov-tile-coords">[${esc(coords || "?")}]</span></span>` +
    `<span class="ov-tile-acts">` +
    moonHtml +
    `<button type="button" class="ov-mini-btn${ovToggleState(store.flag("autobuild_enabled"), planetBuildOn(pid))}" data-ov-pause-build="${esc(pid)}" data-tip="${esc(ovToggleTip("Budowa", store.flag("autobuild_enabled"), planetBuildOn(pid), "Autobudowa wyłączona globalnie"))}">Budowa</button>` +
    `<button type="button" class="ov-mini-btn${ovToggleState(store.flag("dispatch_enabled"), planetDispatchOn(pid))}" data-ov-pause-dispatch="${esc(pid)}" data-tip="${esc(ovToggleTip("Dosył", store.flag("dispatch_enabled"), planetDispatchOn(pid), "Dosył wyłączony globalnie"))}">Dosył</button>` +
    `<button type="button" class="ov-mini-btn${ovToggleState(store.flag("lf_build_enabled"), !!(planet && planet.lf_autobuild))}" data-ov-pause-lf="${esc(pid)}" data-tip="${esc(ovToggleTip("FŻ", store.flag("lf_build_enabled"), !!(planet && planet.lf_autobuild), "Formy Życia wyłączone globalnie"))}">FŻ</button>` +
    `<button type="button" class="ov-mini-btn ov-chart-btn" data-ov-chart="${esc(pid)}" data-tip="Wykres planety">📈</button>` +
    `</span></div>` +
    `<div class="ov-res">${bars}</div>` +
    buildHtml +
    `<div class="ov-tile-foot"><span class="ov-prod">${esc(prodLineTxt)}</span>${hubPill}${dispatchHtml}${readHtml}</div>` +
    `</article>`
  );
}

function overviewGridSignature(planets) {
  return planets
    .map((p) => {
      const pid = String(p.planet_id || "");
      const moon = p.moon || {};
      const planet = accountPlanetById(store.api.account, pid) || {};
      const q = (planet.build_queue || [])[0] || {};
      const sq = (planet.ship_queue || [])[0] || {};
      const lq = (planet.lf_building_queue || [])[0] || {};
      const st = planetQueueStatuses(pid, queueStatusCtx(store.api.account, overviewSchedule, store.api.dispatch));
      const hubId = String((store.api.account && store.api.account.active_hub_id) || "");
      const mid = String(moon.planet_id || "");
      const isHub = hubId && (hubId === mid || hubId === pid) ? "1" : "0";
      return [
        pid,
        p.name,
        p.coords,
        p.img,
        mid,
        moon.img || "",
        isHub,
        planetBuildOn(pid) ? "1" : "0",
        planetDispatchOn(pid) ? "1" : "0",
        planet.lf_autobuild ? "1" : "0",
        store.flag("autobuild_enabled") ? "1" : "0",
        store.flag("dispatch_enabled") ? "1" : "0",
        store.flag("lf_build_enabled") ? "1" : "0",
        q.name || "",
        q.to || "",
        q.end || "",
        sq.name || "",
        sq.end || "",
        lq.name || "",
        lq.end || "",
        st.build.kind,
        st.build.tip,
        st.yard.kind,
        st.yard.tip,
        st.lf.kind,
        st.lf.tip,
      ].join(":");
    })
    .join("|");
}

function patchOverviewTiles() {
  const grid = document.getElementById("overview-grid");
  if (!grid) return;
  for (const watch of overviewWatchPlanets().filter((p) => !p.is_moon)) {
    const pid = String(watch.planet_id || "");
    const planet = accountPlanetById(store.api.account, pid);
    if (!planet) continue;
    const res = planet.resources || {};
    const storage = planet.storage || {};
    for (const key of ["metal", "crystal", "deuterium"]) {
      const row = grid.querySelector(`[data-ov-res="${pid}-${key}"]`);
      if (!row) continue;
      const val = Number(res[key]) || 0;
      const pct = overviewResPct(val, storage[key]);
      const fill = row.querySelector("[data-ov-fill]");
      const lab = row.querySelector("[data-ov-res-val]");
      if (fill) {
        fill.style.width = `${pct.toFixed(1)}%`;
        fill.className =
          "ov-bar-fill is-" + (key === "deuterium" ? "deut" : key) + overviewFillClass(pct);
      }
      if (lab) lab.textContent = `${fmtShortRes(val)} · ${Math.round(pct)}%`;
    }
    const tile = grid.querySelector(`[data-ov-planet="${pid}"]`);
    if (tile) tile.classList.toggle("is-paused", !planetBuildOn(pid) || !planetDispatchOn(pid));
  }
}

function renderOverviewGrid() {
  const grid = document.getElementById("overview-grid");
  if (!grid) return;
  const planets = overviewWatchPlanets().filter((p) => !p.is_moon);
  if (!planets.length) {
    grid.innerHTML = '<p class="fleets-empty">Brak planet</p>';
    overviewGridSig = "";
    return;
  }
  const sig = overviewGridSignature(planets);
  if (sig !== overviewGridSig) {
    overviewGridSig = sig;
    grid.innerHTML = planets.map((p) => overviewTileHtml(p)).join("");
  } else {
    patchOverviewTiles();
  }
  applyOverviewGridLayout();
  grid.classList.toggle("is-compact", planets.length >= 7);
  tickOverviewEtas();
}

function tickOverviewEtas() {
  if (!isOverviewTab()) return;
  const now = Date.now() / 1000;
  document.querySelectorAll("#pane-overview [data-ov-end]").forEach((el) => {
    const end = Number(el.getAttribute("data-ov-end") || 0);
    if (!(end > 0)) return;
    const left = shortRailEta(end);
    if (el.hasAttribute("data-ov-research") || el.classList.contains("fs-flight")) {
      const k = el.querySelector(".k");
      if (el.classList.contains("fs-flight")) {
        const label = el.textContent.replace(/\sza\s.*$/, "");
        el.textContent = left ? `${label} za ${left}` : label;
      } else if (k) {
        const info = overviewResearchInfo();
        const v = el.querySelector(".v");
        const s = el.querySelector(".s");
        if (!info) {
          if (v) v.textContent = "Brak";
          if (s) s.textContent = "—";
        } else {
          if (v) v.textContent = `${info.name}${info.to != null ? " " + info.to : ""}`;
          if (s) s.textContent = left || "w toku";
        }
      }
      return;
    }
    if (el.hasAttribute("data-ov-build-eta") || el.hasAttribute("data-q-eta")) {
      const prefix = el.getAttribute("data-q-prefix") || "";
      if (prefix === "Dolot w drodze") {
        const step = el.getAttribute("data-q-step") || "";
        el.textContent = left
          ? `Dolot w drodze · ${left}${step ? ` → ${step}` : ""}`
          : `Dolot w drodze${step ? ` → ${step}` : ""}`;
      } else if (prefix) {
        el.textContent = left ? `${prefix} · ${left}` : prefix;
      }
      return;
    }
    if (el.hasAttribute("data-ov-hub-eta")) {
      const pid = el.getAttribute("data-ov-hub-eta");
      const flight = pendingHubFlight(store.api.account, pid, "");
      if (!flight) return;
      el.textContent =
        `↓ Hub: ${fmtShortRes(flight.metal)} M · ${fmtShortRes(flight.crystal)} K` +
        (left ? ` • za ${left}` : "");
    }
  });
  document.querySelectorAll("[data-ov-build-fill]").forEach((el) => {
    const start = Number(el.getAttribute("data-ov-start") || 0);
    const end = Number(el.getAttribute("data-ov-end") || 0);
    let pct = 0;
    if (end > start && start > 0) {
      pct = Math.max(0, Math.min(100, ((now - start) / (end - start)) * 100));
    } else if (end > now) {
      pct = 8;
    }
    el.style.width = `${pct.toFixed(1)}%`;
  });
  const pill = document.querySelector("#overview-empire-bar .ov-fs-pill");
  if (pill) {
    const attack = overviewHasAttack();
    pill.classList.toggle("is-alert", attack);
    pill.classList.toggle("is-ok", !attack);
    pill.textContent = attack ? "ATAK!" : "FS OK";
  }
}

const EVENT_ICON = {
  fs: "fs",
  "zbiórka": "moon",
  "dosył": "dosyl",
  ekspedycja: "expo",
  budowa: "build",
  "fż": "lf",
  badanie: "res",
  magazyn: "planet",
};

function renderCoDalej(rows) {
  const list = document.getElementById("overview-next-list");
  if (!list) return;
  const items = (Array.isArray(rows) ? rows : []).slice(0, 5);
  if (!items.length) {
    list.innerHTML = `<li class="muted">Brak zdarzeń w najbliższych 48 h</li>`;
    return;
  }
  list.innerHTML = items
    .map((row, i) => {
      const kind = String(row.kind || "");
      const at = Number(row.at) || 0;
      const left = at - Date.now() / 1000;
      const icon = typeof iconSvg === "function" ? iconSvg(EVENT_ICON[kind] || "clock", 16) : "";
      return (
        `<li data-next="${i}">` +
        `<span class="en-ico kind-${esc(kind)}">${icon}</span>` +
        `<span class="en-at kind-${esc(kind)}">${esc(clock(at))}</span>` +
        `<span class="en-what">${esc(row.what || "")}` +
        (row.goal ? ` <span class="en-goal">· ${esc(row.goal)}</span>` : "") +
        `</span>` +
        `<span class="en-eta" data-next-eta="${esc(String(at))}">${left > 0 ? "za " + esc(dur(left)) : "gotowe"}</span>` +
        `</li>`
      );
    })
    .join("");
}

function tickCoDalej() {
  document.querySelectorAll("#overview-next-list [data-next-eta]").forEach((el) => {
    const at = Number(el.getAttribute("data-next-eta") || 0);
    const left = at - Date.now() / 1000;
    el.textContent = left > 0 ? "za " + dur(left) : "gotowe";
  });
}

function nextDispatchForPlanet(pid) {
  const packs = (store.api.account && store.api.account.dispatch_packs) || [];
  const want = String(pid || "");
  let best = null;
  for (const pack of packs) {
    if (String(pack.planet_id || "") !== want) continue;
    const dep = Number(pack.dep_at) || 0;
    const arr = Number(pack.arr_at) || 0;
    const at = dep > Date.now() / 1000 ? dep : arr;
    if (!(at > 0)) continue;
    if (!best || at < best.at) best = { pack, at, dep, arr };
  }
  return best;
}

function overviewReadHtml(planet) {
  const at = Number((planet && (planet.res_read_at || planet.resources_at)) || 0);
  if (!(at > 0)) return `<span class="ov-read">odczyt —</span>`;
  const stale = Date.now() / 1000 - at > 3600;
  return (
    `<span class="ov-read${stale ? " is-stale" : ""}" data-ov-read="${esc(String(at))}">` +
    `odczyt ${esc(clock(at))} · ${esc(ago(at))}</span>`
  );
}

function tickPageClock() {
  tickTimebars();
  tickUpcomingEtas();
  tickCoDalej();
  tickOverviewEtas();
  document.querySelectorAll("[data-ov-read]").forEach((el) => {
    const at = Number(el.getAttribute("data-ov-read") || 0);
    if (!(at > 0)) return;
    el.textContent = `odczyt ${clock(at)} · ${ago(at)}`;
    el.classList.toggle("is-stale", Date.now() / 1000 - at > 3600);
  });
  document.querySelectorAll("[data-ov-dispatch-at]").forEach((el) => {
    const at = Number(el.getAttribute("data-ov-dispatch-at") || 0);
    const dep = Number(el.getAttribute("data-ov-dispatch-dep") || 0);
    if (dep > Date.now() / 1000) {
      el.textContent = `dosył: wylot ${clock(dep)} za ${dur(dep - Date.now() / 1000)}`;
    } else if (at > Date.now() / 1000) {
      el.textContent = `dosył: lądowanie ${clock(at)} za ${dur(at - Date.now() / 1000)}`;
    }
  });
  if (typeof tickResearchQueueCard === "function") tickResearchQueueCard();
  if (typeof tickFsCardEtas === "function") tickFsCardEtas();
}

function renderOverview() {
  renderOverviewEmpireBar();
  renderCoDalej((store.api.events && store.api.events.events) || []);
  renderOverviewGrid();
}

async function refreshOverviewData({ withSchedule = false } = {}) {
  try {
    const jobs = [
      fetch("/api/planets", { cache: "no-store" }).then((r) => r.json()),
      fetch("/api/account", { cache: "no-store" }).then((r) => r.json()),
      fetch("/api/fleets", { cache: "no-store" }).then((r) => r.json()),
      fetch("/api/events", { cache: "no-store" }).then((r) => r.json()),
    ];
    if (withSchedule) {
      jobs.push(fetch("/api/account/schedule?limit=10", { cache: "no-store" }).then((r) => r.json()));
      jobs.push(fetch("/api/account/dispatch", { cache: "no-store" }).then((r) => r.json()));
    }
    const out = await Promise.all(jobs);
    store.api.planets = out[0] || {};
    store.api.account = out[1] || {};
    store.api.fleets = out[2] || {};
    store.api.events = out[3] || {};
    if (withSchedule) {
      overviewSchedule = out[4] || overviewSchedule;
      store.api.schedule = overviewSchedule;
      store.api.dispatch = out[5] || store.api.dispatch;
      overviewScheduleAt = Date.now();
    }
    if (isOverviewTab()) renderOverview();
  } catch (_) {
    /* Overview dociągnie dane przy kolejnym obiegu */
  }
}

function stopOverviewPulls() {
  if (overviewPullSoft) {
    overviewPullSoft();
    overviewPullSoft = null;
  }
  if (overviewPullSchedule) {
    overviewPullSchedule();
    overviewPullSchedule = null;
  }
}

async function openOverviewTab() {
  const needSchedule = !overviewSchedule || Date.now() - overviewScheduleAt > 15000;
  await refreshOverviewData({ withSchedule: needSchedule });
  if (!overviewPullSoft) {
    overviewPullSoft = startSerialPoll(() => {
      if (isOverviewTab()) return refreshOverviewData({ withSchedule: false });
    }, 5000);
  }
  if (!overviewPullSchedule) {
    overviewPullSchedule = startSerialPoll(() => {
      if (isOverviewTab()) return refreshOverviewData({ withSchedule: true });
    }, 15000);
  }
}

async function openChartsForPlanet(planetId) {
  const pid = String(planetId || "");
  if (!pid) return;
  planetsObjectsMoonId = "";
  planetsFollowActive = false;
  planetsSelectedId = pid;
  planetsObjectsSelectedId = pid;
  showTab("planets");
}

document.getElementById("overview-grid").addEventListener("click", (ev) => {
  const pauseBuild = ev.target.closest("[data-ov-pause-build]");
  if (pauseBuild) {
    ev.preventDefault();
    ev.stopPropagation();
    const id = String(pauseBuild.getAttribute("data-ov-pause-build") || "");
    if (!id) return;
    const paused = store.pausedIds("autobuild");
    if (planetBuildOn(id)) paused.add(id);
    else paused.delete(id);
    patchSettings({ autobuild_paused_planets: Array.from(paused) });
    overviewGridSig = "";
    renderOverviewGrid();
    return;
  }
  const pauseLf = ev.target.closest("[data-ov-pause-lf]");
  if (pauseLf) {
    ev.preventDefault();
    ev.stopPropagation();
    const id = String(pauseLf.getAttribute("data-ov-pause-lf") || "");
    if (!id) return;
    const planet = accountPlanetById(store.api.account, id) || {};
    const next = !planet.lf_autobuild;
    patchLfGoals({ action: "save", planet_id: id, lf_autobuild: next }).then(() => {
      if (store.api.account) {
        const live = accountPlanetById(store.api.account, id);
        if (live) live.lf_autobuild = next;
      }
      overviewGridSig = "";
      renderOverviewGrid();
    });
    return;
  }
  const pauseDispatch = ev.target.closest("[data-ov-pause-dispatch]");
  if (pauseDispatch) {
    ev.preventDefault();
    ev.stopPropagation();
    const id = String(pauseDispatch.getAttribute("data-ov-pause-dispatch") || "");
    if (!id) return;
    const paused = store.pausedIds("dispatch");
    if (planetDispatchOn(id)) paused.add(id);
    else paused.delete(id);
    patchSettings({ dispatch_paused_planets: Array.from(paused) });
    overviewGridSig = "";
    renderOverviewGrid();
    return;
  }
  const chartBtn = ev.target.closest("[data-ov-chart]");
  if (chartBtn) {
    ev.preventDefault();
    ev.stopPropagation();
    openChartsForPlanet(chartBtn.getAttribute("data-ov-chart"));
    return;
  }
  const tile = ev.target.closest("[data-ov-planet]");
  if (!tile) return;
  const pid = String(tile.getAttribute("data-ov-planet") || "");
  if (!pid) return;
  planetsObjectsMoonId = "";
  planetsObjectsSelectedId = pid;
  showTab("planets");
  ensurePlanetsObjectTab().then(() => selectPlanetsObject(pid));
});

bindUiTips();
fillIcons();
store._saveHint = settingsHint;
  store.subscribe((_s, reason) => {
  if (reason !== "settings") return;
  researchPlanetId = String(store.settings.research_lab_planet_id || researchPlanetId || "");
  fillResearchLabSelect();
  syncContinuousFsUi();
  syncDiscordLogsTarget();
  fillContinuousFsMoonSelects();
  if (isOverviewTab()) {
    overviewGridSig = "";
    renderOverviewGrid();
  }
  refreshRightPlanetsRail();
  if (activeTab === "fs") {
    fsCardSig = "";
    refreshFsCard();
  }
});
bindSettingsAutosave();
loadSettings().then(() => {
  refreshPlanets();
  refreshRightPlanetsRail();
  if (isOverviewTab()) openOverviewTab();
});
showTab(readSavedTab());
refreshStatus();
refreshFleets();
refreshPlanets();
refreshRightPlanetsRail();
refreshLogsBadge();
store.startPolling(10000);
startPageClock();
startSerialPoll(refreshStatus, 1000);
startSerialPoll(refreshFleets, 1000);
startSerialPoll(refreshPlanets, 1000);
startSerialPoll(refreshRightPlanetsRail, 1000);
startSerialPoll(refreshLogsBadge, 10000);
startSerialPoll(() => {
  if (activeTab === "dispatch") return refreshDispatch();
}, 2000);
startSerialPoll(() => {
  if (activeTab === "fs") return refreshFsCard();
}, 2000);

const logsBtn = document.getElementById("btn-logs");
if (logsBtn) {
  logsBtn.addEventListener("click", () => {
    if (logsDrawerOpen) closeLogs();
    else openLogs();
  });
}
const logsCloseBtn = document.getElementById("logs-close");
if (logsCloseBtn) logsCloseBtn.addEventListener("click", () => closeLogs());
const settingsBtn = document.getElementById("btn-settings");
if (settingsBtn) settingsBtn.addEventListener("click", () => showTab("settings"));
document.addEventListener("keydown", (ev) => {
  if (ev.key === "Escape" && logsDrawerOpen) closeLogs();
});
const calcMore = document.getElementById("calc-more");
if (calcMore) {
  calcMore.addEventListener("toggle", () => {
    if (calcMore.open) openCalc();
  });
}

function fleetViewMode() {
  const saved = localStorage.getItem("ogame-fleet-view");
  return saved === "minimalny" ? "minimalny" : "klasyczny";
}

function setFleetViewMode(mode) {
  const next = mode === "minimalny" ? "minimalny" : "klasyczny";
  localStorage.setItem("ogame-fleet-view", next);
  document.querySelectorAll("[data-fleet-mode]").forEach((btn) => {
    btn.classList.toggle("is-on", btn.getAttribute("data-fleet-mode") === next);
  });
  if (store.api.fs) renderFsTab(store.api.fs);
}

function hideMaxResearch() {
  const raw = localStorage.getItem("ogame-hide-research-max");
  if (raw == null) return true;
  return raw !== "0";
}

function atHtml(ts, sec) {
  const n = Number(ts);
  if (!n) return "—";
  const rem = n - Date.now() / 1000;
  return `<b>${esc(clock(n, !!sec))}</b> <span class="muted">${rem > 0 ? "za " + esc(dur(rem)) : "już"}</span>`;
}

function readHtml(ts) {
  const n = Number(ts);
  if (!n) return `<span class="read-at">odczyt —</span>`;
  const stale = Date.now() / 1000 - n > 3600;
  return `<span class="read-at${stale ? " is-stale" : ""}">odczyt ${esc(clock(n))} · ${esc(ago(n))}</span>`;
}

function kvHtml(k, v) {
  return `<div class="kv-row"><span class="k">${esc(k)}</span><span class="v">${v}</span></div>`;
}

function resChipsHtml(m, k, d) {
  return (
    `<div class="res-chips">` +
    `<span class="res-chip m"><b>M</b>${esc(fmtShortRes(m))}</span>` +
    `<span class="res-chip k"><b>K</b>${esc(fmtShortRes(k))}</span>` +
    `<span class="res-chip d"><b>D</b>${esc(fmtShortRes(d))}</span>` +
    `</div>`
  );
}

function miniResHtml(m, k, d) {
  const bits = [];
  if (Number(m) > 0) bits.push(`<span><b class="res-m">M</b> ${esc(fmtShortRes(m))}</span>`);
  if (Number(k) > 0) bits.push(`<span><b class="res-k">K</b> ${esc(fmtShortRes(k))}</span>`);
  if (Number(d) > 0) bits.push(`<span><b class="res-d">D</b> ${esc(fmtShortRes(d))}</span>`);
  return `<span class="mini-res">${bits.join("")}</span>`;
}

function dispatchRowBodyHtml(d, fallbackWhat) {
  const row = d || {};
  const dest = String(row.planet || row.to || "").trim();
  return (
    escText((row.from || "hub") + " → " + (dest || "—") + " ") +
    miniResHtml(row.metal, row.crystal, row.deuterium) +
    (row.step || fallbackWhat ? ` · ${escText(row.step || fallbackWhat)}` : "") +
    (row.dep_at ? ` · wylot ${escText(clock(row.dep_at))}` : "") +
    (row.status ? ` · ${escText(row.status)}` : "")
  );
}

function dispatchWaitLeftText(sec) {
  const total = Math.max(0, Math.round(Number(sec) || 0));
  const h = Math.floor(total / 3600);
  const m = Math.floor((total % 3600) / 60);
  if (h > 0) return `${h} h ${String(m).padStart(2, "0")} min`;
  if (m > 0) return `${m} min`;
  return `${total} s`;
}

function dispatchHubLineHtml(hub) {
  if (!hub || !(hub.id || hub.name)) return `<p class="fleets-empty">Brak huba</p>`;
  const flying = !!hub.flying;
  const name = String((flying && hub.dest_name) || hub.name || hub.dest_name || "hub").trim();
  const land = Number(hub.land_at) || 0;
  let when = "teraz";
  if (flying && land > 0) {
    const left = Math.max(0, land - Date.now() / 1000);
    when = `od ${clock(land)} (za ${dispatchWaitLeftText(left)})`;
  } else if (flying) {
    when = "w drodze";
  }
  return (
    `<div class="dispatch-hub-one">Hub ${esc(name)} · ${esc(when)} · ` +
    `<span class="res-m">M ${esc(fmtShortRes(hub.metal))}</span> · ` +
    `<span class="res-k">K ${esc(fmtShortRes(hub.crystal))}</span> · ` +
    `<span class="res-d">D ${esc(fmtShortRes(hub.deuterium))}</span></div>`
  );
}

function dispatchIsResearchRow(row) {
  if (!row) return false;
  if (row.research) return true;
  const kind = String(row.pack_kind || "");
  if (kind === "research" || kind === "both") return true;
  return String(row.purpose || "") === "research";
}

function dispatchGroupRowHtml(row, tone) {
  const dep = Number(row.dep_at);
  const arr = Number(row.arr_at);
  const status = String(row.status || "");
  const countTo = status === "leci" ? arr : status === "planowany" ? dep : 0;
  const rem = countTo > 0 ? countTo - Date.now() / 1000 : 0;
  const research = dispatchIsResearchRow(row);
  const step = String(row.step || "").trim() || "—";
  const mark = research ? `<span class="dispatch-chip-research" title="badanie">⚗ badanie</span> ` : "";
  const why = row.why ? `<div class="dispatch-why">${escText(row.why)}</div>` : "";
  return (
    `<tr class="dispatch-tr is-${esc(tone || "wait")}">` +
    `<td class="dispatch-td-cel">${esc(row.planet || "—")}</td>` +
    `<td class="dispatch-td-step">${mark}${esc(step)}${why}</td>` +
    `<td class="dispatch-td-res">${miniResHtml(row.metal, row.crystal, row.deuterium)}</td>` +
    `<td>${dep > 0 ? esc(clock(dep)) : "—"}</td>` +
    `<td>${arr > 0 ? esc(clock(arr)) : "—"}</td>` +
    `<td>${rem > 0 ? "za " + esc(dur(rem)) : "—"}</td>` +
    `</tr>`
  );
}

function dispatchTableHtml(rows, tone) {
  const list = Array.isArray(rows) ? rows : [];
  if (!list.length) return "";
  return (
    `<table class="dispatch-table">` +
    `<thead><tr>` +
    `<th>Cel</th><th>Na co (krok)</th><th>Surowce</th><th>Wylot</th><th>Przylot</th><th>Za ile</th>` +
    `</tr></thead><tbody>` +
    list.map((row) => dispatchGroupRowHtml(row, tone)).join("") +
    `</tbody></table>`
  );
}

function cargoMiniLine(lead) {
  const ships = Number((lead && lead.ships_total) || 0);
  return `${fmtNum(ships)} statków · M ${fmtShortRes(lead.cargo_metal)} · K ${fmtShortRes(lead.cargo_crystal)} · D ${fmtShortRes(lead.cargo_deuterium)}`;
}

function renderFsTab(data) {
  const mode = fleetViewMode();
  document.querySelectorAll("[data-fleet-mode]").forEach((btn) => {
    btn.classList.toggle("is-on", btn.getAttribute("data-fleet-mode") === mode);
  });
  renderFsLeadCard(data, mode);
  renderFsGatherCard(data);
  renderFsOwnFlights(data, mode);
}

function renderFsLeadCard(data, mode) {
  const box = document.getElementById("fs-lead-card");
  const pill = document.getElementById("fs-card-status");
  if (!box) return;
  if (!data || data.lead_missing || !data.lead) {
    const miss = String((data && data.lead_missing_text) || "brak wiodącego – szukam");
    box.innerHTML = `<h3 class="card-title">Wiodący FS</h3><p class="fleets-empty">${esc(miss)}</p>` + fsSpeedOnceHtml(data);
    bindFsSpeedOnce(box);
    if (pill) pill.textContent = miss;
    return;
  }
  const lead = data.lead;
  const flying = String(lead.status || "") === "flying";
  const dest = String(lead.dest_name || "—");
  const origin = String(lead.origin_name || "—");
  const badge = flying ? "w locie" : "na " + dest;
  if (pill) pill.textContent = badge;
  const dep = Number(lead.sent_at) || 0;
  const arr = Number(lead.eta) || 0;
  const now = Date.now() / 1000;
  const pct = flying && arr > dep ? Math.max(0, Math.min(100, ((now - dep) / (arr - dep)) * 100)) : flying ? 0 : 100;
  const next = data.next_flight || {};
  const nextDep = flying ? 0 : next.seconds ? now : 0;
  const nextArr = flying && arr && next.seconds ? arr + Number(next.seconds) : nextDep && next.seconds ? nextDep + Number(next.seconds) : 0;
  const stopMin = flying ? "po lądowaniu" : "—";
  let cargoHtml = "";
  if (mode === "klasyczny") {
    const ships = (lead.ships_view || [])
      .map((row) => `<div class="ship-cell"><span>${esc(row.name)}</span><b>${esc(fmtNum(row.n))}</b></div>`)
      .join("");
    cargoHtml = resChipsHtml(lead.cargo_metal, lead.cargo_crystal, lead.cargo_deuterium) + `<div class="ship-grid">${ships}</div>`;
  } else {
    cargoHtml = `<div>${esc(cargoMiniLine(lead))}</div>`;
  }
  const legs = Array.isArray(data.legs) ? data.legs.slice().reverse() : [];
  const hist = legs
    .map((leg) => {
      const land = Number(leg.arr_at) > now ? "ląduje " + clock(leg.arr_at) : "wylądował " + clock(leg.arr_at, true);
      const cargo = `M ${fmtShortRes(leg.cargo_metal)} · K ${fmtShortRes(leg.cargo_crystal)} · D ${fmtShortRes(leg.cargo_deuterium)}`;
      return kvHtml(
        `${leg.fleet_id || "FS"} · ${leg.origin_name || "—"} → ${leg.dest_name || "—"}`,
        `wylot ${clock(leg.dep_at)} · ${land} · ${cargo} · ${fmtNum(Math.round(leg.metal_eq || 0))} metal_eq`
      );
    })
    .join("");
  box.innerHTML =
    `<div class="card-title" style="display:flex;gap:8px;align-items:center"><b>Wiodący FS ${esc(lead.fleet_id || "")}</b><span class="badge fs">${esc(badge)}</span></div>` +
    `<div class="fs-route"><span>${esc(origin)}</span><div class="fs-route-track"><div class="fs-route-fill" style="width:${pct.toFixed(1)}%"></div></div><span>${esc(dest)}</span></div>` +
    `<div class="fs-kv-grid">` +
    kvHtml("Wylot z " + origin, dep ? clock(dep, true) : "—") +
    kvHtml("Lądowanie na " + dest, flying && arr ? atHtml(arr, true) : "—") +
    kvHtml("Planowany postój", stopMin) +
    kvHtml("Następny cel", next.dest_name || "—") +
    kvHtml("Następny wylot", flying ? "po lądowaniu" : nextDep ? atHtml(nextDep) : "—") +
    kvHtml("Przylot tam", nextArr ? atHtml(nextArr) : "—") +
    kvHtml("Prędkość · misja", `${next.speed_percent || 10}% · Stacjonuj`) +
    kvHtml("Wartość", fmtNum(Math.round(lead.value_total || 0)) + " metal_eq") +
    `</div>` +
    cargoHtml +
    fsSpeedOnceHtml(data) +
    `<details class="more"><summary>▸ Historia odcinków FS</summary>${hist || '<p class="hint">Brak zapisanych odcinków.</p>'}</details>`;
  bindFsSpeedOnce(box);
}

function fsSpeedOnceHtml(data) {
  const once = (data && data.speed_once) || {};
  if (once.armed) {
    const when = String(once.depart_text || "po lądowaniu");
    return (
      `<div class="fs-speed-once">` +
      `<span>Uzbrojony: następny FS na 100% · odlot ${esc(when)}</span>` +
      `<button type="button" data-fs-speed-once="cancel">Anuluj</button>` +
      `</div>`
    );
  }
  return (
    `<div class="fs-speed-once">` +
    `<button type="button" data-fs-speed-once="arm">Następny FS na 100% (raz)</button>` +
    `</div>`
  );
}

function bindFsSpeedOnce(box) {
  if (!box) return;
  box.querySelectorAll("[data-fs-speed-once]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const action = btn.getAttribute("data-fs-speed-once") || "arm";
      try {
        await fetch("/api/fs/speed-once", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ action }),
        });
        fsCardSig = "";
        await refreshFsCard();
      } catch (_) {}
    });
  });
}

function gatherShipsShort(row) {
  const text = String(row.ships_fly_text || "").trim();
  return text || "—";
}

function gatherHasSurplus(row) {
  const fly = (row && row.ships_fly) || {};
  return Object.keys(fly).some((sid) => Number(fly[sid] || 0) > 0);
}

function gatherReserveStayText(reserve, labels) {
  const raw = reserve && typeof reserve === "object" ? reserve : {};
  const parts = Object.keys(raw)
    .sort((a, b) => Number(a) - Number(b))
    .map((sid) => {
      const n = Number(raw[sid] || 0);
      if (n <= 0) return "";
      const name = (labels && labels[String(sid)]) || sid;
      return `${name}: ${fmtNum(n)} zostają`;
    })
    .filter(Boolean);
  return parts.length ? parts.join(" · ") : "";
}

function renderFsGatherCard(data) {
  const box = document.getElementById("fs-gather-card");
  if (!box) return;
  const plan = (data && data.gather_plan) || {};
  const rows = (Array.isArray(plan.rows) ? plan.rows : []).filter(gatherHasSurplus);
  const waits = Array.isArray(data && data.gather_waits) ? data.gather_waits : plan.waits || [];
  const autoOn = data && data.fs_gather_auto !== false;
  const lead = (data && data.lead) || {};
  const landAt = Number(lead.eta) || Number((data.hub || {}).land_at) || 0;
  const flying = Array.isArray(data && data.flights) ? data.flights.filter((f) => String(f.role || "") !== "wiodący") : [];
  const lines = [];
  flying.forEach((f) => {
    lines.push(
      `<div class="gather-line"><div><span class="badge fs">leci</span> ${esc(f.fleet_id || "")} · ${esc(f.origin_name || "—")} → ${esc(f.dest_name || "—")} · ${esc(fsShipsText(f.ships))}</div>` +
        timebarHtml(f.sent_at, f.eta, "var(--crystal)") +
        `</div>`
    );
  });
  rows.forEach((row) => {
    const wait = String(row.wait || "");
    const waitHit = waits.find((w) => String(w.place_id || "") === String(row.place_id || ""));
    const waitText = wait || (waitHit && waitHit.text) || "";
    const fuelMiss = Number((row.fuel || {}).missing || 0) > 0;
    const legs = Array.isArray(row.legs) ? row.legs : [];
    const moonLeg = legs.find((item) => Number(item.depart_at) > Date.now() / 1000 + 1) || legs[0] || {};
    const departAt = Number(moonLeg.depart_at || row.depart_at) || 0;
    const hopLand = Number(moonLeg.land_at || moonLeg.arrive_at || row.land_at) || 0;
    const waitingDepart = departAt > Date.now() / 1000 + 1;
    const beforeMin = Number(moonLeg.before_lead_min || row.before_lead_min) || 0;
    let badge = fuelMiss ? "czeka na deuter" : waitText ? "czeka" : "czeka";
    let note = waitText;
    if (waitingDepart) {
      badge = "czeka na wylot";
      const left = Math.max(0, departAt - Date.now() / 1000);
      const landTxt = hopLand > 0 ? clock(hopLand) : "—";
      const beforeTxt = beforeMin > 0 ? `${beforeMin} min przed FS` : "w oknie FS";
      note = `czeka na wylot do ${clock(departAt, true)} · za ${dur(left)} · lądowanie ${landTxt}, ${beforeTxt}`;
    } else if (!note) {
      note =
        landAt > 0
          ? `dołącza przy lądowaniu FS ${clock(landAt)} (za ${dur(Math.max(0, landAt - Date.now() / 1000))})`
          : "";
    }
    const tone = "wait";
    const leg = moonLeg.depart_at ? moonLeg : legs[0] || {};
    lines.push(
      `<div class="gather-line"><div><span class="badge ${tone}">${esc(badge)}</span> ${esc(row.place_name || "—")} → ${esc(leg.to_name || lead.dest_name || "—")} · ${esc(gatherShipsShort(row))}</div>` +
        (note ? `<div class="muted">${esc(note)}</div>` : "") +
        `</div>`
    );
  });
  const places = Array.isArray(plan.places) ? plan.places : [];
  const placeHtml = places
    .map((row) => {
      const at = Number(row.scanned_at) || 0;
      return `<div class="kv-row"><span class="k">${esc(row.name || row.id)}</span><span class="v">${readHtml(at)}</span></div>`;
    })
    .join("");
  const reserves = Array.isArray(data && data.gather_reserves) ? data.gather_reserves : [];
  const shipIds = Array.isArray(data && data.gather_ship_ids) ? data.gather_ship_ids : [];
  const labels = (data && data.gather_ship_labels) || {};
  const reserveStayHtml = reserves
    .map((row) => {
      const stay = gatherReserveStayText(row.reserve, labels);
      if (!stay) return "";
      return `<div class="kv-row"><span class="k">${esc(row.name || row.id)}</span><span class="v">${esc(stay)}</span></div>`;
    })
    .join("");
  const head = shipIds.map((sid) => `<th>${esc(labels[String(sid)] || sid)}</th>`).join("");
  const body = reserves
    .map((row) => {
      const cells = shipIds
        .map((sid) => {
          const val = Number((row.reserve || {})[String(sid)] || 0);
          return `<td><input type="number" min="0" step="1" data-reserve-place="${esc(row.id)}" data-reserve-ship="${esc(String(sid))}" value="${esc(String(val))}" /></td>`;
        })
        .join("");
      return `<tr><th>${esc(row.name || row.id)}</th>${cells}</tr>`;
    })
    .join("");
  box.innerHTML =
    `<div class="card-title" style="display:flex;gap:8px;align-items:center"><b>Zbiórka do wiodącego</b>` +
    `<label class="dispatch-check"><input type="checkbox" data-setting="fs_gather_auto" ${autoOn ? "checked" : ""} /> Zbiórka auto</label></div>` +
    (lines.join("") || '<p class="fleets-empty">Brak flot do zbiórki.</p>') +
    `<details class="more"><summary>▸ Rezerwy i skany</summary>` +
    `<div class="fs-scan-row"><button type="button" class="btn" id="fs-scan-btn">Szukaj porzuconych flot</button><span class="pill" id="fs-scan-status">${esc(((data && data.fleet_scan) || {}).text || "")}</span></div>` +
    placeHtml +
    reserveStayHtml +
    `<div class="fs-reserve-wrap"><table class="fs-reserve-table"><thead><tr><th>Miejsce</th>${head}</tr></thead><tbody>${body}</tbody></table></div>` +
    `<button type="button" class="btn" id="fs-reserve-save">Zapisz</button></details>`;
  bindGatherAuto();
  const scanBtn = document.getElementById("fs-scan-btn");
  if (scanBtn && scanBtn.dataset.bound !== "1") {
    scanBtn.dataset.bound = "1";
    scanBtn.addEventListener("click", async () => {
      scanBtn.disabled = true;
      try {
        await fetch("/api/fs/scan", { method: "POST", cache: "no-store" });
        await refreshFsCard();
      } catch (_) {}
      scanBtn.disabled = false;
    });
  }
  const saveBtn = document.getElementById("fs-reserve-save");
  if (saveBtn && saveBtn.dataset.bound !== "1") {
    saveBtn.dataset.bound = "1";
    saveBtn.addEventListener("click", saveFsReserves);
  }
}

function renderFsOwnFlights(data, mode) {
  const box = document.getElementById("fs-own-flights");
  if (!box) return;
  const rows = Array.isArray(data && data.own_flights) ? data.own_flights : [];
  if (!rows.length) {
    box.innerHTML = `<h3>Lista lotów</h3><p class="fleets-empty">Brak własnych lotów.</p>`;
    return;
  }
  const html = rows
    .map((row) => {
      const role = String(row.role || "ręczny");
      const cargo = row.cargo || {};
      const extra =
        mode === "klasyczny"
          ? `${resChipsHtml(cargo.metal, cargo.crystal, cargo.deuterium)} ${esc(fsShipsText(row.ships))}`
          : `${fmtNum(row.ships_total || 0)} statków · M ${fmtShortRes(cargo.metal)} · K ${fmtShortRes(cargo.crystal)} · D ${fmtShortRes(cargo.deuterium)}`;
      const end = Number(row.ret_at) || Number(row.arr_at) || 0;
      const rem = end > 0 ? end - Date.now() / 1000 : 0;
      return (
        `<div class="gather-line"><div><span class="role-badge role-${esc(role)}">${esc(role)}</span> ${esc(row.origin || "—")} → ${esc(row.dest || "—")} · ${extra}</div>` +
        `<div class="muted">wylot ${esc(clock(row.dep_at))} · przylot ${esc(clock(row.arr_at))} · powrót ${esc(clock(row.ret_at))} · ${rem > 0 ? "za " + esc(dur(rem)) : "—"}</div></div>`
      );
    })
    .join("");
  box.innerHTML = `<h3>Lista lotów</h3>${html}`;
}

function renderExpoTab(need) {
  const data = need && typeof need === "object" ? need : {};
  const tab = data.tab || {};
  const wave = tab.wave || {};
  const waveBox = document.getElementById("expo-wave-card");
  const tilesBox = document.getElementById("expo-tiles");
  const cargoBox = document.getElementById("expo-cargo-card");
  const moonBox = document.getElementById("expo-moon-card");
  if (!waveBox) return;
  const n = Number(wave.n) || 0;
  const back = Number(wave.returned) || 0;
  waveBox.innerHTML =
    `<div class="card-title" style="display:flex;gap:8px;align-items:center"><b>Fala wypraw</b><span class="badge wait">wróciło ${back}/${n || "—"}</span></div>` +
    `<div class="fs-kv-grid">` +
    kvHtml("Poprzednia fala", `${wave.started_at ? clock(wave.started_at) : "—"} · ${wave.sent || 0} wysłane`) +
    kvHtml("Czeka na ostatnią", wave.wait_last_at ? atHtml(wave.wait_last_at, true) : "—") +
    kvHtml("Start nowej fali", wave.next_wave_at ? atHtml(wave.next_wave_at) : "—") +
    kvHtml("Powrót nowej fali (szac.)", wave.est_return_at ? clock(wave.est_return_at) : "—") +
    `</div>`;
  const tiles = Array.isArray(tab.tiles) ? tab.tiles : [];
  if (tilesBox) {
    tilesBox.innerHTML = tiles
      .map((tile) => {
        const done = !!tile.returned;
        const ret = Number(tile.return_at) || 0;
        const rem = ret > 0 ? ret - Date.now() / 1000 : 0;
        return `<div class="expo-tile${done ? " is-back" : ""}"><div>#${esc(tile.n)}</div><div>${ret ? esc(clock(ret)) : "—"}</div><div>${done ? "wróciła" : rem > 0 ? esc(dur(rem)) : "—"}</div></div>`;
      })
      .join("");
  }
  const cargo = tab.cargo || {};
  if (cargoBox) {
    cargoBox.innerHTML =
      `<b>Ładownia na flotę</b>` +
      kvHtml("Z Pionierem", fmtNum(cargo.with_pathfinder || data.target_with_pathfinder || 0)) +
      kvHtml("Bez Pioniera", fmtNum(cargo.without_pathfinder || data.target_without_pathfinder || 0)) +
      kvHtml("Pionierzy na koncie", fmtNum(cargo.pathfinders || 0));
  }
  const moon = tab.moon || {};
  if (moonBox) {
    moonBox.innerHTML =
      `<div style="display:flex;justify-content:space-between;gap:8px"><b>Księżyc wypraw ${esc(moon.name || data.moon_name || "")}</b>${readHtml(moon.read_at)}</div>` +
      kvHtml("Duży transporter", fmtNum(moon.dt || 0)) +
      kvHtml("Mały transporter", fmtNum(moon.mt || 0)) +
      kvHtml("Pionier", fmtNum(moon.pathfinder || 0)) +
      kvHtml("Deuter", fmtShortRes(moon.deuterium || 0)) +
      kvHtml("FS zabierze łup", moon.fs_pickup_at ? atHtml(moon.fs_pickup_at) : "—");
  }
}

function renderDispatchTab(data) {
  const hubBox = document.getElementById("dispatch-hub-card");
  const board = document.getElementById("dispatch-board");
  const early = document.getElementById("dispatch-early-window");
  if (data && data.plan_computing) {
    if (hubBox) hubBox.innerHTML = `<p class="hint">plan się liczy…</p>`;
    if (board) board.innerHTML = `<p class="hint">plan się liczy…</p>`;
    return;
  }
  const hub = (data && data.hub) || {};
  if (hubBox) hubBox.innerHTML = dispatchHubLineHtml(hub);
  const groups = (data && data.groups) || {};
  if (early) {
    const sec = Number(groups.early_arrival_max_s) || 300;
    early.textContent = Math.round(sec / 60) + " min";
  }
  if (!board) return;
  const flying = Array.isArray(groups.flying) ? groups.flying : [];
  const planned = Array.isArray(groups.planned) ? groups.planned : [];
  const arrived = Array.isArray(groups.arrived) ? groups.arrived : [];
  const uncovered = Array.isArray(groups.uncovered) ? groups.uncovered : [];
  let html = "";
  html += `<section class="card dispatch-group is-fly"><div class="card-title"><b>Lecą (${flying.length})</b></div>`;
  html += flying.length ? dispatchTableHtml(flying, "fs") : '<p class="hint">teraz żadnego</p>';
  html += `</section>`;
  html += `<section class="card dispatch-group"><div class="card-title"><b>Planowane (${planned.length})</b></div>`;
  html += planned.length ? dispatchTableHtml(planned, "wait") : '<p class="hint">teraz żadnego</p>';
  html += `</section>`;
  html +=
    `<details class="card dispatch-group dispatch-arrived">` +
    `<summary>Doleciały (${arrived.length})</summary>` +
    (arrived.length ? dispatchTableHtml(arrived, "ok") : '<p class="hint">brak</p>') +
    `</details>`;
  if (uncovered.length > 0) {
    html += `<section class="card dispatch-group is-err"><div class="card-title"><b>Bez pokrycia (${uncovered.length})</b></div>`;
    html += dispatchTableHtml(uncovered, "err");
    html += `</section>`;
  }
  board.innerHTML = html;
}

function renderResearchTab(data) {
  const nowBox = document.getElementById("research-now-card");
  const lvlBox = document.getElementById("research-levels-card");
  const tab = (data && data.tab) || {};
  const lab = tab.lab_name || "lab";
  if (nowBox) {
    const cur = tab.current;
    const nxt = tab.next || {};
    let html = `<b>W toku (lab na ${esc(lab)})</b>`;
    if (cur && cur.end_at) {
      html += `<div>${esc(cur.name || "Badanie")} ${esc(cur.to || "")}</div>` + timebarHtml(cur.start_at, cur.end_at, "var(--energy)");
    } else {
      html += `<p class="hint">Lab wolny</p>`;
    }
    if (nxt && (nxt.name || nxt.reason)) {
      html += `<div><span class="badge wait">następne</span> ${esc(nxt.name || "—")} ${nxt.to ? esc(nxt.to) : ""} · start ${nxt.start_at ? atHtml(nxt.start_at) : "—"} · ${esc(nxt.reason || "")}</div>`;
    }
    nowBox.innerHTML = html;
  }
  if (!lvlBox) return;
  const hide = hideMaxResearch();
  const levels = Array.isArray(tab.levels) ? tab.levels : [];
  const rows = levels.filter((row) => !hide || Number(row.level) < Number(row.max));
  lvlBox.innerHTML =
    `<div style="display:flex;justify-content:space-between;gap:8px"><b>Poziomy</b>` +
    `<label class="muted"><input type="checkbox" id="research-hide-max" ${hide ? "checked" : ""} /> ukryj te na max</label></div>` +
    rows
      .map((row) => {
        const max = Math.max(1, Number(row.max) || 1);
        const lvl = Number(row.level) || 0;
        const done = lvl >= max;
        const pct = Math.max(0, Math.min(100, (lvl / max) * 100));
        return `<div class="research-level${done ? " is-max" : ""}"><span>${esc(row.name)}</span><div class="research-bar"><i style="width:${pct.toFixed(1)}%"></i></div><span>${lvl}/${max}</span></div>`;
      })
      .join("");
  const chk = document.getElementById("research-hide-max");
  if (chk && chk.dataset.bound !== "1") {
    chk.dataset.bound = "1";
    chk.addEventListener("change", () => {
      localStorage.setItem("ogame-hide-research-max", chk.checked ? "1" : "0");
      renderResearchTab(researchBoardData || data);
    });
  }
}

document.querySelectorAll("[data-fleet-mode]").forEach((btn) => {
  btn.addEventListener("click", () => setFleetViewMode(btn.getAttribute("data-fleet-mode")));
});
setFleetViewMode(fleetViewMode());
