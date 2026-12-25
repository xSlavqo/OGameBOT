"""Podział składu ekspo + wybór układu :16 (do 2 flot na układ)."""

from __future__ import annotations

import math
from typing import Any

# tryby składu: off | one (×1 na flotę) | split (stock ÷ sloty)
MODE_OFF = "off"
MODE_ONE = "one"
MODE_SPLIT = "split"
VALID_MODES = (MODE_OFF, MODE_ONE, MODE_SPLIT)

# id gry → meta (input na fleet1 + etykieta PL)
SHIP_META: dict[int, dict[str, str]] = {
    202: {"input": "transporterSmall", "label": "Mały transporter", "group": "civil", "short": "MT"},
    203: {"input": "transporterLarge", "label": "Duży transporter", "group": "civil", "short": "DT"},
    208: {"input": "colonyShip", "label": "Statek kolonizacyjny", "group": "civil", "short": "Kolonizator"},
    209: {"input": "recycler", "label": "Recykler", "group": "civil", "short": "Recykler"},
    210: {"input": "espionageProbe", "label": "Sonda szpiegowska", "group": "civil", "short": "Sonda"},
    204: {"input": "fighterLight", "label": "Lekki myśliwiec", "group": "military", "short": "LM"},
    205: {"input": "fighterHeavy", "label": "Ciężki myśliwiec", "group": "military", "short": "CM"},
    206: {"input": "cruiser", "label": "Krążownik", "group": "military", "short": "Krążownik"},
    207: {"input": "battleship", "label": "Okręt wojenny", "group": "military", "short": "OW"},
    215: {"input": "interceptor", "label": "Pancernik", "group": "military", "short": "Pancernik"},
    211: {"input": "bomber", "label": "Bombowiec", "group": "military", "short": "Bombowiec"},
    213: {"input": "destroyer", "label": "Niszczyciel", "group": "military", "short": "Niszczyciel"},
    214: {"input": "deathstar", "label": "Gwiazda Śmierci", "group": "military", "short": "GS"},
    218: {"input": "reaper", "label": "Rozpruwacz", "group": "military", "short": "Rozpruwacz"},
    219: {"input": "explorer", "label": "Pionier", "group": "military", "short": "Pionier"},
}

_INPUT_TO_ID = {meta["input"]: sid for sid, meta in SHIP_META.items()}

_DEFAULT_SHIP_MODES: dict[str, str] = {
    "transporterSmall": MODE_SPLIT,
    "transporterLarge": MODE_SPLIT,
    "fighterLight": MODE_SPLIT,
    "espionageProbe": MODE_ONE,
}


def ship_catalog() -> list[dict[str, Any]]:
    """Lista typów do panelu WWW (kolejność: cywilne, potem bojowe)."""
    civil = [m for m in SHIP_META.values() if m["group"] == "civil"]
    mili = [m for m in SHIP_META.values() if m["group"] == "military"]
    rows: list[dict[str, Any]] = []
    for meta in civil + mili:
        sid = _INPUT_TO_ID[meta["input"]]
        rows.append(
            {
                "id": sid,
                "input": meta["input"],
                "label": meta["label"],
                "group": meta["group"],
                "short": meta["short"],
            }
        )
    return rows


def default_ship_modes() -> dict[str, str]:
    out = {meta["input"]: MODE_OFF for meta in SHIP_META.values()}
    out.update(_DEFAULT_SHIP_MODES)
    return out


def normalize_ship_modes(raw: Any) -> dict[str, str]:
    """Ujednolić dict input→mode; nieznane klucze ignoruj."""
    out = default_ship_modes()
    if not isinstance(raw, dict):
        return out
    for key, val in raw.items():
        inp = str(key or "").strip()
        if inp not in _INPUT_TO_ID:
            # stare klucze allow_ships
            legacy = {
                "small_cargo": "transporterSmall",
                "large_cargo": "transporterLarge",
                "light_fighter": "fighterLight",
                "probe": "espionageProbe",
                "explorer": "explorer",
            }.get(inp)
            if not legacy:
                continue
            inp = legacy
        mode = str(val or MODE_OFF).strip().lower()
        if mode in ("1", "true", "yes", "on"):
            # bool True ze starego allow → split (transportery/LM)
            mode = MODE_SPLIT if inp in ("transporterSmall", "transporterLarge", "fighterLight") else MODE_ONE
        if mode in ("0", "false", "no", "off", ""):
            mode = MODE_OFF
        if mode not in VALID_MODES:
            mode = MODE_OFF
        out[inp] = mode
    return out


