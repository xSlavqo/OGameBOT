async function post(path) {
  const res = await fetch(path, { method: "POST" });
  return res.json();
}

function esc(text) {
  return String(text ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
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
    sending: "wysyłka…",
    idle: "bezczynność",
  };
  const label = labels[phase] || phase;
  const cd = formatCountdown(timer.next_at);
  if (cd && (phase === "wake" || phase === "resend_pause" || phase === "return_confirm" || phase === "slots_blocked")) {
    return `${label} ${cd}`;
  }
  return label;
}

function formatEventboxTimer(eb) {
  if (!eb || typeof eb !== "object") return "—";
  const parts = [];
  if (eb.alert_mode) parts.push("ATAK");
  const cd = formatCountdown(eb.next_at);
  if (cd) parts.push(`za ${cd}`);
  const h = Number(eb.hostile || 0);
  const n = Number(eb.neutral || 0);
  const f = Number(eb.friendly || 0);
  parts.push(`h${h}/n${n}/f${f}`);
  return parts.join(" · ");
}

async function refreshStatus() {
  try {
    const data = await (await fetch("/api/status")).json();
    document.getElementById("state").textContent = data.state || "—";
    document.getElementById("message").textContent = data.message || "—";
    const notice = document.getElementById("notice");
    notice.textContent = data.notice || "—";
    notice.classList.toggle("alert", Boolean(data.notice));

    const expoEl = document.getElementById("expo-timer");
    if (expoEl) expoEl.textContent = formatExpoTimer(data.expedition_timer);
    const ebEl = document.getElementById("eventbox-timer");
    if (ebEl) {
      ebEl.textContent = formatEventboxTimer(data.eventbox);
      ebEl.classList.toggle("alert", Boolean(data.eventbox && data.eventbox.alert_mode));
    }

    const alive = Boolean(data.alive);
    document.getElementById("btn-start").disabled = alive;
    document.getElementById("btn-stop").disabled = !alive;

    const verEl = document.getElementById("app-version");
    if (verEl && data.version) {
      verEl.textContent = `v${String(data.version).replace(/^v/i, "")}`;
    }
  } catch (err) {
    document.getElementById("message").textContent = "Brak połączenia z panelem";
  }
}

let logsPollTimer = null;
let logsStickBottom = true;

function openLogs() {
  const overlay = document.getElementById("logs-overlay");
  if (!overlay) return;
  overlay.hidden = false;
  logsStickBottom = true;
  refreshLogs();
  if (logsPollTimer) clearInterval(logsPollTimer);
  logsPollTimer = setInterval(refreshLogs, 1500);
}

function closeLogs() {
  const overlay = document.getElementById("logs-overlay");
  if (overlay) overlay.hidden = true;
  if (logsPollTimer) {
    clearInterval(logsPollTimer);
    logsPollTimer = null;
  }
}

