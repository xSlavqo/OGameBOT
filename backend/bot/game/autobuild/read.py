"""Odczyt paska surowców i skrzynek budowy na zakładce Surowce. Bez klikania."""

from __future__ import annotations

import re
from typing import Any

_PLUS_RE = re.compile(r"\+\s*([\d.\s\u00a0]+)")
_MINUS_RE = re.compile(r"[-−]\s*([\d.\s\u00a0]+)")

_READ_JS = r"""
() => {
    function braceObject(html, marker) {
        const at = html.indexOf(marker);
        if (at < 0) return null;
        const start = html.indexOf("{", at);
        if (start < 0) return null;
        let depth = 0;
        for (let i = start; i < html.length; i++) {
            const ch = html[i];
            if (ch === "{") depth += 1;
            else if (ch === "}") {
                depth -= 1;
                if (depth === 0) {
                    try { return JSON.parse(html.slice(start, i + 1)); }
                    catch (err) { return null; }
                }
            }
        }
        return null;
    }

    function parseBox(root) {
        if (!root) return { running: null, waiting: [] };
        const time = root.querySelector("table.construction time.countdown");
        const cancel = root.querySelector("table.construction a[onclick*='cancelbuilding']");
        const levelEl = root.querySelector("table.construction span.level");
        let running = null;
        if (time && cancel) {
            const match = String(cancel.getAttribute("onclick") || "").match(/cancelbuilding\((\d+)/);
            const levelText = levelEl ? levelEl.textContent : "";
            const levelMatch = String(levelText || "").match(/(\d+)/);
            running = {
                id: match ? Number(match[1]) : 0,
                to: levelMatch ? Number(levelMatch[1]) : 0,
                start: Number(time.getAttribute("data-start") || 0),
                end: Number(time.getAttribute("data-end") || 0),
            };
        }
        const waiting = Array.from(root.querySelectorAll("table.queue a.queue_link")).map((link) => {
            const match = String(link.getAttribute("onclick") || "").match(/cancelbuilding\((\d+)/);
            const num = String(link.textContent || "").match(/(\d+)/);
            return {
                id: match ? Number(match[1]) : 0,
                to: num ? Number(num[1]) : 0,
            };
        });
        return { running, waiting };
    }

    const barRoot = document.querySelector("#resourcesbarcomponent");
    const barHtml = barRoot ? barRoot.innerHTML : "";
    let bar = braceObject(barHtml, "reloadResources(");
    if (!bar) bar = braceObject(document.documentElement.innerHTML, "reloadResources(");
    function grab(sel) {
        const el = document.querySelector(sel);
        if (!el) return null;
        return {
            raw: el.getAttribute("data-raw"),
            text: (el.textContent || "").replace(/\s+/g, " ").trim().slice(0, 60),
            tip: (el.getAttribute("data-tooltip-title") || el.getAttribute("title") || "").slice(0, 400),
        };
    }
    const energyNode = document.querySelector("#resources_energy, #energy_box");
    const energyTip = energyNode
        ? (energyNode.getAttribute("data-tooltip-title") || energyNode.getAttribute("title") || "")
        : "";

    const levels = {};
    let sats = null;
    document.querySelectorAll("#producers [data-technology]").forEach((el) => {
        const id = el.getAttribute("data-technology");
        if (!id) return;
        const level = el.querySelector("span.level");
        if (level) levels[id] = Number(level.getAttribute("data-value") || 0);
        if (id === "212") {
            const amount = el.querySelector("span.amount");
            if (amount) sats = Number(amount.getAttribute("data-value") || 0);
        }
    });

    const heads = Array.from(document.querySelectorAll("h2")).map((h) => h.textContent || "");
    return {
        headers: heads,
        bar,
        dom: {
            metal: grab("#resources_metal"),
            crystal: grab("#resources_crystal"),
            deuterium: grab("#resources_deuterium"),
            energy: grab("#resources_energy"),
        },
        energy_tip: energyTip,
        levels,
        sats,
        building: parseBox(document.querySelector("#productionboxbuildingcomponent")),
        shipyard: parseBox(document.querySelector("#productionboxshipyardcomponent")),
        shipyard_text: (document.querySelector("#productionboxshipyardcomponent") || {}).innerText || "",
        has_building_box: !!document.querySelector("#productionboxbuildingcomponent"),
        has_shipyard_box: !!document.querySelector("#productionboxshipyardcomponent"),
    };
}
"""