def resolve_ship_modes(
    *,
    expedition_ships: Any = None,
    allow_ships: Any = None,
    send_probe: bool = False,
    send_explorer: bool = False,
) -> dict[str, str]:
    """Nowe expedition_ships albo migracja ze starych allow/probe/explorer."""
    if isinstance(expedition_ships, dict) and expedition_ships:
        return normalize_ship_modes(expedition_ships)

    out = default_ship_modes()
    # wyzeruj defaulty — zbuduj z legacy
    for k in list(out):
        out[k] = MODE_OFF
    allow = allow_ships if isinstance(allow_ships, dict) else {}
    if allow.get("small_cargo"):
        out["transporterSmall"] = MODE_SPLIT
    if allow.get("large_cargo"):
        out["transporterLarge"] = MODE_SPLIT
    if allow.get("light_fighter"):
        out["fighterLight"] = MODE_SPLIT
    if send_probe:
        out["espionageProbe"] = MODE_ONE
    if send_explorer:
        out["explorer"] = MODE_ONE
    # gdy legacy puste — sensowny default
    if all(v == MODE_OFF for v in out.values()):
        return default_ship_modes()
    return out


def stock_by_id(ships_on_planet: list[dict[str, Any]] | None) -> dict[int, int]:
    """shipsOnPlanet → {202: 34, …}."""
    out: dict[int, int] = {}
    for row in ships_on_planet or []:
        if not isinstance(row, dict):
            continue
        sid = int(row.get("id") or 0)
        n = int(row.get("number") or 0)
        if sid > 0 and n > 0:
            out[sid] = n
    return out


def occupied_expo_systems(fleets: list[dict[str, Any]] | None) -> dict[int, int]:
    """
    Układ → liczba własnych ekspo w locie (cel …:16).

    Liczy surowe wiersze eventlisty, nie trasy: trasy z tym samym start/cel
    są sklejane w jedną. Każda ekspo ma dokładnie jeden wiersz (R).
    """
    used: dict[int, int] = {}
    for f in fleets or []:
        if not f.get("is_own", True):
            continue
        if int(f.get("mission_type") or 0) != 15 or not f.get("return_flight"):
            continue
        coords = str(f.get("dest_coords") or "")
        parts = coords.split(":")
        if len(parts) == 3 and parts[2] == "16":
            try:
                sys = int(parts[1])
            except ValueError:
                continue
            used[sys] = int(used.get(sys) or 0) + 1
    return used


def nearest_free_system(
    home_system: int,
    occupied: dict[int, int],
    *,
    max_system: int = 499,
    max_per_system: int = 2,
) -> int:
    """Ten sam układ jeśli < max_per_system flot, potem ±1, ±2…"""
    home = max(1, min(int(home_system), max_system))
    limit = max(1, int(max_per_system))

    def _count(sys: int) -> int:
        return int(occupied.get(sys) or 0)

    if _count(home) < limit:
        return home
    for dist in range(1, max_system + 1):
        for candidate in (home - dist, home + dist):
            if 1 <= candidate <= max_system and _count(candidate) < limit:
                return candidate
    return home