async function refreshLogs() {
  const body = document.getElementById("logs-body");
  if (!body) return;
  try {
    const data = await (await fetch("/api/logs?tail=500")).json();
    const text = (data && data.text) || (data.lines || []).join("\n") || "";
    const nearBottom =
      body.scrollHeight - body.scrollTop - body.clientHeight < 40;
    if (logsStickBottom || nearBottom) {
      body.textContent = text;
      body.scrollTop = body.scrollHeight;
      logsStickBottom = true;
    } else {
      body.textContent = text;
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

let _statsReports = [];
let _statsPeriod = "all";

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

function foundItemsOf(r) {
  const parts = [];
  const res = r.resources || {};
  if (Number(res.metal) > 0) parts.push({ kind: "metal", label: "Metal", n: Number(res.metal) });
  if (Number(res.crystal) > 0) parts.push({ kind: "crystal", label: "Kryształ", n: Number(res.crystal) });
  if (Number(res.deuterium) > 0) parts.push({ kind: "deuterium", label: "Deuter", n: Number(res.deuterium) });
  if (Number(r.dark_matter) > 0) parts.push({ kind: "am", label: "AM", n: Number(r.dark_matter) });
  const nav = r.navigation;
  if (nav && typeof nav === "object") {
    const mult = Number(nav.returnTimeMultiplier);
    const hours = Number(nav.returnTimeAbsoluteIncreaseHours) || 0;
    if (hours > 0 || (Number.isFinite(mult) && mult > 1)) {
      parts.push({ kind: "nav-slow", label: "Nawig. wolniej", n: hours > 0 ? `+${hours}h` : `×${mult}` });
    } else if (Number.isFinite(mult) && mult < 1) {
      parts.push({ kind: "nav-fast", label: "Nawig. szybciej", n: `×${mult.toFixed(2)}` });
    }
  }
  return parts;
}

function shipsOf(r) {
  const names = r.ship_names || {};
  return Object.entries(r.ships || {})
    .map(([sid, n]) => ({ sid, label: shipLabel(sid, names), n: Number(n) || 0 }))
    .filter((x) => x.n > 0)
    .sort((a, b) => a.sid.localeCompare(b.sid, undefined, { numeric: true }));
}

function foundHtml(items, empty = "—") {
  if (!items.length) return `<span class="stats-empty">${esc(empty)}</span>`;
  return items
    .map((it) => {
      const val = typeof it.n === "number" ? fmtNum(it.n) : String(it.n);
      return `<span class="stats-chip kind-${esc(it.kind)}"><span class="stats-chip-label">${esc(it.label)}</span><span class="stats-chip-val">${esc(val)}</span></span>`;
    })
    .join("");
}

function statsShipsChipsHtml(ships, empty = "—") {
  if (!ships.length) return `<span class="stats-empty">${esc(empty)}</span>`;
  return ships
    .map(
      (s) =>
        `<span class="stats-chip kind-ship"><span class="stats-chip-label">${esc(s.label)}</span><span class="stats-chip-val">+${esc(fmtNum(s.n))}</span></span>`
    )
    .join("");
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

function renderStatsSummary(reports) {
  const box = document.getElementById("stats-summary-body");
  if (!box) return;
  const filtered = filterReportsByPeriod(reports, _statsPeriod);
  const stats = aggregateReports(filtered);
  if (!stats.reports) {
    box.innerHTML = '<p class="fleets-empty">Brak raportów w tym okresie.</p>';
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
    </div>`;
}

function renderStatsHistory(reports) {
  const box = document.getElementById("stats-history-body");
  if (!box) return;
  const rows = filterReportsByPeriod(reports, _statsPeriod).slice(0, 120);
  if (!rows.length) {
    box.innerHTML = '<p class="fleets-empty">Brak raportów w tym okresie.</p>';
    return;
  }
  const body = rows
    .map((r) => {
      const found = foundItemsOf(r);
      const ships = shipsOf(r);
      return `
        <tr>
          <td class="stats-td-date">${esc(formatReportDate(r.ts))}</td>
          <td class="stats-td-coords">[${esc(r.coords || "?")}]</td>
          <td><span class="stats-badge result-${esc(String(r.result || "unknown").toLowerCase())}">${esc(resultLabel(r.result))}</span></td>
          <td class="stats-td-found">${foundHtml(found)}</td>
          <td class="stats-td-ships">${statsShipsChipsHtml(ships)}</td>
        </tr>`;
    })
    .join("");
  box.innerHTML = `
    <div class="stats-history-wrap">
      <table class="stats-history-table">
        <thead>
          <tr>
            <th>Data</th>
            <th>Cel</th>
            <th>Wynik</th>
            <th>Znaleziono</th>
            <th>Statki</th>
          </tr>
        </thead>
        <tbody>${body}</tbody>
      </table>
    </div>`;
}

function renderStatsPanel(reports) {
  _statsReports = Array.isArray(reports) ? reports : [];
  renderStatsSummary(_statsReports);
  renderStatsHistory(_statsReports);
}

function openStats() {
  const overlay = document.getElementById("stats-overlay");
  if (overlay) overlay.hidden = false;
  renderStatsPanel(_statsReports);
}

function closeStats() {
  const overlay = document.getElementById("stats-overlay");
  if (overlay) overlay.hidden = true;
}

function setStatsTab(name) {
  const tab = String(name || "summary");
  document.querySelectorAll(".stats-tab").forEach((btn) => {
    const on = btn.getAttribute("data-stats-tab") === tab;
    btn.classList.toggle("active", on);
    btn.setAttribute("aria-selected", on ? "true" : "false");
  });
  document.querySelectorAll(".stats-pane").forEach((pane) => {
    pane.hidden = pane.getAttribute("data-stats-pane") !== tab;
  });
}

let empirePollTimer = null;
let empireTab = "planets";
let empireProdPeriod = "hourly";
let lastEmpireData = null;

const EMPIRE_PROD_SUFFIX = { hourly: "/ h", daily: "/ dzień", weekly: "/ tydz." };

const EMPIRE_STATUS = {
  idle: "gotowe",
  queued: "w kolejce",
  scanning: "skanuję…",
  error: "błąd",
};

function openEmpire() {
  const overlay = document.getElementById("empire-overlay");
  if (!overlay) return;
  overlay.hidden = false;
  refreshEmpire();
  if (empirePollTimer) clearInterval(empirePollTimer);
  empirePollTimer = setInterval(refreshEmpire, 2000);
}

function closeEmpire() {
  const overlay = document.getElementById("empire-overlay");
  if (overlay) overlay.hidden = true;
  if (empirePollTimer) {
    clearInterval(empirePollTimer);
    empirePollTimer = null;
  }
}

function setEmpireTab(name) {
  empireTab = name === "moons" ? "moons" : "planets";
  document.querySelectorAll(".empire-tab").forEach((btn) => {
    const on = btn.getAttribute("data-empire-tab") === empireTab;
    btn.classList.toggle("active", on);
    btn.setAttribute("aria-selected", on ? "true" : "false");
  });
  if (lastEmpireData) renderEmpire(lastEmpireData);
}

async function refreshEmpire() {
  try {
    lastEmpireData = await (await fetch("/api/empire")).json();
    renderEmpire(lastEmpireData);
  } catch (err) {
    const statusEl = document.getElementById("empire-status");
    if (statusEl) statusEl.textContent = "brak połączenia";
  }
}

async function requestEmpireScan() {
  const btn = document.getElementById("empire-refresh");
  if (btn) btn.disabled = true;
  try {
    const data = await post("/api/empire/refresh");
    const statusEl = document.getElementById("empire-status");
    if (statusEl && data && data.message) statusEl.textContent = data.message;
  } finally {
    setTimeout(refreshEmpire, 300);
  }
}

function empireAgeText(ageS) {
  if (ageS == null) return "nigdy nie skanowano";
  const min = Math.floor(Number(ageS) / 60);
  if (min < 1) return "aktualne przed chwilą";
  if (min < 60) return `aktualne ${min} min temu`;
  const h = Math.floor(min / 60);
  return `aktualne ${h} h ${min % 60} min temu`;
}

function empireCell(planet, key) {
  const value = (planet.values || {})[key];
  const have = Number.isFinite(Number(value)) ? Number(value) : null;
  const now = Date.now() / 1000;
  if (key === "212") {
    let remaining = 0;
    (planet.queue_shipyard || []).forEach((item) => {
      if (Number(item.id) !== 212) return;
      const rem = Number(item.remaining) || 0;
      if (rem > 0) remaining += rem;
    });
    if (have != null && remaining > 0) return esc(`${have} ( ${remaining} )`);
    if (have != null) return fmtNum(have);
  } else {
    let to = null;
    (planet.queue_buildings || []).forEach((item) => {
      if (String(item.id) !== String(key)) return;
      if (Number(item.end) <= now) return;
      to = Number(item.to) || to;
    });
    if (have != null && to != null && to > have) return esc(`${have} ( ${to} )`);
    if (have != null) return Number.isFinite(have) ? fmtNum(have) : esc(value);
  }
  const text = (planet.texts || {})[key];
  if (text) return esc(text);
  if (value == null || value === "") return "—";
  return Number.isFinite(Number(value)) ? fmtNum(value) : esc(value);
}

function empireSum(planets, group, key) {
  if (group === "research") return empireCell(planets[0], key);
  let sum = 0;
  let any = false;
  planets.forEach((p) => {
    const n = Number((p.values || {})[key]);
    if (Number.isFinite(n)) {
      sum += n;
      any = true;
    }
  });
  return any ? fmtNum(sum) : "—";
}

function renderEmpireUniverse(u) {
  const el = document.getElementById("empire-universe");
  if (!el) return;
  if (!u || !u.name) {
    el.innerHTML = "";
    return;
  }
  const donut = [u.donut_galaxy ? "galaktyki" : "", u.donut_system ? "układy" : ""].filter(Boolean).join(" + ");
  const items = [
    ["Świat", `${u.name} (${u.host || "—"})`],
    ["Ekonomia", `x${u.speed_economy}`],
    ["Floty", `pokojowe x${u.speed_fleet_peaceful} · wojenne x${u.speed_fleet_war} · holding x${u.speed_fleet_holding}`],
    ["Zawijanie mapy", donut || "brak"],
    ["Gracz", `${u.player_name} · ${u.player_class || "—"}`],
    ["Sojusz", u.alliance_tag ? `[${u.alliance_tag}] ${u.alliance_name}` : "brak"],
    ["Sondy na skan", u.probe_quantity],
    ["Wersja gry", u.version],
  ];
  el.innerHTML = items
    .map(([k, v]) => `<span class="empire-uitem"><span class="muted">${esc(k)}</span> ${esc(v)}</span>`)
    .join("");
}

function empireInfoRows(planets, colspan) {
  const row = (label, cellFn, sum = "") =>
    `<tr><th>${label}</th>${planets.map((p) => `<td>${cellFn(p)}</td>`).join("")}<td class="empire-sum">${sum}</td></tr>`;
  const total = (fn) => fmtNum(planets.reduce((acc, p) => acc + (Number(fn(p)) || 0), 0));
  return (
    `<tr class="empire-group"><th colspan="${colspan}">Planeta</th></tr>` +
    row("Temperatura", (p) => esc(p.temperature || "—")) +
    row("Średnica", (p) => esc(p.diameter || "—")) +
    row("Pola", (p) => `${fmtNum(p.fieldUsed)} / ${fmtNum(p.fieldMax)}`, `${total((p) => p.fieldUsed)} / ${total((p) => p.fieldMax)}`) +
    row("Energia (saldo)", (p) => {
      const neg = String(p.energy || "").startsWith("-");
      return `<span class="${neg ? "empire-neg" : ""}">${esc(p.energy || "0")}</span>`;
    }) +
    row("Energia produkcja", (p) => fmtNum(p.energy_produced), total((p) => p.energy_produced)) +
    row("Energia nadchodząca", (p) => fmtNum(p.incoming_energy || 0), total((p) => p.incoming_energy || 0)) +
    row("Energia zużycie", (p) => fmtNum(p.energy_used), total((p) => p.energy_used)) +
    row("Księżyc", (p) => (p.moon_id ? "tak" : "—")) +
    row("Przenoszenie", (p) => (p.moving ? "w toku" : "—"))
  );
}

function empireProtectedRows(planets, colspan) {
  const labels = { metal: "Metal", crystal: "Kryształ", deuterium: "Deuter" };
  let rows = `<tr class="empire-group"><th colspan="${colspan}" title="Pola metalHide / crystalHide / deuteriumHide z gry">Chronione przed rabunkiem</th></tr>`;
  Object.entries(labels).forEach(([key, label]) => {
    let sum = 0;
    const cells = planets
      .map((p) => {
        const n = Number((p.protected || {})[key]) || 0;
        sum += n;
        return `<td>${fmtNum(n)}</td>`;
      })
      .join("");
    rows += `<tr><th>${label}</th>${cells}<td class="empire-sum">${fmtNum(sum)}</td></tr>`;
  });
  return rows;
}

function renderEmpire(data) {
  const body = document.getElementById("empire-body");
  if (!body || !data) return;
  renderEmpireUniverse(data.universe);

  const status = data.status || {};
  const state = String(status.state || "idle");
  const statusEl = document.getElementById("empire-status");
  if (statusEl) {
    statusEl.textContent = EMPIRE_STATUS[state] || state;
    statusEl.title = status.message || "";
    statusEl.classList.toggle("live", state === "idle" && Boolean(data.updated_at));
    statusEl.classList.toggle("memory", state === "queued" || state === "scanning");
  }
  const ageEl = document.getElementById("empire-age");
  if (ageEl) ageEl.textContent = empireAgeText(data.age_s);
  const btn = document.getElementById("empire-refresh");
  if (btn) btn.disabled = state === "queued" || state === "scanning";

  const moons = empireTab === "moons";
  const planets = (moons ? data.moons : data.planets) || [];
  const groups = (moons ? data.moon_groups : data.groups) || [];
  if (!planets.length) {
    body.innerHTML = `<p class="fleets-empty">${
      moons ? "Brak księżyców w ostatnim skanie." : "Brak danych — kliknij „Odśwież”."
    }</p>`;
    return;
  }

  const head = planets
    .map(
      (p) => `<th>
        <div class="empire-pname">${esc(p.name)}</div>
        <div class="empire-pmeta">[${esc(p.coordinates)}]</div>
      </th>`
    )
    .join("");

  const colspan = planets.length + 2;
  const suffix = EMPIRE_PROD_SUFFIX[empireProdPeriod] || "";
  const prodLabels = ["Metal", "Kryształ", "Deuter"].map((name) => `${name} ${suffix}`);
  let rows = empireInfoRows(planets, colspan);
  rows += `<tr class="empire-group"><th colspan="${colspan}">Produkcja</th></tr>`;
  prodLabels.forEach((label, i) => {
    let sum = 0;
    const cells = planets
      .map((p) => {
        const n = Number(((p.production || {})[empireProdPeriod] || [])[i]) || 0;
        sum += n;
        return `<td>${fmtNum(n)}</td>`;
      })
      .join("");
    rows += `<tr><th>${label}</th>${cells}<td class="empire-sum">${fmtNum(sum)}</td></tr>`;
  });
  rows += empireProtectedRows(planets, colspan);

  groups.forEach((group) => {
    rows += `<tr class="empire-group"><th colspan="${colspan}">${esc(group.label)}</th></tr>`;
    (group.items || []).forEach((item) => {
      const cells = planets.map((p) => `<td>${empireCell(p, item.key)}</td>`).join("");
      rows += `<tr><th>${esc(item.label)}</th>${cells}<td class="empire-sum">${empireSum(
        planets,
        group.key,
        item.key
      )}</td></tr>`;
    });
  });

  body.innerHTML = `<table class="empire-table">
    <thead><tr><th></th>${head}<th class="empire-sum">Suma</th></tr></thead>
    <tbody>${rows}</tbody>
  </table>`;
}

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
  document.getElementById("calc-overlay").hidden = false;
  try {
    calcMeta = await (await fetch("/api/calc/meta")).json();
  } catch (err) {
    document.getElementById("calc-account").textContent = "brak połączenia";
    return;
  }
  if (!calcParamsFilled) fillCalcParams();
  renderCalcForms();
  runCalc();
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

function closeCalc() {
  document.getElementById("calc-overlay").hidden = true;
}

function setCalcTab(name) {
  calcTab = name === "build" ? "build" : "flight";
  document.querySelectorAll(".calc-tab").forEach((btn) => {
    const on = btn.getAttribute("data-calc-tab") === calcTab;
    btn.classList.toggle("active", on);
    btn.setAttribute("aria-selected", on ? "true" : "false");
  });
  document.querySelectorAll(".calc-pane").forEach((pane) => {
    pane.hidden = pane.getAttribute("data-calc-pane") !== calcTab;
  });
  runCalc();
}

function renderCalcForms() {
  document.getElementById("calc-account").textContent = calcMeta.updated_at
    ? `dane z Imperium: ${formatReportDate(calcMeta.updated_at)}`
    : "brak skanu Imperium — kliknij Odśwież w Imperium (albo wpisz parametry ręcznie)";

  const options = (calcMeta.bodies || [])
    .map((b) => `<option value="${esc(b.id)}">${esc(b.name)} [${esc(b.coords)}]${b.moon ? " (k)" : ""}</option>`)
    .join("");
  ["calc-from-body", "calc-build-body"].forEach((id) => {
    const sel = document.getElementById(id);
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

  const items = calcMeta.items || {};
  const group = (label, list) =>
    `<optgroup label="${label}">${(list || []).map((it) => `<option value="${it.id}">${esc(it.name)}</option>`).join("")}</optgroup>`;
  const itemSel = document.getElementById("calc-item");
  const prevItem = itemSel.value;
  itemSel.innerHTML =
    group("Budynki", items.buildings) + group("Badania", items.research) + group("Statki i obrona", items.units);
  if (prevItem) itemSel.value = prevItem;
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
  box.innerHTML = `
    <div class="calc-summary">
      <span><span class="muted">Odległość</span> ${fmtNum(first.distance)}</span>
      <span><span class="muted">Prędkość floty</span> ${fmtNum(first.speed)}</span>
      <span><span class="muted">Ładownia</span> ${fmtNum(first.cargo)}</span>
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
  box.innerHTML = `
    <div class="calc-summary">
      ${cell("Metal", data.metal)}${cell("Kryształ", data.crystal)}${cell("Deuter", data.deuterium)}${cell("Energia", data.energy)}
      <span><span class="muted">Czas</span> ${fmtDuration(data.seconds)}</span>
    </div>
    <p class="muted">${esc(data.facilities || "")}</p>`;
}

let lastFleetsData = null;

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

function renderFleets(data) {
  lastFleetsData = data || null;
  const list = document.getElementById("fleets-list");
  const sourceEl = document.getElementById("fleets-source");
  const countsEl = document.getElementById("fleets-counts");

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
    renderStatsPanel(data.recent_reports || []);
  } catch (err) {
    /* panel może jeszcze nie mieć danych */
  }
}

let expoHomePlanetId = "";

function fillExpoHomeSelect(planets) {
  const sel = document.getElementById("expo-home-select");
  if (!sel) return;
  const prev = String(expoHomePlanetId || sel.value || "");
  const opts = ['<option value="">— wybierz —</option>'];
  for (const p of planets || []) {
    const pid = String(p.planet_id || "");
    if (!pid) continue;
    const label = `${p.name || "?"} [${p.coords || "?"}]`;
    const selected = pid === prev ? " selected" : "";
    opts.push(`<option value="${esc(pid)}"${selected}>${esc(label)}</option>`);
  }
  sel.innerHTML = opts.join("");
  if (prev && [...sel.options].some((o) => o.value === prev)) {
    sel.value = prev;
  }
}

function renderPlanets(data) {
  const list = document.getElementById("planets-list");
  const limitEl = document.getElementById("planets-limit");
  const sourceEl = document.getElementById("planets-source");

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

  if (!planets.length) {
    list.innerHTML = '<p class="fleets-empty">Brak planet</p>';
    return;
  }

  list.innerHTML = planets
    .map((p) => {
      const img = p.img
        ? `<img src="${esc(p.img)}" alt="" loading="lazy" referrerpolicy="no-referrer" />`
        : `<div class="ph" aria-hidden="true"></div>`;
      const build =
        p.building && p.building !== true
          ? `<span class="build">${esc(p.building)}</span>`
          : p.building
            ? `<span class="build">budowa…</span>`
            : "";
      const incomingHtml = incomingResourcesHtml(p.incoming);
      return `
        <article class="planet-card${p.active ? " active" : ""}${
          incomingHtml ? " has-incoming" : ""
        }">
          ${img}
          <div class="planet-info">
            <span class="name">${esc(p.name || "?")}</span>
            <span class="coords">[${esc(p.coords || "?")}]</span>
            ${build}
            ${incomingHtml}
          </div>
        </article>`;
    })
    .join("");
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
  const el = document.getElementById("settings-save-hint");
  if (!el) return;
  el.textContent = text || "";
  el.classList.toggle("ok", kind === "ok");
  el.classList.toggle("err", kind === "err");
}

function setExpoEnabledUi(on) {
  const section = document.querySelector(".expo-settings");
  const cb = document.querySelector('[data-setting="expedition_enabled"]');
  if (cb) cb.checked = Boolean(on);
  if (section) section.classList.toggle("is-off", !on);
}

function collectExpoShipModes() {
  const box = document.getElementById("expo-ships");
  const out = {};
  if (!box) return out;
  for (const sel of box.querySelectorAll("select[data-ship-input]")) {
    const key = sel.getAttribute("data-ship-input");
    if (!key) continue;
    out[key] = String(sel.value || "off");
  }
  return out;
}

function renderExpoShips(catalog, modes) {
  const box = document.getElementById("expo-ships");
  if (!box) return;
  if (Array.isArray(catalog) && catalog.length) {
    expoShipCatalog = catalog;
  }
  const ships = expoShipCatalog;
  const modeMap = modes && typeof modes === "object" ? modes : {};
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
  if (on.length) {
    html += `<div class="expo-ships-group">Włączone</div>${rowsHtml(on)}`;
  }
  if (off.length) {
    html += `<div class="expo-ships-group">Wyłączone</div>${rowsHtml(off)}`;
  }
  box.innerHTML = html || '<p class="hint">Brak listy statków</p>';
  for (const sel of box.querySelectorAll("select[data-ship-input]")) {
    sel.addEventListener("change", () => {
      const modesNow = collectExpoShipModes();
      renderExpoShips(null, modesNow);
      patchSettings({ expedition_ships: modesNow });
    });
  }
}

function fillSettingsForm(values) {
  const v = values && typeof values === "object" ? values : {};
  for (const el of document.querySelectorAll("[data-setting]")) {
    const key = el.getAttribute("data-setting");
    if (!key || !(key in v)) continue;
    if (el.type === "checkbox") {
      el.checked = Boolean(v[key]);
    } else {
      el.value = v[key] == null ? "" : String(v[key]);
    }
  }
  expoHomePlanetId = String(v.expedition_home_planet_id || "");
  setExpoEnabledUi(v.expedition_enabled !== false);
  const sel = document.getElementById("expo-home-select");
  if (sel && expoHomePlanetId) sel.value = expoHomePlanetId;
}

async function patchSettings(patch) {
  const overlay = document.getElementById("settings-overlay");
  const settingsOpen = overlay && !overlay.hidden;
  try {
    const res = await fetch("/api/settings", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(patch),
    });
    const data = await res.json();
    if (data && data.ok) {
      if (settingsOpen) settingsHint("zapisano", "ok");
      if ("expedition_home_planet_id" in patch) {
        expoHomePlanetId = String(patch.expedition_home_planet_id || "");
      }
      if ("expedition_enabled" in patch) {
        setExpoEnabledUi(Boolean(patch.expedition_enabled));
      }
    } else {
      const msg = (data && data.message) || "błąd zapisu";
      if (settingsOpen) settingsHint(msg, "err");
      else document.getElementById("message").textContent = msg;
    }
  } catch (_) {
    if (settingsOpen) settingsHint("błąd zapisu", "err");
    else document.getElementById("message").textContent = "błąd zapisu";
  }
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
  const delay = el.type === "checkbox" || el.tagName === "SELECT" ? 0 : 350;
  const timer = setTimeout(() => {
    settingsDebounce.delete(key);
    const body = { [key]: value };
    if (key === "expedition_home_planet_id") {
      expoHomePlanetId = String(value || "");
    }
    patchSettings(body);
  }, delay);
  settingsDebounce.set(key, timer);
}

function bindSettingsAutosave() {
  if (document.body.dataset.settingsBound === "1") return;
  document.body.dataset.settingsBound = "1";

  document.addEventListener("change", (ev) => {
    const el = ev.target;
    if (!(el instanceof HTMLElement)) return;
    if (!el.hasAttribute("data-setting")) return;
    scheduleSettingSave(el);
  });

  document.addEventListener("input", (ev) => {
    const el = ev.target;
    if (!(el instanceof HTMLInputElement)) return;
    if (!el.hasAttribute("data-setting")) return;
    if (el.type === "checkbox") return;
    scheduleSettingSave(el);
  });
}

async function loadSettings() {
  try {
    const data = await (await fetch("/api/settings")).json();
    const values = data.values || {};
    fillSettingsForm(values);
    renderExpoShips(data.ship_catalog || [], values.expedition_ships || {});
    settingsLoaded = true;
  } catch (_) {
    settingsHint("nie wczytano", "err");
  }
}

function openSettings() {
  const overlay = document.getElementById("settings-overlay");
  if (!overlay) return;
  overlay.hidden = false;
  settingsHint("", "");
  if (!settingsLoaded) {
    loadSettings();
  } else {
    // odśwież listę planet w selectcie
    const sel = document.getElementById("expo-home-select");
    if (sel && expoHomePlanetId) sel.value = expoHomePlanetId;
  }
}

function closeSettings() {
  const overlay = document.getElementById("settings-overlay");
  if (overlay) overlay.hidden = true;
}

async function refreshPlanets() {
  try {
    const data = await (await fetch("/api/planets")).json();
    renderPlanets(data);
  } catch (err) {
    /* ignore */
  }
}

document.getElementById("btn-start").addEventListener("click", async () => {
  await post("/api/control/start");
  refreshStatus();
});

document.getElementById("btn-stop").addEventListener("click", async () => {
  await post("/api/control/hard-stop");
  refreshStatus();
});

document.getElementById("btn-settings").addEventListener("click", () => {
  openSettings();
});

document.getElementById("settings-close").addEventListener("click", () => {
  closeSettings();
});

document.getElementById("settings-overlay").addEventListener("click", (ev) => {
  if (ev.target === document.getElementById("settings-overlay")) {
    closeSettings();
  }
});

document.getElementById("btn-stats").addEventListener("click", () => {
  openStats();
});

document.getElementById("stats-close").addEventListener("click", () => {
  closeStats();
});

document.getElementById("stats-overlay").addEventListener("click", (ev) => {
  if (ev.target === document.getElementById("stats-overlay")) {
    closeStats();
  }
});

document.querySelectorAll(".stats-tab").forEach((btn) => {
  btn.addEventListener("click", () => {
    setStatsTab(btn.getAttribute("data-stats-tab"));
  });
});

const statsPeriod = document.getElementById("stats-period");
if (statsPeriod) {
  statsPeriod.addEventListener("change", () => {
    _statsPeriod = String(statsPeriod.value || "all");
    renderStatsPanel(_statsReports);
  });
}

document.getElementById("btn-empire").addEventListener("click", () => {
  openEmpire();
});

document.getElementById("empire-close").addEventListener("click", () => {
  closeEmpire();
});

document.getElementById("empire-refresh").addEventListener("click", () => {
  requestEmpireScan();
});

document.getElementById("empire-overlay").addEventListener("click", (ev) => {
  if (ev.target === document.getElementById("empire-overlay")) {
    closeEmpire();
  }
});

document.querySelectorAll(".empire-tab").forEach((btn) => {
  btn.addEventListener("click", () => {
    setEmpireTab(btn.getAttribute("data-empire-tab"));
  });
});

document.getElementById("empire-prod-period").addEventListener("change", (ev) => {
  empireProdPeriod = String(ev.target.value || "hourly");
  if (lastEmpireData) renderEmpire(lastEmpireData);
});

document.getElementById("btn-calc").addEventListener("click", () => {
  openCalc();
});

document.getElementById("calc-close").addEventListener("click", () => {
  closeCalc();
});

document.getElementById("calc-overlay").addEventListener("click", (ev) => {
  if (ev.target === document.getElementById("calc-overlay")) {
    closeCalc();
  }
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
  runCalc();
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

document.getElementById("btn-logs").addEventListener("click", () => {
  openLogs();
});

document.getElementById("logs-close").addEventListener("click", () => {
  closeLogs();
});

document.getElementById("logs-clear-view").addEventListener("click", () => {
  const body = document.getElementById("logs-body");
  if (body) body.textContent = "";
});

document.getElementById("logs-overlay").addEventListener("click", (ev) => {
  if (ev.target === document.getElementById("logs-overlay")) {
    closeLogs();
  }
});

document.getElementById("logs-body").addEventListener("scroll", () => {
  const body = document.getElementById("logs-body");
  if (!body) return;
  logsStickBottom =
    body.scrollHeight - body.scrollTop - body.clientHeight < 40;
});

let autobuildTimer = null;
let autobuildClock = null;
let autobuildSelectedId = "";
let lastAutobuildData = null;
let autobuildView = "time";
let abZoom = 1;
let abFocusTime = null;
let abFocusAnchor = null;
let abDrag = null;

function escText(value) {
  return String(value ?? "").replace(/[&<>"']/g, (ch) => ({
    "&": "&amp;",
    "<": "&lt;",
    ">": "&gt;",
    '"': "&quot;",
    "'": "&#39;",
  }[ch]));
}

function fmtCost(cost) {
  const parts = [];
  if (cost.metal) parts.push(fmtNum(cost.metal) + " m");
  if (cost.crystal) parts.push(fmtNum(cost.crystal) + " k");
  if (cost.deuterium) parts.push(fmtNum(cost.deuterium) + " d");
  return parts.join(" · ") || "0";
}

function fmtClock(unix) {
  if (!unix) return "—";
  return new Date(Number(unix) * 1000).toLocaleString("pl-PL", {
    day: "2-digit",
    month: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
  });
}

function fmtHms(unix) {
  if (!unix) return "—";
  return new Date(Number(unix) * 1000).toLocaleTimeString("pl-PL", {
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
  });
}

function fmtStamp(unix, mode) {
  const clock = fmtHms(unix);
  const sec = Number(unix) - Date.now() / 1000;
  if (sec <= 0) return clock + (mode === "start" ? " (trwa)" : " (koniec)");
  return clock + " (" + fmtDuration(sec) + ")";
}

function abStamp(unix, mode) {
  return '<span class="ab-stamp" data-end="' + unix + '" data-countdown="' + mode + '">' +
    escText(fmtStamp(unix, mode)) + "</span>";
}

function fmtCountdown(unix, mode, prefix) {
  const sec = Number(unix) - Date.now() / 1000;
  const lead = prefix || "";
  if (sec <= 0) {
    if (mode === "start") return lead + "trwa";
    if (mode === "stop") return "koniec";
    return "koniec";
  }
  return lead + fmtDuration(sec);
}

function fmtLeft(unix) {
  return fmtCountdown(unix, "stop", "");
}

function fmtLeftLabel(unix, prefix) {
  const mode = String(prefix || "").toLowerCase().includes("start") ? "start" : "stop";
  return fmtCountdown(unix, mode, prefix);
}

function renderAutobuild(data) {
  lastAutobuildData = data;
  const body = document.getElementById("autobuild-body");
  const meta = document.getElementById("autobuild-meta");
  const note = document.getElementById("autobuild-note");
  note.textContent = data.note || "";
  meta.textContent = data.live ? "włączone" : "wyłączone";
  const planets = data.planets || [];
  if (!planets.length) {
    body.innerHTML = '<p class="fleets-empty">Brak planet w Imperium.</p>';
    return;
  }
  if (!planets.some((p) => String(p.id) === String(autobuildSelectedId))) {
    autobuildSelectedId = String(planets[0].id || "");
  }
  const selected = planets.find((p) => String(p.id) === String(autobuildSelectedId)) || planets[0];
  const panel = document.querySelector(".autobuild-panel");
  if (panel) panel.classList.toggle("is-time", autobuildView === "time");
  body.innerHTML =
    '<div class="autobuild-layout">' +
    '<div class="autobuild-detail">' + renderAutobuildPlanet(selected, data) + "</div>" +
    '<aside class="autobuild-nav" aria-label="Planety">' +
    planets.map(renderAutobuildNavItem).join("") +
    "</aside></div>";
  const nextScroll = document.querySelector(".ab-time-scroll");
  if (nextScroll) {
    const focus = abFocusTime != null ? abFocusTime : Date.now() / 1000;
    abCenterTimeline(nextScroll, focus, abFocusAnchor);
    abFocusAnchor = null;
    if (abFocusTime == null) abFocusTime = focus;
  }
  tickAutobuildClocks();
}

function renderAutobuildNavItem(planet) {
  const on = planet.enabled !== false;
  const id = String(planet.id || "");
  const active = id === String(autobuildSelectedId);
  const queue = planet.queue || [];
  const running = queue.find((row) => row.state === "buduje się");
  const hint = running
    ? escText(running.name) + (running.to ? " → " + running.to : "")
    : (planet.return_at ? "powrót " + fmtClock(planet.return_at) : (on ? "czeka" : "wyłączona"));
  return (
    '<button type="button" class="autobuild-nav-item' +
    (active ? " is-active" : "") +
    (on ? "" : " is-off") +
    '" data-select-planet="' + escText(id) + '">' +
    '<span class="ab-nav-name">' + escText(planet.name) + "</span>" +
    '<span class="ab-nav-coords">' + escText(planet.coords || "") + "</span>" +
    '<span class="ab-nav-hint">' + hint + "</span>" +
    (running
      ? '<span class="ab-nav-time ab-countdown" data-end="' + running.end + '">' + fmtLeft(running.end) + "</span>"
      : "") +
    "</button>"
  );
}

function renderAutobuildPlanet(planet, data) {
  const on = planet.enabled !== false;
  const lv = planet.levels || {};
  const res = planet.resources || {};
  const seen = planet.seen_at ? "odczyt " + fmtClock(planet.seen_at) : "brak odczytu";
  const queue = planet.queue || [];
  const plan = planet.plan || [];
  const running = queue.find((row) => row.state === "buduje się");
  const waiting = queue.filter((row) => row.state !== "buduje się");

  const incoming = (planet.incoming || []).map((row) => {
    const bits = [];
    if (row.metal) bits.push(fmtNum(row.metal) + " m");
    if (row.crystal) bits.push(fmtNum(row.crystal) + " k");
    if (row.deuterium) bits.push(fmtNum(row.deuterium) + " d");
    return '<div class="ab-visit is-cargo">' + escText(row.label || "Dolot") + ' <strong>' + fmtClock(row.at) +
      "</strong> · " + bits.join(" · ") +
      ' · zostało <span class="ab-countdown" data-end="' + row.at + '">' + fmtLeft(row.at) + "</span></div>";
  }).join("");

  const visit = planet.return_at
    ? '<div class="ab-visit">Bot wróci <strong>' + fmtClock(planet.return_at) +
      '</strong> · zostało <span class="ab-countdown" data-end="' + planet.return_at + '">' +
      fmtLeft(planet.return_at) + "</span></div>"
    : (on && planet.seen_at ? '<div class="ab-visit is-idle">Czeka na kolejny próg kolejki / surowce</div>' : "");

  const stats = planet.seen_at
    ? '<div class="ab-stats">' +
      '<div class="ab-stat"><span class="ab-stat-label">Kopalnie M/K/D</span><span class="ab-stat-value">' +
      (lv["1"] || 0) + " / " + (lv["2"] || 0) + " / " + (lv["3"] || 0) + "</span></div>" +
      '<div class="ab-stat"><span class="ab-stat-label">Elektrownia · sat</span><span class="ab-stat-value">' +
      (lv["4"] || 0) + " · " + fmtNum(planet.satellites || 0) + "</span></div>" +
      '<div class="ab-stat"><span class="ab-stat-label">Energia</span><span class="ab-stat-value">' +
      (planet.energy_balance == null ? "—" : fmtNum(planet.energy_produced) + " / " + fmtNum(planet.energy_used) +
        (planet.incoming_energy ? " (+" + fmtNum(planet.incoming_energy) + ")" : "")) +
      "</span></div>" +
      '<div class="ab-stat"><span class="ab-stat-label">Surowce</span><span class="ab-stat-value">' +
      fmtNum(res.metal) + " / " + fmtNum(res.crystal) + " / " + fmtNum(res.deuterium) + "</span></div>" +
      '<div class="ab-stat"><span class="ab-stat-label">Produkcja teraz/h</span><span class="ab-stat-value">' +
      (planet.hourly_current || planet.hourly || []).map(fmtNum).join(" / ") + "</span></div>" +
      '<div class="ab-stat"><span class="ab-stat-label">Potencjał/h</span><span class="ab-stat-value">' +
      (planet.hourly_potential || planet.hourly || []).map(fmtNum).join(" / ") +
      (planet.hourly_paused && planet.hourly_paused.length
        ? ' <span class="ab-pause">pauza: ' + planet.hourly_paused.join(", ") + "</span>"
        : "") +
      "</span></div></div>"
    : "";

  const nowBlock = running
    ? '<div class="ab-now">' +
      '<div class="ab-now-head"><span class="ab-badge is-run">Buduje się</span>' +
      '<span class="ab-countdown ab-countdown-lg">' + abStamp(running.end, "stop") + "</span></div>" +
      '<div class="ab-now-title">' + escText(running.name) + (running.to ? " → " + running.to : "") + "</div>" +
      '<div class="ab-now-meta">koniec ' + abStamp(running.end, "stop") +
      (running.paid ? " · surowce już pobrane" : " · koszt " + fmtCost(running.cost || {})) + "</div>" +
      abProgress(running.start, running.end) +
      "</div>"
    : (planet.seen_at
      ? '<div class="ab-now is-empty"><span class="ab-badge">Kolejka pusta</span><span>Nic się teraz nie buduje</span></div>'
      : "");

  const waitList = waiting.length
    ? '<div class="ab-list">' + waiting.map((row, i) => {
      return '<div class="ab-item">' +
        '<div class="ab-item-main"><span class="ab-item-idx">' + (i + 2) + "</span>" +
        '<div><div class="ab-item-title">' + escText(row.name) + (row.to ? " → " + row.to : "") + "</div>" +
        '<div class="ab-item-sub">start ' + abStamp(row.start, "start") + " · stop " + abStamp(row.end, "stop") +
        (row.paid ? " · opłacone" : " · " + fmtCost(row.cost || {})) + "</div></div></div>" +
        '<div class="ab-item-time">' + abStamp(row.end, "stop") +
        '<span class="ab-item-hint">stop</span></div></div>';
    }).join("") + "</div>"
    : "";

  const queueSection = planet.seen_at
    ? '<section class="ab-section ab-list-only"><h4>W kolejce gry</h4>' + nowBlock + waitList + "</section>"
    : "";

  const planSection = plan.length
    ? '<section class="ab-section ab-list-only"><h4>Plan bota (dołoży)</h4><div class="ab-list">' +
      plan.map((row, i) => {
        return '<div class="ab-item is-plan">' +
          '<div class="ab-item-main"><span class="ab-item-idx">' + (i + 1) + "</span>" +
          '<div><div class="ab-item-title">' + escText(row.label) + "</div>" +
          '<div class="ab-item-sub">' + escText(row.reason || "") +
          (row.cost ? " · " + fmtCost(row.cost) : "") + "</div>" +
          '<div class="ab-item-sub">start ' + abStamp(row.start, "start") + " · stop " + abStamp(row.end, "stop") + "</div></div></div>" +
          "</div>";
      }).join("") + "</div></section>"
    : (planet.seen_at && on
      ? '<section class="ab-section ab-list-only"><h4>Plan bota</h4><p class="ab-empty">Na razie nic nie dokłada.</p></section>'
      : "");

  const viewToggle =
    '<div class="ab-view-toggle" role="group" aria-label="Widok planu">' +
    '<button type="button" data-ab-view="list"' + (autobuildView === "list" ? ' class="is-on"' : "") + ">Lista</button>" +
    '<button type="button" data-ab-view="time"' + (autobuildView === "time" ? ' class="is-on"' : "") + ">Oś czasu</button>" +
    "</div>";

  const timeline = autobuildView === "time"
    ? renderAutobuildTimeline(planet, data || {})
    : "";

  return (
    '<article class="autobuild-planet' + (on ? "" : " is-off") + (autobuildView === "time" ? " is-time" : "") + '">' +
    '<header class="ab-head"><div><h3>' + escText(planet.name) + "</h3>" +
    '<div class="ab-sub">' + escText(planet.coords || "") + " · " + seen + "</div></div>" +
    viewToggle +
    '<label class="autobuild-switch"><input type="checkbox" data-planet="' + escText(planet.id) + '"' +
    (on ? " checked" : "") + " /> buduj</label></header>" +
    (planet.status ? '<p class="ab-status">' + escText(planet.status) + "</p>" : "") +
    visit +
    incoming +
    stats +
    timeline +
    queueSection +
    planSection +
    "</article>"
  );
}

function renderAutobuildTimeline(planet, data) {
  const now = Date.now() / 1000;
  const slots = Number(data.queue_slots) || 5;
  const refillAt = Number(data.refill_at);
  const refill = Number.isFinite(refillAt) ? refillAt : 2;
  const queued = (planet.queue || []).map((row) => ({
    name: (row.name || "Budynek") + (row.to ? " → " + row.to : ""),
    start: Number(row.start),
    end: Number(row.end),
    lane: "building",
    tone: "queue",
  })).filter((row) => row.end > row.start);
  const yard = (planet.shipyard || []).map((row) => ({
    name: row.name || "Stocznia",
    start: Number(row.start),
    end: Number(row.end),
    lane: "shipyard",
    tone: "queue",
  })).filter((row) => row.end > row.start);
  const ahead = (planet.timeline || planet.plan || []).map((row) => ({
    name: row.label || "Budowa",
    start: Number(row.start),
    end: Number(row.end),
    lane: row.lane === "shipyard" || /satelit/i.test(row.label || "") ? "shipyard" : "building",
    tone: row.funds === "short" ? "short" : "ready",
  })).filter((row) => row.end > row.start);
  const segs = queued.concat(yard, ahead).sort((a, b) => a.start - b.start || a.end - b.end);
  if (!segs.length) {
    return '<p class="ab-empty">Brak budów na osi czasu.</p>';
  }
  const t0 = Math.min(now, ...segs.map((row) => row.start));
  const t1 = Math.max(...segs.map((row) => row.end));
  const span = Math.max(60, t1 - t0);
  const host = document.querySelector(".ab-time-scroll");
  const viewW = Math.max(680, (host && host.clientWidth) || Math.min(window.innerWidth - 320, 1000));
  const shortest = Math.max(30, Math.min(...segs.map((row) => row.end - row.start)));
  const zoomMin = 0.28;
  const zoomMax = Math.max(2, Math.min(24, (260 / shortest) / (viewW / span)));
  abZoom = Math.min(zoomMax, Math.max(zoomMin, abZoom));
  const width = Math.max(160, Math.round(viewW * abZoom));
  const laneH = 86;
  const yardTop = laneH + 18;
  segs.forEach((row) => {
    row.top = row.lane === "shipyard" ? yardTop : 0;
  });
  const blocks = segs.map((row) => {
    const left = ((row.start - t0) / span) * width;
    const w = Math.max(10, ((row.end - row.start) / span) * width);
    return abTimelineBlock(row, left, w);
  }).join("");
  const refills = ((planet.refill_marks && planet.refill_marks.length)
    ? planet.refill_marks
    : autobuildRefillMarks(queued, ahead, slots, refill)
  ).map((mark) => abSnapRefill(mark, segs)).filter(Boolean);
  const marks = refills.map((mark) => {
    const left = ((mark.at - t0) / span) * width;
    const add = mark.add || mark.names || [];
    const addList = add.length
      ? add.map((name) => "<li>" + escText(name) + "</li>").join("")
      : '<li class="ab-refill-none">' + escText(mark.why || "nic nie dołoży") + "</li>";
    const queue = mark.queue || [];
    const queueBlock = queue.length
      ? '<div class="ab-refill-queue"><span class="ab-refill-queue-label">W kolejce wtedy</span><ul>' +
        queue.map((name) => "<li>" + escText(name) + "</li>").join("") + "</ul></div>"
      : "";
    const pinTitle = add.length ? add.join(", ") : (mark.why || "brak dokładek");
    return '<div class="ab-refill" data-jump-at="' + mark.at + '" style="left:' + left.toFixed(1) + 'px">' +
      '<span class="ab-refill-pin" title="' + escText(pinTitle) + '"></span>' +
      '<div class="ab-refill-card"><strong>' + escText(planet.name || "Planeta") + " · uzupełnienie " +
      abStamp(mark.at, "start") +
      '</strong><span class="ab-refill-add-label">Bot dołoży</span><ul class="ab-refill-add">' + addList +
      "</ul>" + queueBlock + "</div></div>";
  }).join("");
  const nowLeft = ((Math.min(Math.max(now, t0), t1) - t0) / span) * width;
  const trackH = yardTop + laneH;
  const ticks = autobuildTicks(t0, t1, span, width);
  return '<section class="ab-section ab-time-only"><h4>Oś czasu · kółko przybliża, przeciągnij w bok</h4>' +
    '<div class="ab-time-scroll" data-ab-timeline data-zoom-min="' + zoomMin + '" data-zoom-max="' + zoomMax + '">' +
    '<div class="ab-time-track" data-t0="' + t0 + '" data-t1="' + t1 + '" style="width:' + width +
    "px;min-height:" + trackH + 'px">' +
    '<div class="ab-time-now" data-jump-at="' + now + '" style="left:' + nowLeft.toFixed(1) + 'px"></div>' +
    '<div class="ab-lane-label is-build" style="top:0">Budynki</div>' +
    '<div class="ab-lane-label is-yard" style="top:' + yardTop + 'px">Stocznia</div>' +
    ticks + marks + blocks +
    "</div></div>" +
    '<div class="ab-time-jumps">' +
    '<button type="button" data-ab-jump="prev">← poprzedni budynek / uzupełnienie</button>' +
    '<button type="button" data-ab-jump="next">następny budynek / uzupełnienie →</button>' +
    "</div></section>";
}

function abSnapRefill(mark, segs) {
  const at = Number(mark.at);
  if (!Number.isFinite(at)) return null;
  let best = null;
  let bestDist = 3;
  segs.forEach((row) => {
    if (row.lane === "shipyard") return;
    [row.start, row.end].forEach((edge) => {
      const dist = Math.abs(edge - at);
      if (dist < bestDist) {
        bestDist = dist;
        best = edge;
      }
    });
  });
  if (best == null) return null;
  return Object.assign({}, mark, { at: best });
}

function abTimelineBlock(row, left, w) {
  const tip = escText(row.name) + " · start " + fmtStamp(row.start, "start") + " · stop " + fmtStamp(row.end, "stop");
  const kind = " is-" + (row.tone || "ready");
  let density = " is-thin";
  if (w >= 168) density = " is-full";
  else if (w >= 108) density = " is-mid";
  else if (w >= 52) density = " is-name";
  const body =
    '<div class="ab-block-name">' + escText(row.name) + "</div>" +
    '<div class="ab-block-when">' +
    '<div class="ab-block-row ab-row-start"><span class="ab-block-tag">start</span>' + abStamp(row.start, "start") + "</div>" +
    '<div class="ab-block-row ab-row-end"><span class="ab-block-tag">stop</span>' + abStamp(row.end, "stop") + "</div></div>";
  return '<div class="ab-block' + kind + density + '" data-jump-at="' + row.start + '" style="left:' + left.toFixed(1) +
    "px;width:" + w.toFixed(1) + "px;top:" + row.top + 'px" title="' + tip + '">' +
    '<i class="ab-sq is-start"></i>' + body + '<i class="ab-sq is-stop"></i></div>';
}

function abTimelineTimeAt(scroll, clientOffset) {
  const track = scroll.querySelector(".ab-time-track");
  if (!track) return null;
  const t0 = Number(track.dataset.t0);
  const t1 = Number(track.dataset.t1);
  const span = Math.max(1, t1 - t0);
  const width = track.offsetWidth || 1;
  return t0 + ((scroll.scrollLeft + clientOffset) / width) * span;
}

function abCenterTimeline(scroll, time, anchorPx) {
  const track = scroll.querySelector(".ab-time-track");
  if (!track) return;
  const t0 = Number(track.dataset.t0);
  const t1 = Number(track.dataset.t1);
  const span = Math.max(1, t1 - t0);
  const x = ((time - t0) / span) * track.offsetWidth;
  const anchor = anchorPx == null ? scroll.clientWidth / 2 : anchorPx;
  scroll.scrollLeft = Math.max(0, x - anchor);
}

function autobuildTicks(t0, t1, span, width) {
  const minGap = 84;
  let step = span > 48 * 3600 ? 12 * 3600 : span > 24 * 3600 ? 6 * 3600 : span > 8 * 3600 ? 3600 : 1800;
  while (step < span && width / (span / step) < minGap) step *= 2;
  const first = Math.ceil(t0 / step) * step;
  let html = "";
  let prevLeft = -minGap * 2;
  const withDate = span > 20 * 3600;
  for (let t = first; t < t1; t += step) {
    const left = ((t - t0) / span) * width;
    if (left - prevLeft < minGap) continue;
    prevLeft = left;
    const d = new Date(t * 1000);
    const label = withDate
      ? d.toLocaleString("pl-PL", { day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit" })
      : d.toLocaleTimeString("pl-PL", { hour: "2-digit", minute: "2-digit" });
    html += '<div class="ab-tick" style="left:' + left.toFixed(1) + 'px"><i></i>' + escText(label) + "</div>";
  }
  return html;
}

function autobuildRefillMarks(queued, planned, slots, refillAt) {
  const enqueued = queued.slice();
  const marks = [];
  let index = 0;
  while (index < planned.length) {
    const step = planned[index];
    const busy = enqueued.filter((row) => row.end > step.start + 0.5).length;
    const room = Math.max(1, slots - busy);
    const names = [];
    while (index < planned.length && names.length < room) {
      names.push(planned[index].name);
      enqueued.push(planned[index]);
      index += 1;
    }
    if (busy <= refillAt) marks.push({ at: step.start, names });
  }
  return marks;
}

function abProgress(start, end) {
  const s = Number(start);
  const e = Number(end);
  if (!s || !e || e <= s) return "";
  return '<div class="ab-progress" data-start="' + s + '" data-end="' + e + '"><i style="width:0%"></i></div>';
}

function tickAutobuildClocks() {
  const now = Date.now() / 1000;
  document.querySelectorAll("#autobuild-body [data-end]").forEach((el) => {
    const end = el.getAttribute("data-end");
    const prefix = el.getAttribute("data-prefix") || "";
    const mode = el.getAttribute("data-countdown");
    if (mode === "start" || mode === "stop") {
      el.textContent = el.classList.contains("ab-stamp") ? fmtStamp(end, mode) : fmtCountdown(end, mode, prefix);
      return;
    }
    el.textContent = prefix ? fmtLeftLabel(end, prefix) : fmtLeft(end);
  });
  document.querySelectorAll("#autobuild-body .ab-progress").forEach((el) => {
    const start = Number(el.getAttribute("data-start"));
    const end = Number(el.getAttribute("data-end"));
    const bar = el.querySelector("i");
    if (!bar || !start || !end || end <= start) return;
    const pct = Math.max(0, Math.min(100, ((now - start) / (end - start)) * 100));
    bar.style.width = pct.toFixed(1) + "%";
  });
}

async function refreshAutobuild() {
  const body = document.getElementById("autobuild-body");
  try {
    const data = await (await fetch("/api/autobuild/plan")).json();
    renderAutobuild(data);
  } catch (err) {
    if (body && !body.querySelector(".autobuild-planet")) {
      body.innerHTML = '<p class="fleets-empty">Nie udało się policzyć planu.</p>';
    }
  }
}

async function openAutobuild() {
  document.getElementById("autobuild-overlay").hidden = false;
  document.getElementById("autobuild-body").innerHTML = '<p class="fleets-empty">Liczę plan…</p>';
  await refreshAutobuild();
  if (autobuildTimer) clearInterval(autobuildTimer);
  if (autobuildClock) clearInterval(autobuildClock);
  autobuildTimer = setInterval(refreshAutobuild, 10000);
  autobuildClock = setInterval(tickAutobuildClocks, 1000);
}

function closeAutobuild() {
  document.getElementById("autobuild-overlay").hidden = true;
  if (autobuildTimer) clearInterval(autobuildTimer);
  if (autobuildClock) clearInterval(autobuildClock);
  autobuildTimer = null;
  autobuildClock = null;
}

document.getElementById("btn-autobuild").addEventListener("click", () => {
  openAutobuild();
});

document.getElementById("autobuild-close").addEventListener("click", () => {
  closeAutobuild();
});

document.getElementById("autobuild-overlay").addEventListener("click", (ev) => {
  if (ev.target === document.getElementById("autobuild-overlay")) closeAutobuild();
});

document.getElementById("autobuild-body").addEventListener("wheel", (ev) => {
  const scroll = ev.target.closest("[data-ab-timeline]");
  if (!scroll || autobuildView !== "time") return;
  ev.preventDefault();
  const zoomIn = ev.deltaY < 0;
  const rect = scroll.getBoundingClientRect();
  const anchor = zoomIn ? ev.clientX - rect.left : scroll.clientWidth / 2;
  const time = abTimelineTimeAt(scroll, anchor);
  if (time == null) return;
  const minZ = Number(scroll.dataset.zoomMin) || 0.28;
  const maxZ = Number(scroll.dataset.zoomMax) || 12;
  const next = abZoom * (zoomIn ? 1.14 : 1 / 1.14);
  abZoom = Math.min(maxZ, Math.max(minZ, next));
  abFocusTime = time;
  abFocusAnchor = anchor;
  if (lastAutobuildData) renderAutobuild(lastAutobuildData);
}, { passive: false });

document.getElementById("autobuild-body").addEventListener("pointerdown", (ev) => {
  const scroll = ev.target.closest("[data-ab-timeline]");
  if (!scroll || ev.button !== 0 || ev.target.closest("button")) return;
  abDrag = { scroll, x: ev.clientX, left: scroll.scrollLeft, moved: false };
  scroll.setPointerCapture(ev.pointerId);
  scroll.classList.add("is-drag");
});

document.getElementById("autobuild-body").addEventListener("pointermove", (ev) => {
  if (!abDrag) return;
  const dx = ev.clientX - abDrag.x;
  if (Math.abs(dx) > 3) abDrag.moved = true;
  abDrag.scroll.scrollLeft = abDrag.left - dx;
});

function abEndDrag(ev) {
  if (!abDrag) return;
  const scroll = abDrag.scroll;
  scroll.classList.remove("is-drag");
  const time = abTimelineTimeAt(scroll, scroll.clientWidth / 2);
  if (time != null) abFocusTime = time;
  abFocusAnchor = null;
  abDrag = null;
  if (ev && scroll.hasPointerCapture && scroll.hasPointerCapture(ev.pointerId)) {
    scroll.releasePointerCapture(ev.pointerId);
  }
}

document.getElementById("autobuild-body").addEventListener("pointerup", abEndDrag);
document.getElementById("autobuild-body").addEventListener("pointercancel", abEndDrag);

document.getElementById("autobuild-body").addEventListener("click", (ev) => {
  const jump = ev.target.closest("[data-ab-jump]");
  if (jump) {
    const scroll = document.querySelector("[data-ab-timeline]");
    if (!scroll) return;
    const center = abTimelineTimeAt(scroll, scroll.clientWidth / 2);
    const times = [...scroll.querySelectorAll("[data-jump-at]")]
      .map((el) => Number(el.dataset.jumpAt))
      .filter((t) => Number.isFinite(t))
      .sort((a, b) => a - b);
    const unique = [...new Set(times.map((t) => Math.round(t)))];
    const dir = jump.getAttribute("data-ab-jump");
    const hit = dir === "next"
      ? unique.find((t) => t > center + 2)
      : [...unique].reverse().find((t) => t < center - 2);
    if (hit == null) return;
    abFocusTime = hit;
    abFocusAnchor = null;
    abCenterTimeline(scroll, hit, null);
    return;
  }
  const view = ev.target.closest("[data-ab-view]");
  if (view) {
    const next = view.getAttribute("data-ab-view") || "list";
    if (next !== autobuildView) {
      autobuildView = next;
      if (lastAutobuildData) renderAutobuild(lastAutobuildData);
    }
    return;
  }
  const btn = ev.target.closest("[data-select-planet]");
  if (!btn) return;
  const id = btn.getAttribute("data-select-planet") || "";
  if (!id || id === String(autobuildSelectedId)) return;
  autobuildSelectedId = id;
  abFocusTime = Date.now() / 1000;
  abFocusAnchor = null;
  if (lastAutobuildData) renderAutobuild(lastAutobuildData);
});

document.getElementById("autobuild-body").addEventListener("change", async (ev) => {
  const box = ev.target.closest("[data-planet]");
  if (!box) return;
  box.disabled = true;
  try {
    await fetch("/api/autobuild/planet", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ id: box.getAttribute("data-planet"), enabled: box.checked }),
    });
    await refreshAutobuild();
  } finally {
    box.disabled = false;
  }
});

document.addEventListener("keydown", (ev) => {
  if (ev.key === "Escape") {
    closeLogs();
    closeSettings();
    closeStats();
    closeEmpire();
    closeCalc();
    closeAutobuild();
  }
});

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
  setTimeout(() => {
    const tick = setInterval(async () => {
      try {
        await fetch("/api/status");
        clearInterval(tick);
        location.reload();
      } catch (_) {}
    }, 800);
  }, 1500);
});

(function initFleetsSort() {
  const sel = document.getElementById("fleets-sort");
  if (!sel) return;
  sel.value = loadSavedFleetsSort();
  sel.addEventListener("change", () => {
    const mode = readFleetsSort();
    try {
      localStorage.setItem(FLEETS_SORT_KEY, mode);
    } catch (_) {}
    if (lastFleetsData) renderFleets(lastFleetsData);
  });
})();

const SIM_RES = [
  { key: "metal", label: "Metal", color: "#b9c4d4" },
  { key: "crystal", label: "Kryształ", color: "#5dce7a" },
  { key: "deuterium", label: "Deuter", color: "#6eb6ff" },
];
let simSelectedId = "";
let simAccount = null;
let simTick = null;
let simPull = null;

function simRate(planet, key) {
  const calc = planet.hourly && planet.hourly[key];
  if (calc != null) return Number(calc) || 0;
  const game = planet.production && planet.production[key];
  return Math.floor(Number(game) || 0);
}

function simSpanHours(planet) {
  let longest = 0;
  for (const row of SIM_RES) {
    const have = Number(planet.resources[row.key]) || 0;
    const cap = Number(planet.storage[row.key]) || 0;
    const rate = simRate(planet, row.key);
    if (rate > 0 && have < cap) longest = Math.max(longest, (cap - have) / rate);
  }
  if (longest <= 0) return 48;
  return Math.max(6, Math.min(24 * 21, longest * 1.08));
}

function simPath(planet, row, hours, xOf, yOf) {
  const have = Number(planet.resources[row.key]) || 0;
  const cap = Number(planet.storage[row.key]) || 0;
  const rate = simRate(planet, row.key);
  const steps = 64;
  let d = "";
  for (let i = 0; i <= steps; i++) {
    const h = (hours * i) / steps;
    let amount = have + rate * h;
    if (cap > 0 && have >= cap) amount = have;
    else if (rate > 0 && cap > 0 && amount > cap) amount = cap;
    d += (i === 0 ? "M" : "L") + xOf(h).toFixed(1) + " " + yOf(amount).toFixed(1) + " ";
  }
  return d;
}

function simBends(planet, row, index, hours, xOf, yOf, top, rowH) {
  const rows = planet.build_queue || [];
  const t0 = Number(planet.timeline && planet.timeline.from) || 0;
  const which = { metal: 0, crystal: 1, deuterium: 2 }[row.key];
  let marks = "";
  rows.forEach((item) => {
    const delta = (item.hourly_delta || [])[which] || 0;
    if (!delta) return;
    const h = (Number(item.end) - t0) / 3600;
    if (h <= 0 || h > hours) return;
    const x = xOf(h);
    marks += '<line x1="' + x.toFixed(1) + '" y1="' + (top + 28) + '" x2="' + x.toFixed(1) + '" y2="' + (top + rowH - 16) + '" stroke="' + row.color + '" stroke-dasharray="2 3" opacity="0.9" />';
    marks += '<text x="' + (x + 4).toFixed(1) + '" y="' + (top + 40 + index) + '" fill="' + row.color + '" font-size="11">+' + simFmt(delta) + "/h</text>";
  });
  return marks;
}

function simQueueText(planet) {
  const rows = planet.build_queue || [];
  if (!rows.length) return "<p class=\"hint\">Kolejka budynków pusta.</p>";
  return "<ol class=\"sim-queue\">" + rows.map((row, index) => {
    const role = index === 0 ? "w budowie" : "zaplanowane";
    return "<li><b>" + escText(row.name || ("#" + row.id)) + "</b> → " + row.to +
      " · " + role + " · " + simClock(row.start) + " – " + simClock(row.end) + "</li>";
  }).join("") + "</ol>";
}

function simClock(unix) {
  const ms = Number(unix) * 1000;
  if (!ms) return "—";
  const date = new Date(ms);
  const p = (n) => String(n).padStart(2, "0");
  return p(date.getDate()) + "." + p(date.getMonth() + 1) + " " + p(date.getHours()) + ":" + p(date.getMinutes());
}

function simChart(planet) {
  const points = (planet.timeline && planet.timeline.points) || [];
  const hours = points.length ? Math.max(6, points[points.length - 1].h) : simSpanHours(planet);
  const w = 920;
  const rowH = 132;
  const h = rowH * SIM_RES.length + 28;
  const pad = { l: 92, r: 16, t: 8, b: 8 };
  const xOf = (hour) => pad.l + (hour / hours) * (w - pad.l - pad.r);
  let body = "";
  const bits = [];
  SIM_RES.forEach((row, index) => {
    const top = index * rowH;
    const have = Number(planet.resources[row.key]) || 0;
    const cap = Number(planet.storage[row.key]) || 0;
    const rate = simRate(planet, row.key);
    const series = (planet.timeline && planet.timeline.points) || [];
    let ymax = Math.max(have, cap, 1);
    series.forEach((point) => {
      ymax = Math.max(ymax, Number(point[row.key]) || 0, Number(point["cap_" + row.key]) || 0);
    });
    const yOf = (amount) => top + pad.t + (1 - amount / ymax) * (rowH - pad.t - pad.b);
    const fill = rate > 0 && have < cap ? "pełny za " + simHourLabel((cap - have) / rate) : "już na suficie";
    body += '<text x="8" y="' + (top + 22) + '" fill="' + row.color + '" font-size="13">' + row.label + "</text>";
    for (let i = 0; i <= 4; i++) {
      const x = xOf((hours * i) / 4);
      body += '<line x1="' + x + '" y1="' + (top + pad.t) + '" x2="' + x + '" y2="' + (top + rowH - pad.b) + '" stroke="#243044" />';
      if (index === SIM_RES.length - 1) {
        body += '<text x="' + x + '" y="' + (h - 8) + '" fill="#8b97ab" font-size="12" text-anchor="middle">' + simHourLabel((hours * i) / 4) + "</text>";
      }
    }
    const points = (planet.timeline && planet.timeline.points) || [];
    if (points.length > 1) {
      const capKey = "cap_" + row.key;
      let capPath = "";
      let line = "";
      points.forEach((point, at) => {
        capPath += (at === 0 ? "M" : "L") + xOf(point.h).toFixed(1) + " " + yOf(Math.min(point[capKey], ymax)).toFixed(1) + " ";
        line += (at === 0 ? "M" : "L") + xOf(point.h).toFixed(1) + " " + yOf(point[row.key]).toFixed(1) + " ";
      });
      body += '<path d="' + capPath + '" fill="none" stroke="' + row.color + '" stroke-dasharray="5 4" />';
      body += '<path d="' + line + '" fill="none" stroke="' + row.color + '" stroke-width="2.4" />';
      body += simBends(planet, row, index, hours, xOf, yOf, top, rowH);
    } else {
      const yCap = yOf(Math.min(cap, ymax));
      body += '<line x1="' + pad.l + '" y1="' + yCap + '" x2="' + (w - pad.r) + '" y2="' + yCap + '" stroke="' + row.color + '" stroke-dasharray="5 4" />';
      body += '<path d="' + simPath(planet, row, hours, xOf, yOf) + '" fill="none" stroke="' + row.color + '" stroke-width="2.4" />';
    }
    bits.push(
      '<span><i class="sim-swatch" style="background:' + row.color + '"></i>' +
      row.label + " " + simFmt(have) + " → sufit " + simFmt(cap) + " · " + simFmt(rate) + "/h · " + fill + "</span>"
    );
  });
  return (
    '<svg class="sim-chart" viewBox="0 0 ' + w + " " + h + '" role="img" aria-label="Wykres surowców">' +
    body + "</svg><div class=\"sim-legend\">" + bits.join("") + "</div>" + simQueueText(planet)
  );
}

function simHourLabel(hours) {
  const total = Math.max(0, Math.round(hours * 60));
  const d = Math.floor(total / (60 * 24));
  const h = Math.floor((total % (60 * 24)) / 60);
  const m = total % 60;
  if (d > 0) return d + "d " + h + "g";
  if (h > 0) return h + "g " + m + "m";
  return m + "m";
}

function simFmt(n) {
  const v = Math.round(Number(n) || 0);
  return String(v).replace(/\B(?=(\d{3})+(?!\d))/g, " ");
}

function renderSim(data) {
  const planets = Object.values((data && data.planets) || {});
  const body = document.getElementById("sim-body");
  const meta = document.getElementById("sim-meta");
  const note = document.getElementById("sim-note");
  if (!planets.length) {
    body.innerHTML = '<p class="fleets-empty">Brak planet. Wgraj eksport konta.</p>';
    return;
  }
  if (!planets.some((p) => String(p.id) === String(simSelectedId))) simSelectedId = String(planets[0].id);
  const selected = planets.find((p) => String(p.id) === String(simSelectedId));
  meta.textContent = (data.player_name || "") + (data.exported_at ? " · eksport " + data.exported_at.replace("T", " ").slice(0, 16) : "");
  note.textContent = "U góry stan magazynu rośnie co sekundę obecną produkcją. Wykres i „kiedy uzbieramy” liczą też przyszłe skoki po budowach.";
  const nav = planets.map((p) => {
    const on = String(p.id) === String(simSelectedId);
    return (
      '<button type="button" class="autobuild-nav-item' + (on ? " is-active" : "") + '" data-sim-planet="' + escText(p.id) + '">' +
      '<span class="ab-nav-name">' + escText(p.name) + "</span>" +
      '<span class="ab-nav-coords">' + p.galaxy + ":" + p.system + ":" + p.position + "</span></button>"
    );
  }).join("");
  body.innerHTML =
    '<div class="autobuild-layout"><div class="autobuild-detail">' +
    '<div id="sim-live" class="sim-live"></div>' +
    simWhenHtml() +
    simChart(selected) +
    '</div><aside class="autobuild-nav" aria-label="Planety">' + nav + "</aside></div>";
  tickSimLive();
}

function simCurrentRate(planet, key) {
  if (planet.hourly && planet.hourly[key] != null) return Number(planet.hourly[key]) || 0;
  return Math.floor(Number(planet.production && planet.production[key]) || 0);
}

function simLiveAmount(planet, key) {
  const have = Number(planet.resources && planet.resources[key]) || 0;
  const cap = Number(planet.storage && planet.storage[key]) || 0;
  const rate = simCurrentRate(planet, key);
  const stamp = Number(planet.resources_at) || Number(simAccount && simAccount.resources_at) || 0;
  const sec = stamp > 0 ? Math.max(0, Date.now() / 1000 - stamp) : 0;
  let amount = have + rate * sec / 3600;
  if (cap > 0 && have < cap) amount = Math.min(cap, amount);
  return Math.floor(amount);
}

function tickSimLive() {
  const box = document.getElementById("sim-live");
  if (!box || !simAccount) return;
  const planet = (simAccount.planets || {})[simSelectedId];
  if (!planet) return;
  box.innerHTML = SIM_RES.map((row) => {
    const amount = simLiveAmount(planet, row.key);
    const cap = Number(planet.storage && planet.storage[row.key]) || 0;
    const rate = simCurrentRate(planet, row.key);
    return (
      '<div class="sim-live-cell"><span class="sim-live-name" style="color:' + row.color + '">' + row.label + "</span>" +
      '<b class="sim-live-amount">' + simFmt(amount) + "</b>" +
      '<span class="sim-live-rate">+' + simFmt(rate) + "/h · sufit " + simFmt(cap) + "</span></div>"
    );
  }).join("");
}

function simWhenHtml() {
  return (
    '<div class="sim-when">' +
    "<span>Kiedy uzbieramy</span>" +
    SIM_RES.map((row) =>
      '<label>' + row.label +
      '<input id="sim-when-' + row.key + '" class="sim-when-input" type="text" inputmode="numeric" value="' +
      escText(simWhenValue[row.key] || "") + '"></label>'
    ).join("") +
    '<span id="sim-when-msg"></span></div>'
  );
}

const simWhenValue = { metal: "", crystal: "", deuterium: "" };

function simWhenAnswer(planet) {
  const points = (planet.timeline && planet.timeline.points) || [];
  const parts = [];
  for (const row of SIM_RES) {
    const raw = String(simWhenValue[row.key] || "").replace(/\s/g, "");
    if (!raw) continue;
    const target = Number(raw);
    if (!target) continue;
    const nowAmt = simLiveAmount(planet, row.key);
    if (nowAmt >= target) {
      parts.push(row.label + " już jest");
      continue;
    }
    let hit = null;
    for (let i = 1; i < points.length; i++) {
      const a = points[i - 1];
      const b = points[i];
      const va = Number(a[row.key]);
      const vb = Number(b[row.key]);
      if (va >= target) { hit = a.h; break; }
      if (vb >= target && vb > va) {
        hit = a.h + (b.h - a.h) * (target - va) / (vb - va);
        break;
      }
    }
    parts.push(row.label + (hit == null ? " poza wykresem" : " za " + simHourLabel(hit)));
  }
  return parts.join(" · ");
}

async function openSim() {
  document.getElementById("sim-overlay").hidden = false;
  document.getElementById("sim-body").innerHTML = '<p class="fleets-empty">Ładuję planety…</p>';
  simAccount = await (await fetch("/api/account")).json();
  renderSim(simAccount);
  if (simTick) clearInterval(simTick);
  if (simPull) clearInterval(simPull);
  simTick = setInterval(tickSimLive, 1000);
  simPull = setInterval(pullSim, 5000);
}

function closeSim() {
  document.getElementById("sim-overlay").hidden = true;
  if (simTick) clearInterval(simTick);
  if (simPull) clearInterval(simPull);
  simTick = null;
  simPull = null;
}

async function pullSim() {
  if (document.getElementById("sim-overlay").hidden) return;
  try {
    simAccount = await (await fetch("/api/account")).json();
  } catch (_) {
    return;
  }
  tickSimLive();
  const msg = document.getElementById("sim-when-msg");
  const planet = simAccount.planets && simAccount.planets[simSelectedId];
  if (msg && planet) msg.textContent = simWhenAnswer(planet);
}

document.getElementById("btn-sim").addEventListener("click", () => { openSim(); });
document.getElementById("sim-close").addEventListener("click", closeSim);
document.getElementById("sim-overlay").addEventListener("click", (ev) => {
  if (ev.target === document.getElementById("sim-overlay")) closeSim();
});
document.getElementById("sim-body").addEventListener("input", (ev) => {
  const input = ev.target.closest(".sim-when-input");
  if (!input || !simAccount) return;
  const key = input.id.replace("sim-when-", "");
  simWhenValue[key] = input.value;
  const planet = simAccount.planets && simAccount.planets[simSelectedId];
  const msg = document.getElementById("sim-when-msg");
  if (msg && planet) msg.textContent = simWhenAnswer(planet);
});

document.getElementById("sim-body").addEventListener("click", (ev) => {
  const btn = ev.target.closest("[data-sim-planet]");
  if (!btn || !simAccount) return;
  simSelectedId = btn.getAttribute("data-sim-planet");
  renderSim(simAccount);
});

bindSettingsAutosave();
loadSettings().then(() => {
  refreshPlanets();
});
refreshStatus();
refreshFleets();
refreshPlanets();
setInterval(refreshStatus, 1000);
setInterval(refreshFleets, 1000);
setInterval(refreshPlanets, 1000);
