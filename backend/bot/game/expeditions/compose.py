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


def pioneer_mult(*, has_pathfinder: bool) -> int:
    """×2 tylko gdy w TEJ flocie jest Pionier."""
    return 2 if has_pathfinder else 1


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


def fleet_cargo_target(
    *,
    top1_points: int,
    player_class: str,
    economy_speed: float,
    has_pathfinder: bool,
    lf_bonus_pct: float,
) -> int:
    """Cel ładowni jednej floty: baza × klasa × Pionier tej floty × bonus FŻ."""
    base = cargo_base_from_top1(int(top1_points or 0))
    c_mult = class_expo_mult(player_class, economy_speed)
    p_mult = pioneer_mult(has_pathfinder=has_pathfinder)
    bonus = 1.0 + float(lf_bonus_pct or 0.0) / 100.0
    return int(base * c_mult * p_mult * bonus)


def composition_cargo(
    composition: dict[int, int] | None,
    *,
    ships_data: Any = None,
    hyperspace_tech: int = 0,
    player_class: str = "none",
) -> int:
    """Ładowność wszystkich statków we flocie (DT, MT, Pionier, OW, …)."""
    total = 0
    for sid, n in (composition or {}).items():
        count = int(n or 0)
        if count <= 0:
            continue
        unit = unit_transporter_cargo(
            ships_data,
            int(sid),
            hyperspace_tech=hyperspace_tech,
            player_class=player_class,
        )
        total += unit * count
    return total


def ships_for_cargo_gap(
    gap: int,
    *,
    lad_dt: int,
    lad_mt: int,
    have_dt: int,
    have_mt: int,
    dt_on: bool = True,
    mt_on: bool = True,
) -> tuple[int, int]:
    """Brak ładowni: najpierw DT, potem MT. Nigdy mniej niż 0."""
    left = max(0, int(gap or 0))
    dt = 0
    mt = 0
    cap_dt = max(0, int(lad_dt or 0))
    cap_mt = max(0, int(lad_mt or 0))
    if dt_on and cap_dt > 0 and left > 0:
        dt = min(max(0, int(have_dt or 0)), math.ceil(left / cap_dt))
        left = max(0, left - dt * cap_dt)
    if mt_on and cap_mt > 0 and left > 0:
        mt = min(max(0, int(have_mt or 0)), math.ceil(left / cap_mt))
    return dt, mt


def split_mt_dt_counts(
    *,
    expo_slots: int,
    stock: dict[int, int],
    ship_modes: dict[str, str] | None,
    target_cargo: int,
    lad_dt: int,
    lad_mt: int,
) -> tuple[int, int]:
    """DT potem MT do celu ładowni. Max = stock // N (podział na N slotów)."""
    n = max(1, int(expo_slots) or 1)
    modes = normalize_ship_modes(ship_modes)
    dt_on = modes.get("transporterLarge") in (MODE_SPLIT, MODE_ONE)
    mt_on = modes.get("transporterSmall") in (MODE_SPLIT, MODE_ONE)
    max_dt = int(stock.get(203) or 0) // n if dt_on else 0
    max_mt = int(stock.get(202) or 0) // n if mt_on else 0
    return ships_for_cargo_gap(
        int(target_cargo or 0),
        lad_dt=lad_dt,
        lad_mt=lad_mt,
        have_dt=max_dt,
        have_mt=max_mt,
        dt_on=dt_on,
        mt_on=mt_on,
    )


def _one_ship_ids(ship_modes: dict[str, str] | None) -> list[int]:
    """Pionier pierwszy, potem pozostałe typy ×1 (bez MT/DT)."""
    modes = normalize_ship_modes(ship_modes)
    ids: list[int] = []
    explorer = _INPUT_TO_ID.get("explorer")
    if explorer and modes.get("explorer") in (MODE_ONE, MODE_SPLIT):
        ids.append(int(explorer))
    for inp, mode in modes.items():
        if mode != MODE_ONE:
            continue
        if inp in ("explorer", "transporterSmall", "transporterLarge"):
            continue
        sid = _INPUT_TO_ID.get(inp)
        if sid is not None:
            ids.append(int(sid))
    return ids


