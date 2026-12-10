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

async function refreshStatus() {
  try {
    const data = await (await fetch("/api/status")).json();
    document.getElementById("state").textContent = data.state || "—";
    document.getElementById("message").textContent = data.message || "—";
    const notice = document.getElementById("notice");
    notice.textContent = data.notice || "—";
    notice.classList.toggle("alert", Boolean(data.notice));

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

function fmtSigned(n) {
  const v = Number(n) || 0;
  if (v > 0) return `+${v.toLocaleString("pl-PL")}`;
  return v.toLocaleString("pl-PL");
}

function expoBalanceHtml(stats) {
  if (!stats || !Number(stats.flights)) return "";
  const n = Number(stats.flights) || 0;
  const meta = [
    `${n} lot${n === 1 ? "" : n < 5 ? "y" : "ów"}`,
    stats.returned ? `OK ${stats.returned}` : "",
    stats.lost ? `utrata ${stats.lost}` : "",
    stats.with_loot ? `łup ${stats.with_loot}` : "",
  ]
    .filter(Boolean)
    .join(" · ");

  const shipParts = Object.entries(stats.ships_delta || {}).map(([k, v]) => {
    const n = Number(v) || 0;
    const cls = n > 0 ? "gain" : n < 0 ? "loss" : "";
    return `<span class="ship-delta ${cls}">${esc(k)} ${esc(fmtSigned(n))}</span>`;
  });
  const ships =
    shipParts.length > 0
      ? `<div class="expo-balance-row"><span class="expo-balance-label">Statki</span> ${shipParts.join(" · ")}</div>`
      : `<div class="expo-balance-row muted">Statki: bez zmian</div>`;

  const cargoParts = Object.entries(stats.cargo || {})
    .filter(([, v]) => Number(v) > 0)
    .map(
      ([k, v]) =>
        `<span class="ship-delta gain">${esc(k)} +${esc(Number(v).toLocaleString("pl-PL"))}</span>`
    );
  const cargo =
    cargoParts.length > 0
      ? `<div class="expo-balance-row"><span class="expo-balance-label">Łup</span> ${cargoParts.join(" · ")}</div>`
      : `<div class="expo-balance-row muted">Łup: brak</div>`;

  return `
    <div class="expo-balance">
      <h3 class="expo-results-title">Bilans ekspo</h3>
      <div class="expo-balance-meta">${esc(meta)}</div>
      ${ships}
      ${cargo}
    </div>`;
}

function renderExpoResults(recent, stats) {
  const box = document.getElementById("expo-results");
  if (!box) return;
  const rows = Array.isArray(recent) ? recent.slice(0, 40) : [];
  const balance = expoBalanceHtml(stats);
  if (!rows.length && !balance) {
    box.innerHTML = '<p class="fleets-empty">Brak zakończonych ekspo.</p>';
    return;
  }
  const list =
    rows.length === 0
      ? ""
      : `<h3 class="expo-results-title">Historia ekspo</h3>` +
        rows
          .map((r) => {
            const lost =
              r.flight_status === "lost" || r.flight_outcome === "total_loss";
            const ships = flightShipsHtml(r);
            const cargo = cargoLine(r.cargo);
            return `
          <article class="expo-result${lost ? " lost" : ""}">
            ${flightMetaHtml(r)}
            <div class="expo-result-dest">[${esc(r.dest_coords || "?")}]</div>
            ${ships}
            ${cargo ? `<div class="fleet-cargo">${esc(cargo)}</div>` : ""}
          </article>`;
          })
          .join("");
  box.innerHTML = balance + list;
}

function openExpoHistory() {
  const overlay = document.getElementById("expo-overlay");
  if (overlay) overlay.hidden = false;
}

function closeExpoHistory() {
  const overlay = document.getElementById("expo-overlay");
  if (overlay) overlay.hidden = true;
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
  const oneWay = t.layout === "one_way" || t.is_own === false;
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

  const outAt = legTs(out, "arrival_time");
  const holdAt = legTs(hold, "arrival_time");
  const retAt = legTs(ret, "arrival_time");

  const stops = [];
  if (start > 0) {
    stops.push({
      at: start,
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
      return `
        <div class="fleet-route-seg${active}${past}" style="left:${left}%;width:${width}%">
          <span class="fleet-route-seg-lab">
            <span class="act">${esc(s.action)}</span>
            <span class="arrow">→</span>
            <span class="dst" title="${esc(s.toward)}">${esc(dst)}</span>
          </span>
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
      const oneWay = t.layout === "one_way" || t.is_own === false;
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
    renderExpoResults(data.recent_flights || [], data.expo_stats || null);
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

document.getElementById("btn-expo").addEventListener("click", () => {
  openExpoHistory();
});

document.getElementById("expo-history-close").addEventListener("click", () => {
  closeExpoHistory();
});

document.getElementById("expo-overlay").addEventListener("click", (ev) => {
  if (ev.target === document.getElementById("expo-overlay")) {
    closeExpoHistory();
  }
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

document.addEventListener("keydown", (ev) => {
  if (ev.key === "Escape") {
    closeLogs();
    closeSettings();
    closeExpoHistory();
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