def plan_wave_systems(
    home_system: int,
    occupied: dict[int, int],
    count: int,
    *,
    max_system: int = 499,
    max_per_system: int = 2,
) -> list[int]:
    """
    Cele całej fali, posortowane od najdalszego.

    Dalekie lecą pierwsze, bliskie ostatnie → powroty fali bardziej się zbiegają.
    """
    taken = dict(occupied)
    systems: list[int] = []
    for _ in range(max(0, int(count))):
        sys = nearest_free_system(
            home_system, taken, max_system=max_system, max_per_system=max_per_system
        )
        taken[sys] = int(taken.get(sys) or 0) + 1
        systems.append(sys)
    systems.sort(key=lambda s: abs(s - int(home_system)), reverse=True)
    return systems


def divide_fleets(
    *,
    free_slots: int,
    stock: dict[int, int],
    ship_modes: dict[str, str] | None,
) -> list[dict[int, int]]:
    """
    Skład wg trybów: split = rozdziel stock na floty, one = ×1 na flotę (z puli).

    Split: floor(stock/N) + reszta po +1 na końcowe floty
    (100/3 → 33,33,34; 4 krążowniki / 5 → cztery floty po 1, jedna bez).
    N = min(wolne sloty, ile flot da się wyposażyć w ≥1 MT/DT).
    """
    slots = max(0, int(free_slots))
    if slots <= 0:
        return []

    modes = normalize_ship_modes(ship_modes)
    split_have: dict[int, int] = {}
    one_left: dict[int, int] = {}

    for inp, mode in modes.items():
        if mode == MODE_OFF:
            continue
        sid = _INPUT_TO_ID.get(inp)
        if sid is None:
            continue
        have = int(stock.get(sid) or 0)
        if have <= 0:
            continue
        if mode == MODE_SPLIT:
            split_have[sid] = have
        elif mode == MODE_ONE:
            one_left[sid] = have

    cargo_total = (
        int(split_have.get(202) or 0)
        + int(split_have.get(203) or 0)
        + int(one_left.get(202) or 0)
        + int(one_left.get(203) or 0)
    )
    # co najmniej 1 transporter na flotę — mniej slotów niż transporterów → mniej flot
    n = min(slots, cargo_total)
    if n <= 0:
        return []

    fleets: list[dict[int, int]] = []
    for i in range(n):
        composition: dict[int, int] = {}
        for sid, have in split_have.items():
            per = have // n
            rem = have % n
            amount = per + (1 if rem and i >= n - rem else 0)
            if amount > 0:
                composition[sid] = amount
        for sid, left in list(one_left.items()):
            if left <= 0:
                continue
            composition[sid] = int(composition.get(sid) or 0) + 1
            one_left[sid] = left - 1
        cargo = int(composition.get(202) or 0) + int(composition.get(203) or 0)
        if cargo <= 0:
            continue
        if any(v > 0 for v in composition.values()):
            fleets.append(composition)
    return fleets


def cargo_base_from_top1(points: int) -> int:
    """Baza ładowni ekspo wg punktów Top 1 (progi OGame)."""
    p = max(0, int(points or 0))
    if p < 10_000:
        return 40_000
    if p < 100_000:
        return 500_000
    if p < 1_000_000:
        return 1_200_000
    if p < 5_000_000:
        return 1_800_000
    if p < 25_000_000:
        return 2_400_000
    if p < 50_000_000:
        return 3_000_000
    if p < 75_000_000:
        return 3_600_000
    if p < 100_000_000:
        return 4_200_000
    return 5_000_000


def class_expo_mult(player_class: str, economy_speed: float) -> float:
    """Odkrywca: 1.5 × eco; inne klasy: 1.0."""
    from backend.bot.game.account.model import normalize_player_class

    if normalize_player_class(player_class) == "discoverer":
        eco = float(economy_speed or 0) or 1.0
        return 1.5 * eco
    return 1.0


def pioneer_mult(*, ship_modes: dict[str, str] | None, stock: dict[int, int]) -> int:
    """×2 gdy pionier jest tryb one i jest na stanie."""
    modes = normalize_ship_modes(ship_modes)
    if modes.get("explorer") != MODE_ONE:
        return 1
    if int(stock.get(219) or 0) > 0:
        return 2
    return 1


