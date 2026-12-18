"""Meta uniwersum + produkcja z paska (resourcesBar) — wspólne dla skanu / paska."""

from __future__ import annotations

from typing import Any


def read_universe_and_production(page) -> dict[str, Any]:
    """
    eco_speed z <meta name="ogame-universe-speed">.
    Produkcja/h z resourcesBar / initAjaxResourcebox (production = na sekundę → ×3600).
    """
    try:
        data = page.evaluate(
            """() => {
                const meta = (name) => {
                    const el = document.querySelector('head meta[name=\"' + name + '\"]');
                    if (!el) return null;
                    const v = Number(el.getAttribute('content'));
                    return Number.isFinite(v) && v > 0 ? v : null;
                };
                const eco = meta('ogame-universe-speed');
                const hourly = { metal: null, crystal: null, deuterium: null };
                const takeProd = (row) => {
                    if (!row) return null;
                    let perSec = row.production;
                    if (perSec == null && row.resources) perSec = row.resources.production;
                    const n = Number(perSec);
                    return Number.isFinite(n) ? Math.round(n * 3600) : null;
                };
                try {
                    const bar = (typeof resourcesBar !== 'undefined' && resourcesBar)
                        ? resourcesBar
                        : (window.resourcesBar || null);
                    const res = bar && bar.resources ? bar.resources : null;
                    if (res) {
                        for (const key of ['metal', 'crystal', 'deuterium']) {
                            const v = takeProd(res[key]);
                            if (v != null) hourly[key] = v;
                        }
                    }
                } catch (e) {}
                // Fallback: JSON wewnątrz initAjaxResourcebox / reloadResources
                if (hourly.metal == null || hourly.crystal == null || hourly.deuterium == null) {
                    try {
                        const fn = (typeof initAjaxResourcebox === 'function')
                            ? initAjaxResourcebox
                            : (window.initAjaxResourcebox || null);
                        if (fn) {
                            let src = Function.prototype.toString.call(fn);
                            const start = src.indexOf('{');
                            const end = src.lastIndexOf('}');
                            if (start >= 0 && end > start) {
                                let body = src.slice(start, end + 1);
                                // często: reloadResources({...});
                                const m = body.match(/reloadResources\\s*\\(\\s*(\\{[\\s\\S]*\\})\\s*\\)/);
                                if (m) body = m[1];
                                const data = JSON.parse(body);
                                for (const key of ['metal', 'crystal', 'deuterium']) {
                                    if (hourly[key] != null) continue;
                                    const row = data[key];
                                    const perSec = row && row.resources ? row.resources.production : null;
                                    const n = Number(perSec);
                                    if (Number.isFinite(n)) hourly[key] = Math.round(n * 3600);
                                }
                            }
                        }
                    } catch (e2) {}
                }
                let energy = null;
                try {
                    const bar = (typeof resourcesBar !== 'undefined' && resourcesBar)
                        ? resourcesBar
                        : (window.resourcesBar || null);
                    const er = bar && bar.resources && bar.resources.energy;
                    if (er && er.amount != null && Number.isFinite(Number(er.amount))) {
                        energy = Math.round(Number(er.amount));
                    }
                } catch (e3) {}
                if (energy == null) {
                    const en = document.querySelector('#resources_energy');
                    if (en) {
                        const raw = en.getAttribute('data-raw');
                        const n = Number(String(raw != null ? raw : (en.textContent || ''))
                            .replace(/\\s/g, '').replace(/\\./g, '').replace(',', '.'));
                        if (Number.isFinite(n)) energy = n;
                    }
                }
                return { eco_speed: eco, hourly, energy };
            }"""
        )
    except Exception:
        return {}
    return data if isinstance(data, dict) else {}


def apply_eco_and_hourly(account, planet, meta: dict[str, Any] | None) -> None:
    """Ustaw economy_speed z meta; godzinówki z resourcesBar gdy są."""
    if not meta or planet is None:
        return
    eco = meta.get("eco_speed")
    try:
        eco_f = float(eco) if eco is not None else 0.0
    except (TypeError, ValueError):
        eco_f = 0.0
    energy = meta.get("energy")
    if energy is not None:
        try:
            planet.energy_left = int(energy)
        except (TypeError, ValueError):
            pass
    if eco_f > 0 and abs(float(account.economy_speed) - eco_f) > 0.01:
        account.economy_speed = eco_f
        planet.recalc()
    elif energy is not None:
        # Nowa energia z paska → przelicz wzór (production_seen zostaje).
        planet.recalc()

    hourly = meta.get("hourly") or {}
    metal = hourly.get("metal")
    crystal = hourly.get("crystal")
    deuterium = hourly.get("deuterium")
    if metal is None and crystal is None and deuterium is None:
        return
    m = int(metal if metal is not None else (planet.hourly or {}).get("metal") or 0)
    c = int(crystal if crystal is not None else (planet.hourly or {}).get("crystal") or 0)
    d = int(deuterium if deuterium is not None else (planet.hourly or {}).get("deuterium") or 0)
    planet.set_production_seen(m, c, d)