def plan_expo_wave(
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
    Skład fali na N slotów.
    Najpierw 1 Pionier na flotę, potem statki ×1, potem DT i MT do celu tej floty.
    """
    slots = max(0, int(expo_slots))
    left = {int(sid): int(n or 0) for sid, n in (stock or {}).items() if int(n or 0) > 0}
    if slots <= 0:
        return [], dict(left)

    modes = normalize_ship_modes(ship_modes)
    fleets: list[dict[int, int]] = [{} for _ in range(slots)]

    for sid in _one_ship_ids(modes):
        have = int(left.get(sid) or 0)
        for i in range(slots):
            if have <= 0:
                break
            fleets[i][sid] = int(fleets[i].get(sid) or 0) + 1
            have -= 1
        left[sid] = have

    split_other: dict[int, int] = {}
    for inp, mode in modes.items():
        if mode != MODE_SPLIT:
            continue
        if inp in ("transporterSmall", "transporterLarge", "explorer"):
            continue
        sid = _INPUT_TO_ID.get(inp)
        if sid is None:
            continue
        have = int(left.get(sid) or 0)
        if have > 0:
            split_other[sid] = have
    if split_other:
        parts = divide_fleets(
            free_slots=slots,
            stock={**left, 202: max(1, int(left.get(202) or 0)), 203: max(1, int(left.get(203) or 0))},
            ship_modes={inp: (MODE_SPLIT if sid in split_other else MODE_OFF) for inp, sid in _INPUT_TO_ID.items()},
        )
        for i, part in enumerate(parts[:slots]):
            for sid, n in part.items():
                if int(sid) in (202, 203):
                    continue
                if int(n or 0) > 0:
                    fleets[i][int(sid)] = int(fleets[i].get(int(sid)) or 0) + int(n)
                    left[int(sid)] = max(0, int(left.get(int(sid)) or 0) - int(n))

    lad_dt = unit_transporter_cargo(
        ships_data, 203, hyperspace_tech=hyperspace_tech, player_class=player_class
    )
    lad_mt = unit_transporter_cargo(
        ships_data, 202, hyperspace_tech=hyperspace_tech, player_class=player_class
    )
    dt_on = modes.get("transporterLarge") in (MODE_SPLIT, MODE_ONE)
    mt_on = modes.get("transporterSmall") in (MODE_SPLIT, MODE_ONE)

    needs: list[tuple[int, int, int]] = []
    for fleet in fleets:
        has_pf = int(fleet.get(219) or 0) > 0
        if use_cargo_cap:
            target = fleet_cargo_target(
                top1_points=top1_points,
                player_class=player_class,
                economy_speed=economy_speed,
                has_pathfinder=has_pf,
                lf_bonus_pct=lf_bonus_pct,
            )
        else:
            target = 0
        have_cargo = composition_cargo(
            fleet,
            ships_data=ships_data,
            hyperspace_tech=hyperspace_tech,
            player_class=player_class,
        )
        gap = max(0, target - have_cargo) if use_cargo_cap else 0
        needs.append((gap, target, have_cargo))

    dt_left = int(left.get(203) or 0) if dt_on else 0
    mt_left = int(left.get(202) or 0) if mt_on else 0
    want_dt = 0
    want_mt = 0
    per_need: list[tuple[int, int]] = []
    for gap, _target, _have in needs:
        dt, mt = ships_for_cargo_gap(
            gap,
            lad_dt=lad_dt,
            lad_mt=lad_mt,
            have_dt=dt_left,
            have_mt=mt_left,
            dt_on=dt_on,
            mt_on=mt_on,
        )
        per_need.append((dt, mt))
        want_dt += dt
        want_mt += mt

    even_dt = dt_on and want_dt > dt_left
    even_mt = mt_on and want_mt > mt_left
    if (not use_cargo_cap) or even_dt or even_mt:
        per_need = []
        dt_share = (dt_left // slots) if slots else 0
        dt_rem = (dt_left % slots) if slots else 0
        mt_share = (mt_left // slots) if slots else 0
        mt_rem = (mt_left % slots) if slots else 0
        for i in range(slots):
            dt = (dt_share + (1 if dt_rem and i >= slots - dt_rem else 0)) if dt_on else 0
            mt = (mt_share + (1 if mt_rem and i >= slots - mt_rem else 0)) if mt_on else 0
            per_need.append((dt, mt))

    out: list[dict[int, int]] = []
    for i, fleet in enumerate(fleets):
        row = dict(fleet)
        dt, mt = per_need[i]
        if dt_on and dt > 0:
            row[203] = dt
            dt_left -= dt
        if mt_on and mt > 0:
            row[202] = mt
            mt_left -= mt
        cargo_ships = int(row.get(202) or 0) + int(row.get(203) or 0)
        if cargo_ships <= 0 and dt_on and dt_left > 0:
            row[203] = 1
            dt_left -= 1
            cargo_ships = 1
        elif cargo_ships <= 0 and mt_on and mt_left > 0:
            row[202] = 1
            mt_left -= 1
            cargo_ships = 1
        if cargo_ships <= 0:
            continue
        out.append(row)

    left[203] = max(0, dt_left)
    left[202] = max(0, mt_left)
    leftover = {int(sid): max(0, int(n or 0)) for sid, n in left.items() if int(n or 0) > 0}
    for sid, have in (stock or {}).items():
        leftover.setdefault(int(sid), 0)
        used = sum(int(f.get(int(sid)) or 0) for f in out)
        leftover[int(sid)] = max(0, int(have or 0) - used)
    leftover = {sid: n for sid, n in leftover.items() if n > 0}
    return out, leftover


def wave_target_plan(
    *,
    expo_slots: int,
    stock: dict[int, int],
    ship_modes: dict[str, str] | None,
    hyperspace_tech: int,
    player_class: str,
    economy_speed: float,
    top1_points: int,
    lf_bonus_pct: float,
    ships_data: Any = None,
) -> dict[str, Any]:
    """Cel fali: suma celów ładowni + Pionierzy i statki ×1 do liczby slotów."""
    slots = max(0, int(expo_slots))
    modes = normalize_ship_modes(ship_modes)
    pf_on = modes.get("explorer") in (MODE_ONE, MODE_SPLIT)
    pf_have = int((stock or {}).get(219) or 0) if pf_on else 0
    fleets_pf = min(slots, pf_have) if pf_on else 0
    target_pf = fleet_cargo_target(
        top1_points=top1_points,
        player_class=player_class,
        economy_speed=economy_speed,
        has_pathfinder=True,
        lf_bonus_pct=lf_bonus_pct,
    )
    target_no = fleet_cargo_target(
        top1_points=top1_points,
        player_class=player_class,
        economy_speed=economy_speed,
        has_pathfinder=False,
        lf_bonus_pct=lf_bonus_pct,
    )
    cargo_wave = fleets_pf * target_pf + max(0, slots - fleets_pf) * target_no

    ideal_stock = dict(stock or {})
    for sid in _one_ship_ids(modes):
        have = int(ideal_stock.get(sid) or 0)
        # Pionier: tylko tyle flot, ile Pionierów naprawdę będzie po lądowaniu FS.
        if sid == 219:
            ideal_stock[sid] = min(slots, have) if pf_on else 0
        else:
            ideal_stock[sid] = max(have, slots)
    ideal_stock[203] = max(int(ideal_stock.get(203) or 0), slots * 20_000)
    ideal_stock[202] = max(int(ideal_stock.get(202) or 0), slots * 20_000)
    fleets, _leftover = plan_expo_wave(
        expo_slots=slots,
        stock=ideal_stock,
        ship_modes=ship_modes,
        use_cargo_cap=True,
        hyperspace_tech=hyperspace_tech,
        player_class=player_class,
        economy_speed=economy_speed,
        top1_points=top1_points,
        lf_bonus_pct=lf_bonus_pct,
        ships_data=ships_data,
    )
    ships_need: dict[int, int] = {}
    last_cargo = 0
    fleet_rows: list[dict[str, Any]] = []
    for fleet in fleets:
        cargo = composition_cargo(
            fleet,
            ships_data=ships_data,
            hyperspace_tech=hyperspace_tech,
            player_class=player_class,
        )
        last_cargo = cargo
        has_pf = int(fleet.get(219) or 0) > 0
        fleet_rows.append(
            {
                "ships": {str(sid): int(n) for sid, n in fleet.items() if int(n) > 0},
                "has_pathfinder": has_pf,
                "cargo": cargo,
                "target": target_pf if has_pf else target_no,
            }
        )
        for sid, n in fleet.items():
            ships_need[int(sid)] = int(ships_need.get(int(sid)) or 0) + int(n or 0)
    return {
        "slots": slots,
        "fleets_with_pathfinder": fleets_pf,
        "target_with_pathfinder": target_pf,
        "target_without_pathfinder": target_no,
        "cargo_target_wave": cargo_wave,
        "ships_need": ships_need,
        "fleets": fleet_rows,
        "sample_cargo": last_cargo,
    }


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
    """Floty ekspo + reszta na księżycu. Podział na N slotów, cel ładowni na flotę."""
    return plan_expo_wave(
        expo_slots=expo_slots,
        stock=stock,
        ship_modes=ship_modes,
        use_cargo_cap=use_cargo_cap,
        hyperspace_tech=hyperspace_tech,
        player_class=player_class,
        economy_speed=economy_speed,
        top1_points=top1_points,
        lf_bonus_pct=lf_bonus_pct,
        ships_data=ships_data,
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
    Transportery na N części (N = sloty ekspo).
    cap_mt_dt: (mt, dt) nadpisuje split MT/DT na każdej flocie ekspo.
    """
    slots = max(0, int(expo_slots))
    if slots <= 0:
        return [], dict(stock)
    parts = divide_fleets(
        free_slots=slots,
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