def unit_transporter_cargo(
    ships_data: Any,
    ship_id: int,
    *,
    hyperspace_tech: int,
    player_class: str,
) -> int:
    """Ładownia 1 statku ze skanu Floty; brak → kalkulator (tech 114 + klasa)."""
    data = ships_data if isinstance(ships_data, dict) else {}
    row = data.get(str(ship_id)) or data.get(ship_id) or {}
    if isinstance(row, dict):
        for key in ("cargoCapacity", "baseCargoCapacity"):
            try:
                n = int(row.get(key) or 0)
            except (TypeError, ValueError):
                n = 0
            if n > 0:
                return n
    from backend.bot.game.calc.flight import flight

    out = flight(
        (1, 1, 1),
        (1, 1, 2),
        {int(ship_id): 1},
        hyperspace_tech=max(0, int(hyperspace_tech or 0)),
        player_class=str(player_class or "none"),
    )
    return max(0, int(out.get("cargo") or 0))


def split_mt_dt_counts(
    *,
    expo_slots: int,
    stock: dict[int, int],
    ship_modes: dict[str, str] | None,
    target_cargo: int,
    lad_dt: int,
    lad_mt: int,
) -> tuple[int, int]:
    """DT potem MT, cap ładowni, max = stock // (N+1). Zwraca (dt, mt) na flotę."""
    n = max(0, int(expo_slots))
    modes = normalize_ship_modes(ship_modes)
    dt_on = modes.get("transporterLarge") == MODE_SPLIT
    mt_on = modes.get("transporterSmall") == MODE_SPLIT
    max_dt = int(stock.get(203) or 0) // (n + 1) if dt_on else 0
    max_mt = int(stock.get(202) or 0) // (n + 1) if mt_on else 0
    target = max(0, int(target_cargo))
    dt = 0
    cap_dt = max(0, int(lad_dt))
    cap_mt = max(0, int(lad_mt))
    if dt_on and cap_dt > 0:
        dt = min(max_dt, math.ceil(target / cap_dt))
    brak = max(0, target - dt * cap_dt)
    mt = 0
    if mt_on and brak > 0 and cap_mt > 0:
        mt = min(max_mt, math.ceil(brak / cap_mt))
    return dt, mt


def expo_split_keep_dispatch(
    *,
    expo_slots: int,
    stock: dict[int, int],
    ship_modes: dict[str, str] | None,
    use_cargo_cap: bool,
    hyperspace_tech: int,
    player_class: str,
    economy_speed: float,
    top1_points: int,
    lf_bonus_pct: float,
    ships_data: Any = None,
) -> tuple[list[dict[int, int]], dict[int, int]]:
    """
    Floty ekspo + zapas MT/DT: N+1 części i sufit ładowni na slot.
    Ta sama funkcja dla wysyłki ekspo i planera dosyłu.
    """
    cap_mt_dt = None
    if use_cargo_cap:
        lad_dt = unit_transporter_cargo(
            ships_data, 203, hyperspace_tech=hyperspace_tech, player_class=player_class
        )
        lad_mt = unit_transporter_cargo(
            ships_data, 202, hyperspace_tech=hyperspace_tech, player_class=player_class
        )
        p_mult = pioneer_mult(ship_modes=ship_modes, stock=stock)
        c_mult = class_expo_mult(player_class, economy_speed)
        base = cargo_base_from_top1(int(top1_points or 0))
        target = int(base * c_mult * p_mult * (1.0 + float(lf_bonus_pct or 0.0) / 100.0))
        dt, mt = split_mt_dt_counts(
            expo_slots=expo_slots,
            stock=stock,
            ship_modes=ship_modes,
            target_cargo=target,
            lad_dt=lad_dt,
            lad_mt=lad_mt,
        )
        cap_mt_dt = (mt, dt)
    return split_expo_keep_dispatch(
        expo_slots=expo_slots,
        stock=stock,
        ship_modes=ship_modes,
        cap_mt_dt=cap_mt_dt,
    )