_FACILITIES_JS = r"""
() => {
    const out = {};
    for (const id of ["14", "15", "21"]) {
        const level = document.querySelector(`[data-technology='${id}'] span.level`);
        if (level) out[id] = Number(level.getAttribute("data-value") || 0);
    }
    return out;
}
"""


_TECH_ENERGY_JS = r"""
() => {
    const root = document.querySelector("#technologydetails");
    if (!root) return null;
    const tech = root.getAttribute("data-technology")
        || (root.querySelector("[data-technology]") || {}).getAttribute?.("data-technology")
        || "";
    const id = Number(tech || 0);
    let energyDelta = null;
    const conso = root.querySelector(
        "li.additional_energy_consumption span[data-value], li.additional_energy_consumption .value"
    );
    if (conso) {
        const raw = conso.getAttribute("data-value");
        if (raw != null && raw !== "") energyDelta = Number(raw);
        else {
            const digits = String(conso.textContent || "").replace(/[^\d]/g, "");
            if (digits) energyDelta = Number(digits);
        }
    }
    const prod = root.querySelector(
        "li.energy_production span[data-value], li.energy_production .value"
    );
    if (energyDelta == null && prod) {
        const raw = prod.getAttribute("data-value");
        if (raw != null && raw !== "") energyDelta = Number(raw);
        else {
            const digits = String(prod.textContent || "").replace(/[^\d]/g, "");
            if (digits) energyDelta = Number(digits);
        }
    }
    let satEnergy = null;
    if (id === 212) {
        const bonus = root.querySelector("span.bonus[data-value]");
        if (bonus) {
            const raw = bonus.getAttribute("data-value");
            if (raw != null && raw !== "") satEnergy = Number(raw);
        }
        if (satEnergy == null) {
            const text = String(root.innerText || "");
            const m = text.match(/produkuj[aą]\s+(\d+)\s+energi/i)
                || text.match(/produce[s]?\s+(\d+)\s+energ/i);
            if (m) satEnergy = Number(m[1]);
        }
    }
    function isoSeconds(value) {
        const match = String(value || "").match(/^PT(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?$/);
        if (!match || (!match[1] && !match[2] && !match[3])) return null;
        return (Number(match[1] || 0) * 3600) + (Number(match[2] || 0) * 60) + Number(match[3] || 0);
    }
    let buildSeconds = null;
    const duration = root.querySelector("li.build_duration time[datetime]");
    if (duration) buildSeconds = isoSeconds(duration.getAttribute("datetime"));
    return {
        id,
        energy_delta: Number.isFinite(energyDelta) ? energyDelta : null,
        sat_energy: Number.isFinite(satEnergy) ? satEnergy : null,
        build_seconds: Number.isFinite(buildSeconds) && buildSeconds > 0 ? buildSeconds : null,
    };
}
"""


def read_facilities(page) -> dict[str, int]:
    """Zakładka Budynki: Fabryka robotów (14), nanitów (15), stocznia (21). Brak kafelka → brak klucza."""
    raw = page.evaluate(_FACILITIES_JS)
    if not isinstance(raw, dict):
        return {}
    return {str(key): _int(value) for key, value in raw.items()}


def read_technology_energy(page) -> dict[str, Any]:
    """Panel #technologydetails: delta energii budynku albo stała satelity."""
    raw = page.evaluate(_TECH_ENERGY_JS)
    if not isinstance(raw, dict):
        return {"id": 0, "energy_delta": None, "sat_energy": None, "build_seconds": None}
    delta = raw.get("energy_delta")
    sat = raw.get("sat_energy")
    seconds = raw.get("build_seconds")
    return {
        "id": _int(raw.get("id")),
        "energy_delta": None if delta is None else _int(delta),
        "sat_energy": None if sat is None else _int(sat),
        "build_seconds": None if seconds is None else _int(seconds),
    }

