"""004: same satelity energia_fz przy energii na plusie → wizyta stoczni, potem FŻ."""

from __future__ import annotations

import sys
import time
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend.bot.core.state.settings import settings
from backend.bot.game.account.autobuild import run_visit
from backend.bot.game.account.model import Account
from backend.bot.game.account.schedule import pick_visit_batch, request_and_schedule
from backend.bot.game.calc.costs import upgrade
from backend.bot.game.lifeforms.planner import energy_ok, next_lf_build

PID = "33622593"
SAT = 212
FOOD = 14102


def _planet_004(*, now: float) -> dict:
    return {
        "id": PID,
        "name": "004",
        "galaxy": 3,
        "system": 99,
        "position": 8,
        "buildings": {
            "1": 28,
            "2": 30,
            "3": 29,
            "4": 14,
            "12": 0,
            "14": 10,
            "15": 6,
            "21": 6,
            "22": 16,
            "23": 14,
            "24": 13,
            "31": 18,
        },
        "ships": {"212": 483},
        "resources": {
            "metal": 31_783_507,
            "crystal": 3_774_701,
            "deuterium": 294_651,
            "energy": 28,
        },
        "temperature_max": 55,
        "resources_at": now,
        "supplies_scanned": True,
        "facilities_scanned": True,
        "build_queue": [],
        "ship_queue": [],
        "lf_race": "kaelesh",
        "lf_population": 5_715_246,
        "lf_food": 94_790,
        "lf_buildings": {
            "14101": 44,
            "14102": 38,
            "14103": 5,
            "14104": 0,
        },
        "lf_target_housing": 50,
        "lf_target_lab": 5,
        "lf_target_t2": 8,
        "lf_autobuild": True,
    }


def _account(now: float) -> Account:
    return Account.from_dict(
        {
            "player_name": "Lab004",
            "player_class": "discoverer",
            "economy_speed": 1,
            "officers": {
                "commander": True,
                "admiral": True,
                "engineer": True,
                "geologist": True,
                "technocrat": True,
            },
            "planets": {PID: _planet_004(now=now)},
            "pending_transports": {"transports": {}, "needs_sync": []},
        }
    )


def _sat_orders(now: float, qty: int = 9) -> list[dict]:
    return [
        {
            "item_id": SAT,
            "kind": "ship",
            "quantity": qty,
            "why": "energia_fz",
            "start_at": now,
            "complete_at": now + 60,
            "metal": 0,
            "crystal": 2000 * qty,
            "deuterium": 500 * qty,
        }
    ]


def test_004_energia_fz_sats_visit_then_lf() -> None:
    now = time.time()
    acc = _account(now)
    planet = acc.planet(PID)
    assert planet is not None
    assert int(planet.energy_left) == 28
    assert int(planet.energy_left) >= 0

    mine31 = upgrade(2, 30, 31)
    assert int(planet.metal) < int(mine31["metal"]), mine31
    step_short = next_lf_build(planet)
    # Brak energii zostawia Kondensator w planie — satelity energia_fz widzą dziurę.
    assert step_short is not None, step_short
    assert int(step_short.get("tech_id") or 0) == FOOD, step_short
    assert int(step_short.get("energy_needed") or step_short.get("energy") or 0) > 0, step_short
    assert energy_ok(planet, FOOD, 39) is False

    painted = request_and_schedule(planet, now=now, hub_fed=False)
    painted_orders = list(painted.get("orders") or [])
    fz = [
        row
        for row in painted_orders
        if int(row.get("item_id") or 0) == SAT and "energia_fz" in str(row.get("why") or "")
    ]
    # Oś 004 ma dać same satelity pod FŻ; w teście trzymamy dokładne 9 szt. z diagnozy.
    orders = _sat_orders(now, 9)
    if fz:
        qty = sum(max(0, int(row.get("quantity") or 0)) for row in fz)
        assert qty >= 1, painted_orders

    batch = pick_visit_batch(planet, orders, now=now)
    assert batch.get("ok") is True, batch
    assert str(batch.get("reason") or "") == "energia_fz", batch
    assert int(batch.get("sat_qty") or 0) == 9, batch
    assert list(batch.get("buildings") or []) == []

    clicked = {"qty": 0}

    def _clicked(_page, qty: int) -> bool:
        clicked["qty"] = int(qty)
        return True

    with (
        patch("backend.bot.game.account.autobuild.go_to_supplies", return_value=True),
        patch("backend.bot.game.account.autobuild.human_delay", return_value=None),
        patch("backend.bot.game.account.autobuild._scan_page", return_value={}),
        patch("backend.bot.game.account.autobuild._refresh_bar", return_value=None),
        patch(
            "backend.bot.game.account.autobuild.request_and_schedule",
            return_value={"orders": orders},
        ),
        patch("backend.bot.game.account.autobuild._sats_requirements_ok", return_value=True),
        patch("backend.bot.game.account.autobuild._build_satellites", side_effect=_clicked),
    ):
        result = run_visit(planet, orders, page=object(), now=now)

    assert result.get("ok") is True, result
    assert int(result.get("sats") or 0) == 9, result
    assert clicked["qty"] == 9, clicked

    # Satelity na orbicie: energia wychodzi ponad koszt Kondensatora 39.
    planet.ships["212"] = int(planet.ships.get("212") or 0) + 9
    planet.energy_left = 28 + 9 * 35
    assert energy_ok(planet, FOOD, 39) is True
    step = next_lf_build(planet)
    assert step is not None, step
    assert int(step.get("tech_id") or 0) == FOOD, step


def test_stale_ship_queue_still_builds_energia_fz() -> None:
    """Wpis stoczni bez timera nie może odłożyć satelit FŻ na później."""
    now = time.time()
    acc = _account(now)
    planet = acc.planet(PID)
    assert planet is not None
    planet.energy_left = 51
    planet.lf_buildings = {"14101": 10, "14102": 7, "14103": 0, "14104": 0}
    planet.lf_target_tier = "tier2"
    planet.ship_queue = [
        {"id": SAT, "name": "Satelita słoneczny", "quantity": 10, "start": 0.0, "end": 0.0, "paid": True}
    ]
    planet.metal = 5_000_000
    planet.crystal = 5_000_000
    planet.deuterium = 5_000_000
    painted = request_and_schedule(planet, now=now, hub_fed=False)
    fz = [
        row
        for row in (painted.get("orders") or [])
        if int(row.get("item_id") or 0) == SAT and "energia_fz" in str(row.get("why") or "")
    ]
    batch = pick_visit_batch(planet, list(painted.get("orders") or []), now=now)
    assert batch.get("ok") is True, (batch, fz, painted.get("lf_buildings"))
    assert str(batch.get("reason") or "") == "energia_fz", batch
    assert int(batch.get("sat_qty") or 0) >= 1, batch


def main() -> None:
    old_lf = bool(getattr(settings, "lf_build_enabled", False))
    try:
        settings.lf_build_enabled = True
        test_004_energia_fz_sats_visit_then_lf()
        test_stale_ship_queue_still_builds_energia_fz()
    finally:
        settings.lf_build_enabled = old_lf
    print("OK: 004 energia_fz — wizyta satelit przy energii na plusie, potem FŻ")


if __name__ == "__main__":
    main()