def expo_dispatch_leftover(**kwargs: Any) -> dict[int, int]:
    """Zapas MT/DT po fali ekspo — leftover z expo_split_keep_dispatch."""
    _fleets, leftover = expo_split_keep_dispatch(**kwargs)
    return leftover


def split_expo_keep_dispatch(
    *,
    expo_slots: int,
    stock: dict[int, int],
    ship_modes: dict[str, str] | None,
    cap_mt_dt: tuple[int, int] | None = None,
) -> tuple[list[dict[int, int]], dict[int, int]]:
    """
    Transportery na N+1 części (N = sloty ekspo) — zawsze, także gdy dosył wyłączony.
    9 ekspo → 10 części; 9 lecą, 1 zostaje na planecie.
    cap_mt_dt: (mt, dt) nadpisuje split MT/DT na każdej flocie ekspo.
    """
    slots = max(0, int(expo_slots))
    if slots <= 0:
        return [], dict(stock)
    parts = divide_fleets(
        free_slots=slots + 1,
        stock=stock,
        ship_modes=ship_modes,
    )
    expo = parts[:slots]
    if cap_mt_dt is not None:
        mt, dt = int(cap_mt_dt[0] or 0), int(cap_mt_dt[1] or 0)
        modes = normalize_ship_modes(ship_modes)
        capped: list[dict[int, int]] = []
        for fleet in expo:
            row = dict(fleet)
            if modes.get("transporterLarge") == MODE_SPLIT:
                if dt > 0:
                    row[203] = dt
                else:
                    row.pop(203, None)
            if modes.get("transporterSmall") == MODE_SPLIT:
                if mt > 0:
                    row[202] = mt
                else:
                    row.pop(202, None)
            cargo = int(row.get(202) or 0) + int(row.get(203) or 0)
            if cargo <= 0:
                continue
            capped.append(row)
        expo = capped
    used: dict[int, int] = {}
    for fleet in expo:
        for sid, n in fleet.items():
            used[int(sid)] = int(used.get(int(sid)) or 0) + int(n or 0)
    leftover = {
        int(sid): max(0, int(have or 0) - int(used.get(int(sid)) or 0))
        for sid, have in stock.items()
    }
    return expo, leftover


def own_expedition_trips(trips: list[dict[str, Any]] | None) -> list[dict[str, Any]]:
    """Własne trasy ekspo jeszcze w locie (bez phase=done / 0sek.)."""
    out: list[dict[str, Any]] = []
    for t in trips or []:
        if not t.get("is_own", True):
            continue
        if int(t.get("mission_type") or 0) != 15:
            continue
        if str(t.get("phase") or "") == "done":
            continue
        if int(t.get("active_eta_s") or 0) <= 0:
            continue
        out.append(t)
    return out


def own_expedition_count(trips: list[dict[str, Any]] | None) -> int:
    """Ile własnych ekspo jeszcze leci (sloty zajęte w snapshocie)."""
    return len(own_expedition_trips(trips))


def own_expedition_trips_any(trips: list[dict[str, Any]] | None) -> list[dict[str, Any]]:
    """Własne ekspo w snapshocie — także te na 0sek. / phase=done (wiszące)."""
    out: list[dict[str, Any]] = []
    for t in trips or []:
        if not t.get("is_own", True):
            continue
        if int(t.get("mission_type") or 0) != 15:
            continue
        out.append(t)
    return out


def all_own_expos_at_zero(trips: list[dict[str, Any]] | None) -> bool:
    """True gdy w snapshocie widać własne ekspo i żadna już nie leci (0sek.)."""
    expos = own_expedition_trips_any(trips)
    if not expos:
        return False
    for t in expos:
        if int(t.get("active_eta_s") or 0) > 0:
            return False
        if str(t.get("phase") or "") not in ("done", "return", "hold", "outbound"):
            continue
        for key in ("return", "hold", "outbound"):
            leg = t.get(key) or {}
            if leg.get("done") or leg.get("waiting"):
                continue
            if int(leg.get("eta_s") or 0) > 0:
                return False
    return True