def read_supplies(page) -> dict[str, Any]:
    raw = page.evaluate(_READ_JS)
    if not isinstance(raw, dict):
        return _empty()
    bar = raw.get("bar") if isinstance(raw.get("bar"), dict) else {}
    # Nowe OGame: reloadResources({ resources: { metal, … }, honorScore })
    nested = bar.get("resources")
    if isinstance(nested, dict) and any(k in nested for k in ("metal", "crystal", "deuterium")):
        bar = nested
    resources: dict[str, int] = {}
    storage: dict[str, int] = {}
    hourly: list[int] = []
    for key, name in (("metal", "metal"), ("crystal", "crystal"), ("deuterium", "deuterium")):
        block = bar.get(key) if isinstance(bar.get(key), dict) else {}
        resources[name] = _int(block.get("amount"))
        storage[name] = max(10000, _int(block.get("storage")))
        per_second = float(block.get("production") or 0)
        hourly.append(int(round(per_second * 3600)))
    dom = raw.get("dom") if isinstance(raw.get("dom"), dict) else {}
    if sum(resources.values()) == 0:
        for name in ("metal", "crystal", "deuterium"):
            resources[name] = _dom_amount(dom.get(name))
    energy = bar.get("energy") if isinstance(bar.get("energy"), dict) else {}
    produced, used = _energy_from_tip(str(raw.get("energy_tip") or ""))
    if produced is None:
        produced, used = _energy_from_tip(str((dom.get("energy") or {}).get("tip") or ""))
    balance = _int(energy.get("amount")) if energy else None
    if produced is None and balance is not None:
        produced, used = balance, 0
    elif produced is not None and balance is not None and produced - (used or 0) != balance:
        used = produced - balance
    building = raw.get("building") if isinstance(raw.get("building"), dict) else {}
    shipyard = raw.get("shipyard") if isinstance(raw.get("shipyard"), dict) else {}
    levels = raw.get("levels") if isinstance(raw.get("levels"), dict) else {}
    return {
        "headers": list(raw.get("headers") or []),
        "resources": resources,
        "storage": storage,
        "hourly": hourly,
        "energy_balance": None if produced is None or used is None else int(produced) - int(used),
        "energy_produced": produced,
        "energy_used": used,
        "levels": {str(key): _int(value) for key, value in levels.items()},
        "sats": raw.get("sats"),
        "building_running": building.get("running"),
        "building_waiting": list(building.get("waiting") or []),
        "shipyard_running": shipyard.get("running"),
        "shipyard_waiting": list(shipyard.get("waiting") or []),
        "shipyard_text": str(raw.get("shipyard_text") or ""),
        "has_building_box": bool(raw.get("has_building_box")),
        "has_shipyard_box": bool(raw.get("has_shipyard_box")),
    }


def building_signature(snap: dict[str, Any]) -> list[tuple[int, int]]:
    rows: list[tuple[int, int]] = []
    running = snap.get("building_running")
    if isinstance(running, dict) and int(running.get("id") or 0):
        rows.append((int(running["id"]), int(running.get("to") or 0)))
    for item in snap.get("building_waiting") or []:
        if not isinstance(item, dict):
            continue
        rows.append((int(item.get("id") or 0), int(item.get("to") or 0)))
    return rows


def _energy_from_tip(text: str) -> tuple[int | None, int | None]:
    """Dymek: Dostępne, Produkcja (+), Zużycie (−). Przy minusie „Dostępne” też ma −, więc zużycie = ostatni minus."""
    plus = _PLUS_RE.findall(text or "")
    minus = _MINUS_RE.findall(text or "")
    if not plus or not minus:
        return None, None
    return _pl_int(plus[0]), _pl_int(minus[-1])


def _dom_amount(node) -> int:
    if not isinstance(node, dict):
        return 0
    raw = node.get("raw")
    if raw not in (None, ""):
        return _signed_int(raw)
    text = str(node.get("text") or "").strip()
    if re.fullmatch(r"[-−]?[\d.\s\u00a0]+", text):
        return _signed_int(text)
    return 0


def _signed_int(value) -> int:
    text = str(value or "").strip().replace("\xa0", "").replace(" ", "")
    negative = text.startswith("-") or text.startswith("−")
    digits = re.sub(r"[^\d]", "", text)
    if not digits:
        return 0
    number = int(digits)
    return -number if negative else number


def _pl_int(text: str) -> int:
    digits = re.sub(r"[^\d]", "", text or "")
    return int(digits or 0)


def _int(value: Any) -> int:
    try:
        return int(float(value or 0))
    except (TypeError, ValueError):
        return 0


def _empty() -> dict[str, Any]:
    return {
        "headers": [],
        "resources": {"metal": 0, "crystal": 0, "deuterium": 0},
        "storage": {"metal": 10000, "crystal": 10000, "deuterium": 10000},
        "hourly": [0, 0, 0],
        "energy_balance": None,
        "energy_produced": None,
        "energy_used": None,
        "levels": {},
        "sats": None,
        "building_running": None,
        "building_waiting": [],
        "shipyard_running": None,
        "shipyard_waiting": [],
        "shipyard_text": "",
        "has_building_box": False,
        "has_shipyard_box": False,
    }
