"""Etap 2A FŻ: planer bazy, +10/+5, populacja T2, budżet 20%, Dosył, bezpieczniki."""

from __future__ import annotations

import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend.bot.core.state.settings import settings
from backend.bot.data.lifeforms import (
    building_id_for_slot,
    population_requirement,
)
from backend.bot.game.account.model import Account, Planet
from backend.bot.game.lifeforms.click import (
    _pick_planet,
    clear_lf_backoff,
    click_lf_upgrade,
    lf_queue_in_backoff,
    lf_tech_is_on,
    mark_lf_queue_backoff,
)
from backend.bot.game.lifeforms.dispatch import apply_lf_dispatch
from backend.bot.game.lifeforms.goals import selected_tech_ids
from backend.bot.game.account.lifeforms import _READ_LF_BUILDINGS_JS, _queue_from_scan
from backend.bot.game.account.axis import simulate_planet_axis
from backend.bot.game.lifeforms.planner import (
    lf_budget_of,
    lf_click_allowed,
    lf_queue_idle,
    next_lf_build,
    next_lf_research,
    pick_lf_batch,
    plan_lf_planet,
)
from backend.bot.game.lifeforms.presets import effective_lf_caps, preset_caps

RACES = (
    ("humans", 111),
    ("rocktal", 121),
    ("mecha", 131),
    ("kaelesh", 141),
)


def _planet(race: str, buildings: dict, **extra) -> Planet:
    account = Account()
    raw = {
        "id": "11",
        "name": "Test",
        "galaxy": 1,
        "system": 2,
        "position": 3,
        "buildings": {"14": 5, "15": 1},
        "resources": {
            "metal": extra.pop("metal", 50_000_000),
            "crystal": extra.pop("crystal", 50_000_000),
            "deuterium": extra.pop("deuterium", 50_000_000),
            "energy": extra.pop("energy", 50_000),
        },
        "temperature_max": 20,
        "lf_race": race,
        "lf_buildings": {str(k): v for k, v in buildings.items()},
        "lf_population": extra.pop("lf_population", 0),
        "lf_technologies": extra.pop("lf_technologies", {}),
        "lf_target_housing": extra.pop("lf_target_housing", 50),
        "lf_target_lab": extra.pop("lf_target_lab", 5),
        "lf_target_t2": extra.pop("lf_target_t2", 7),
        "lf_target_tier": extra.pop("lf_target_tier", ""),
        "lf_caps_override": extra.pop("lf_caps_override", False),
        "lf_auto_research_target": extra.pop("lf_auto_research_target", 0),
        "lf_goals": extra.pop("lf_goals", []),
        "lf_autobuild": extra.pop("lf_autobuild", True),
    }
    raw.update(extra)
    planet = Planet(raw, account)
    account.planets[planet.id] = planet
    return planet


def _ids(race: str) -> tuple[int, int, int, int]:
    return (
        building_id_for_slot(race, 1),
        building_id_for_slot(race, 2),
        building_id_for_slot(race, 3),
        building_id_for_slot(race, 4),
    )


def test_food_ahead_of_housing_all_races() -> None:
    for race, _prefix in RACES:
        h, f, _lab, _t2 = _ids(race)
        p0 = _planet(race, {h: 0, f: 0})
        step = next_lf_build(p0)
        assert step is not None, race
        assert step["tech_id"] == f, (race, step)
        assert step["why"] == "food"

        p1 = _planet(race, {h: 0, f: 1})
        step = next_lf_build(p1)
        assert step is not None and step["tech_id"] == h, (race, step)
        assert step["why"] == "housing"

        p2 = _planet(race, {h: 10, f: 10})
        step = next_lf_build(p2)
        assert step is not None and step["tech_id"] == f, (race, step)

        p3 = _planet(race, {h: 10, f: 11})
        step = next_lf_build(p3)
        assert step is not None and step["tech_id"] == h, (race, step)


def test_plus10_vs_plus1() -> None:
    race = "humans"
    h, f, _lab, _t2 = _ids(race)
    planet = _planet(race, {h: 0, f: 0})
    step = next_lf_build(planet)
    batch = pick_lf_batch(step, planet, has_multi=True)
    assert batch is not None
    assert batch["batch"] == 10, batch
    assert batch["tech_id"] == f

    low = _planet(race, {h: 0, f: 0}, metal=20, crystal=10, deuterium=0)
    step = next_lf_build(low)
    batch = pick_lf_batch(step, low, has_multi=True)
    assert batch is not None
    # ≥10 brakujących poziomów: zostaje +10, nawet przy małej kupce.
    assert batch["batch"] == 10, batch

    near = _planet(race, {h: 50, f: 49})
    step = next_lf_build(near)
    assert step is not None and step["tech_id"] == f
    batch = pick_lf_batch(step, near, has_multi=True)
    assert batch is not None
    assert batch["batch"] == 1, batch

    no_btn = pick_lf_batch(next_lf_build(planet), planet, has_multi=False)
    assert no_btn is not None and no_btn["batch"] == 10

    # 005: przy ≥10 poziomach nie spadamy do +1, nawet gdy energia starcza tylko na +1.
    low_e = _planet("kaelesh", {14101: 0, 14102: 0}, energy=50)
    step = next_lf_build(low_e)
    batch = pick_lf_batch(step, low_e, has_multi=True)
    assert batch is not None
    assert batch["batch"] == 10, batch
    planned = plan_lf_planet(low_e)
    assert planned["build"] is not None
    assert planned["build"]["batch"] == 10, planned["build"]

    lab = _planet("humans", {11101: 50, 11102: 51, 11103: 0})
    step = next_lf_build(lab)
    batch = pick_lf_batch(step, lab, has_multi=True)
    assert batch is not None and batch["tech_id"] == 11103
    assert batch["batch"] == 1, batch


def test_research_plus5_vs_plus1() -> None:
    techs = {
        "1": {"slot": 1, "state": "selected", "tech_id": 11201, "level": 0, "race": "humans"},
        "2": {"slot": 2, "state": "empty"},
    }
    planet = _planet(
        "humans",
        {11101: 50, 11102: 51, 11103: 5, 11104: 7},
        lf_technologies=techs,
        lf_auto_research_target=10,
        lf_target_housing=50,
    )
    step = next_lf_research(planet)
    assert step is not None
    assert step["tech_id"] == 11201
    batch = pick_lf_batch(step, planet, has_multi=True)
    assert batch is not None and batch["batch"] == 5, batch

    planet.lf_technologies["1"]["level"] = 8
    step = next_lf_research(planet)
    batch = pick_lf_batch(step, planet, has_multi=True)
    assert batch is not None and batch["batch"] == 1, batch


def test_slot04_needs_population() -> None:
    # Kaelesh: JSON mówi 30M na poz. 1 i mieszkania 42.
    t2 = building_id_for_slot("kaelesh", 4)
    assert population_requirement(t2, 1) == 30_000_000
    ready = {14101: 50, 14102: 51, 14103: 5, 14104: 0}
    low = _planet("kaelesh", ready, lf_population=29_999_999, lf_target_t2=7)
    step = next_lf_build(low)
    assert step is None or step["tech_id"] != t2, step

    ok = _planet("kaelesh", ready, lf_population=30_000_000, lf_target_t2=7)
    step = next_lf_build(ok)
    assert step is not None and step["tech_id"] == t2, step
    assert step["why"] == "t2"

    # Ludzie: 20M z JSON, nie 30M.
    humans_t2 = building_id_for_slot("humans", 4)
    assert population_requirement(humans_t2, 1) == 20_000_000
    h_low = _planet(
        "humans",
        {11101: 50, 11102: 51, 11103: 5, 11104: 0},
        lf_population=19_999_999,
    )
    step = next_lf_build(h_low)
    assert step is None or step["tech_id"] != humans_t2
    h_ok = _planet(
        "humans",
        {11101: 50, 11102: 51, 11103: 5, 11104: 0},
        lf_population=20_000_000,
    )
    step = next_lf_build(h_ok)
    assert step is not None and step["tech_id"] == humans_t2


def test_lab_after_housing_food() -> None:
    planet = _planet("mecha", {13101: 50, 13102: 51, 13103: 0})
    step = next_lf_build(planet)
    assert step is not None and step["tech_id"] == 13103
    assert step["why"] == "lab"


def test_budget_20_pct() -> None:
    pool = {"metal": 1000, "crystal": 2000, "deuterium": 500}
    old = int(getattr(settings, "lf_budget_pct", 20) or 20)
    try:
        settings.lf_budget_pct = 20
        budget = lf_budget_of(pool)
        assert budget == {"metal": 200, "crystal": 400, "deuterium": 100}
        settings.lf_budget_pct = 10
        budget = lf_budget_of(pool)
        assert budget["metal"] == 100
    finally:
        settings.lf_budget_pct = old


def test_never_picks_empty_slots_or_artifacts() -> None:
    techs = {
        "1": {"slot": 1, "state": "empty"},
        "2": {"slot": 2, "state": "locked"},
        "3": {"slot": 3, "state": "selected", "tech_id": 11203, "level": 1, "race": "humans"},
    }
    planet = _planet(
        "humans",
        {11101: 50, 11102: 51, 11103: 5},
        lf_technologies=techs,
        lf_auto_research_target=5,
    )
    chosen = selected_tech_ids(planet)
    assert chosen == {11203}
    step = next_lf_research(planet)
    assert step is not None
    assert step["tech_id"] == 11203
    assert lf_click_allowed(step, planet)
    fake = {"kind": "research", "tech_id": 11201}
    assert not lf_click_allowed(fake, planet)
    planet.lf_race = None
    assert next_lf_build(planet) is None
    assert next_lf_research(planet) is None


class _FakeLoc:
    def __init__(self, n: int = 0) -> None:
        self._n = n

    def count(self) -> int:
        return self._n

    def is_visible(self) -> bool:
        return self._n > 0

    @property
    def first(self):
        return self


class _FakePage:
    def __init__(self, on_ids: set[int]) -> None:
        self.on_ids = on_ids
        self.clicked: list[str] = []

    def locator(self, sel: str):
        for tech_id in self.on_ids:
            if f'data-technology="{tech_id}"' in sel and 'data-status="on"' in sel:
                return _FakeLoc(1)
        return _FakeLoc(0)


def test_click_refuses_when_status_not_on() -> None:
    page = _FakePage(set())
    assert lf_tech_is_on(page, 11101, research=False) is False
    assert click_lf_upgrade(page, 11101, plus=1, research=False) is False
    page_empty_slot = _FakePage(set())
    assert click_lf_upgrade(page_empty_slot, 11201, plus=5, research=True) is False


def test_manual_goal_beats_auto() -> None:
    planet = _planet(
        "humans",
        {11101: 5, 11102: 6, 11103: 0},
        lf_goals=[{"kind": "building", "slot": 3, "to": 1}],
        lf_target_housing=50,
    )
    # Lab wymaga 21/22 — cel ręczny nie przejdzie, automat wraca do mieszkań/jedzenia.
    step = next_lf_build(planet)
    assert step is not None and step["why"] in ("food", "housing")

    planet = _planet(
        "humans",
        {11101: 25, 11102: 26, 11103: 0},
        lf_goals=[{"kind": "building", "slot": 3, "to": 1}],
    )
    step = next_lf_build(planet)
    assert step is not None and step["tech_id"] == 11103
    assert step["why"] == "goal"


def test_energy_blocks_food() -> None:
    planet = _planet("humans", {11101: 0, 11102: 0}, energy=0)
    step = next_lf_build(planet)
    # Jedzenie zjada energię — przy 0 wolnej nie klikamy i nie skaczemy do mieszkań.
    assert step is None


def test_dispatch_combined_pack() -> None:
    planet = _planet("humans", {11101: 0, 11102: 0}, metal=0, crystal=0, deuterium=0)
    planet.lf_autobuild = True
    old_lf = bool(getattr(settings, "lf_build_enabled", False))
    old_pct = int(getattr(settings, "lf_budget_pct", 20) or 20)
    try:
        settings.lf_build_enabled = True
        settings.lf_budget_pct = 20
        row = {
            "planet_id": planet.id,
            "is_hub": False,
            "pack_kind": "build",
            "skip_code": "",
            "skip": "",
            "can_send": True,
            "send_at": time.time(),
            "eta_s": 600,
            "metal": 1000,
            "crystal": 400,
            "deuterium": 0,
            "local_metal": 0,
            "local_crystal": 0,
            "local_deuterium": 0,
            "cap_metal": 10_000_000,
            "cap_crystal": 10_000_000,
            "cap_deuterium": 10_000_000,
            "orders": [{"item_id": 1, "to_level": 10}],
        }

        class _Hub:
            id = "hub"
            is_moon = True

        # Pula huba z księżyca — wstaw zapas na konto.
        from backend.bot.game.account.model import Moon

        planet.account.moons["hub"] = Moon(
            {"planet_id": "hub", "metal": 1_000_000, "crystal": 1_000_000, "deuterium": 1_000_000}
        )
        planet.account.active_hub_id = "hub"
        apply_lf_dispatch(planet.account, row, planet, _Hub(), now=time.time())
        assert str(row.get("lf_label") or ""), row
        assert int(row.get("lf_metal") or 0) + int(row.get("lf_crystal") or 0) > 0
        # Wspólna paczka: dosył budowy urósł o brak FŻ.
        assert int(row["metal"]) >= 1000
        assert row.get("lf_combined") is True
        assert "FŻ" not in str(row.get("pack_kind"))
    finally:
        settings.lf_build_enabled = old_lf
        settings.lf_budget_pct = old_pct


def test_dispatch_separate_lf_pack() -> None:
    planet = _planet("humans", {11101: 0, 11102: 0}, metal=0, crystal=0, deuterium=0)
    old_lf = bool(getattr(settings, "lf_build_enabled", False))
    try:
        settings.lf_build_enabled = True
        settings.lf_budget_pct = 20
        from backend.bot.game.account.model import Moon

        planet.account.moons["hub"] = Moon(
            {"planet_id": "hub", "metal": 1_000_000, "crystal": 1_000_000, "deuterium": 1_000_000}
        )
        row = {
            "planet_id": planet.id,
            "name": "Test",
            "is_hub": False,
            "pack_kind": "build",
            "skip_code": "brak_paczki",
            "skip": "brak_paczki",
            "can_send": False,
            "send_at": 0.0,
            "eta_s": 600,
            "metal": 0,
            "crystal": 0,
            "deuterium": 0,
            "local_metal": 0,
            "local_crystal": 0,
            "local_deuterium": 0,
            "cap_metal": 10_000_000,
            "cap_crystal": 10_000_000,
            "cap_deuterium": 10_000_000,
            "orders": [],
        }

        class _Hub:
            id = "hub"
            is_moon = True

        apply_lf_dispatch(planet.account, row, planet, _Hub(), now=time.time())
        assert row.get("pack_kind") == "lf", row
        assert row.get("can_send") is True
        assert int(row.get("metal") or 0) + int(row.get("crystal") or 0) > 0
        assert row.get("priority") == "niski"
    finally:
        settings.lf_build_enabled = old_lf


def test_queue_data_end_plus_3s() -> None:
    now = 1_000_000.0
    queue = [{"id": 11102, "to": 10, "start": now - 10, "end": now, "paid": True}]
    assert lf_queue_idle(queue, now=now) is False
    assert lf_queue_idle(queue, now=now + 2.9) is False
    assert lf_queue_idle(queue, now=now + 3.0) is True
    ready = _queue_from_scan(
        [{"id": 11102, "to": 10, "start": now - 10, "end": now}],
        research=False,
    )
    assert ready[0]["end"] == now
    assert ready[0]["ready_at"] == now + 3.0

    html = """
    <div id="lfbuildings"><div id="technologies">
      <li class="technology" data-technology="11102" data-status="active">
        <span class="level" data-value="32"></span>
        <span class="targetlevel" data-value="33"></span>
      </li>
    </div></div>
    <div id="productionboxlfbuildingcomponent">
      <table class="construction active">
        <tr><td>
          <a onclick="cancellfbuilding(11102, 747777, 'x')"
             data-tooltip-title="Anulować rozbudowę budynku Farma Biosfery do poziomu 33?">x</a>
          <span class="level">Poziom 33</span>
          <time class="countdown lfbuildingCountdown" data-start="1798332733" data-end="1798333028"></time>
        </td></tr>
      </table>
      <table class="queue">
        <tr><td>
          <a onclick="cancellfbuilding(11102, 747778, 'x')"
             data-tooltip-title="Anulować rozbudowę budynku Farma Biosfery do poziomu 34?">x</a>
        </td></tr>
      </table>
    </div>
    """
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        page = browser.new_page()
        page.set_content(html)
        data = page.evaluate(_READ_LF_BUILDINGS_JS)
        browser.close()
    assert data is not None
    assert data["queue"], data
    assert data["queue"][0]["id"] == 11102
    assert data["queue"][0]["end"] == 1798333028
    assert data["queue"][0]["to"] == 33
    assert any(int(row.get("to") or 0) == 34 for row in data["queue"])


def test_failed_click_sets_backoff_and_skips_revisit() -> None:
    clear_lf_backoff()
    planet = _planet("kaelesh", {14101: 0, 14102: 0}, energy=50_000)
    planet.lf_autobuild = True
    old_lf = bool(getattr(settings, "lf_build_enabled", False))
    try:
        settings.lf_build_enabled = True
        now = time.time()
        picked = _pick_planet(planet.account, now=now)
        assert picked is not None and str(picked.id) == str(planet.id)
        mark_lf_queue_backoff(planet.id, "lf_building", now=now, reason="brak_energii")
        assert lf_queue_in_backoff(planet.id, "lf_building", now=now + 1)
        # Natychmiastowy ponowny skok na tę samą kolejkę jest zablokowany.
        assert _pick_planet(planet.account, now=now + 1) is None
        assert not lf_queue_in_backoff(planet.id, "lf_building", now=now + 91)
        again = _pick_planet(planet.account, now=now + 91)
        assert again is not None and str(again.id) == str(planet.id)
    finally:
        settings.lf_build_enabled = old_lf
        clear_lf_backoff()


_PRESET_EXPECT = {
    "start": {
        "humans": (21, 22, 1, 0),
        "rocktal": (21, 22, 1, 0),
        "mecha": (21, 22, 1, 0),
        "kaelesh": (21, 22, 1, 0),
    },
    "tier1": {
        "humans": (27, 28, 1, 0),
        "rocktal": (28, 29, 1, 0),
        "mecha": (24, 25, 1, 0),
        "kaelesh": (27, 28, 1, 0),
    },
    "tier2": {
        "humans": (50, 51, 5, 8),
        "rocktal": (51, 52, 5, 7),
        "mecha": (48, 49, 5, 6),
        "kaelesh": (49, 50, 5, 8),
    },
}


def test_presets_all_tiers_all_races() -> None:
    for race, _prefix in RACES:
        off = preset_caps("off", race)
        assert off == {"housing": 0, "food": 0, "lab": 0, "t2": 0}
        planet_off = _planet(race, {}, lf_target_tier="off")
        caps_off = effective_lf_caps(planet_off)
        assert caps_off["enabled"] is False
        assert next_lf_build(planet_off) is None

        for tier, by_race in _PRESET_EXPECT.items():
            want = by_race[race]
            got = preset_caps(tier, race)
            assert got is not None, (tier, race)
            assert (got["housing"], got["food"], got["lab"], got["t2"]) == want, (tier, race, got)
            planet = _planet(race, {}, lf_target_tier=tier)
            caps = effective_lf_caps(planet)
            assert caps["enabled"] is True
            assert (caps["housing"], caps["food"], caps["lab"], caps["t2"]) == want, (tier, race, caps)
            # Automat celuje w preset, nie w stare 50/5/7.
            h, f, _lab, _t2 = _ids(race)
            step = next_lf_build(_planet(race, {h: 0, f: 0}, lf_target_tier=tier))
            assert step is not None and step["tech_id"] == f, (tier, race, step)

    # Ręczne liczby ponad preset.
    over = _planet(
        "humans",
        {11101: 0, 11102: 0},
        lf_target_tier="start",
        lf_caps_override=True,
        lf_target_housing=30,
        lf_target_lab=2,
        lf_target_t2=0,
    )
    caps = effective_lf_caps(over)
    assert caps["housing"] == 30
    assert caps["food"] == 31
    assert caps["lab"] == 2

    # Stary zapis bez tier — dotychczasowe sufity.
    legacy = _planet("humans", {11101: 50, 11102: 51, 11103: 0})
    assert legacy.lf_target_tier == ""
    caps = effective_lf_caps(legacy)
    assert caps["housing"] == 50
    assert caps["lab"] == 5
    step = next_lf_build(legacy)
    assert step is not None and step["tech_id"] == 11103


def _eco_mine(start_at: float, *, metal: int, crystal: int, seconds: int = 60) -> dict:
    return {
        "item_id": 1,
        "kind": "building",
        "from_level": 10,
        "to_level": 11,
        "quantity": 1,
        "metal": metal,
        "crystal": crystal,
        "deuterium": 0,
        "seconds": seconds,
        "start_at": start_at,
        "complete_at": start_at + seconds,
        "why": "roi",
        "name": "Kopalnia metalu",
        "energy": 0,
    }


def test_lf_cheaper_delays_eco() -> None:
    now = 1_700_000_000.0
    # Mała kupka: tanie FŻ rusza pierwsze i zabiera surowce, kopalnia czeka dłużej.
    planet = _planet(
        "humans",
        {11101: 0, 11102: 0},
        lf_target_tier="start",
        metal=1100,
        crystal=450,
        deuterium=0,
        energy=50_000,
    )
    planet.buildings["21"] = 2
    planet.storage = {"metal": 1_000_000, "crystal": 1_000_000, "deuterium": 1_000_000}
    # Po zmianie buildings recalc nadpisuje hourly — ustawiamy tempo na końcu.
    planet.hourly = {"metal": 3600, "crystal": 3600, "deuterium": 0}
    # Kopalnia droższa niż paczka FŻ +10 (ok. 1065/422).
    eco = [_eco_mine(now, metal=20_000, crystal=10_000)]
    without = simulate_planet_axis(planet, now, eco_orders=eco, include_lf=False)
    with_lf = simulate_planet_axis(planet, now, eco_orders=eco, include_lf=True)
    assert with_lf["lf_buildings"], with_lf
    assert without["buildings"], without
    assert with_lf["buildings"], with_lf
    t_without = float(without["buildings"][0]["start_at"])
    t_with = float(with_lf["buildings"][0]["start_at"])
    t_lf = float(with_lf["lf_buildings"][0]["start_at"])
    assert t_lf <= t_with + 1e-6, (t_lf, t_with)
    assert t_with > t_without + 1.0, (t_with, t_without)


def test_tie_parallel_and_eco_priority() -> None:
    now = 1_700_000_100.0
    planet = _planet(
        "humans",
        {11101: 0, 11102: 0},
        lf_target_tier="start",
        metal=10_000,
        crystal=10_000,
        deuterium=10_000,
        energy=50_000,
    )
    planet.buildings["21"] = 2
    planet.storage = {"metal": 1_000_000, "crystal": 1_000_000, "deuterium": 1_000_000}
    planet.hourly = {"metal": 0, "crystal": 0, "deuterium": 0}
    eco = [_eco_mine(now, metal=100, crystal=50)]
    both = simulate_planet_axis(planet, now, eco_orders=eco, include_lf=True)
    assert both["buildings"] and both["lf_buildings"], both
    # Stać na oba od razu → start równoległy w tej samej chwili.
    assert abs(float(both["buildings"][0]["start_at"]) - float(both["lf_buildings"][0]["start_at"])) < 1.0

    # Starczy tylko na jeden: pierwszeństwo ma zwykły budynek.
    # Końcówka FŻ: food 21→22 kosztuje 8499/3399. Kopalnia 100/50.
    # Kupka pokrywa każdy krok osobno, ale nie sumę — remis, wygrywa eko.
    tight = _planet(
        "humans",
        {11101: 21, 11102: 21},
        lf_target_tier="start",
        metal=8499,
        crystal=3399,
        deuterium=0,
        energy=50_000,
    )
    tight.buildings["21"] = 2
    tight.storage = {"metal": 1_000_000, "crystal": 1_000_000, "deuterium": 1_000_000}
    tight.hourly = {"metal": 0, "crystal": 0, "deuterium": 0}
    one = simulate_planet_axis(tight, now, eco_orders=eco, include_lf=True)
    assert one["buildings"], one
    assert float(one["buildings"][0]["start_at"]) <= now + 1.0
    # FŻ nie startuje w tej samej chwili, bo kupka poszła na kopalnię.
    assert not one["lf_buildings"] or float(one["lf_buildings"][0]["start_at"]) > float(
        one["buildings"][0]["start_at"]
    ) + 0.5


def test_sats_for_lf_energy() -> None:
    now = 1_700_000_200.0
    planet = _planet(
        "humans",
        {11101: 0, 11102: 0},
        lf_target_tier="start",
        metal=50_000,
        crystal=50_000,
        deuterium=50_000,
        energy=0,
    )
    planet.buildings["21"] = 4
    planet.temperature_max = 20
    planet.storage = {"metal": 1_000_000, "crystal": 1_000_000, "deuterium": 1_000_000}
    planet.hourly = {"metal": 1000, "crystal": 1000, "deuterium": 100}
    eco = [_eco_mine(now, metal=10_000, crystal=5_000)]
    axis = simulate_planet_axis(planet, now, eco_orders=eco, include_lf=True)
    assert axis["lf_buildings"], axis
    sats = [row for row in axis["shipyard"] if int(row.get("item_id") or 0) == 212]
    assert sats, axis["shipyard"]
    assert any("Satelita" in str(row.get("label") or row.get("name") or "") for row in sats)
    lf_start = float(axis["lf_buildings"][0]["start_at"])
    sat_start = min(float(row["start_at"]) for row in sats)
    assert sat_start <= lf_start + 1e-6, (sat_start, lf_start)


def test_include_lf_false_skips_queue() -> None:
    now = 1_700_000_300.0
    planet = _planet("humans", {11101: 0, 11102: 0}, lf_target_tier="start")
    eco = [_eco_mine(now, metal=100, crystal=50)]
    axis = simulate_planet_axis(planet, now, eco_orders=eco, include_lf=False)
    assert axis["lf_buildings"] == []
    assert axis["buildings"]


def test_plan_skips_busy_queue() -> None:
    now = time.time()
    planet = _planet("humans", {11101: 0, 11102: 0})
    planet.lf_building_queue = [
        {"id": 11102, "name": "Farma", "to": 1, "start": now, "end": now + 100, "paid": True}
    ]
    planned = plan_lf_planet(planet, now=now)
    assert planned["build"] is None
    assert planned["build_idle"] is False
    # Sam data-end już minął, ale bufor +3 s jeszcze trwa.
    planet.lf_building_queue = [
        {"id": 11102, "name": "Farma", "to": 1, "start": now - 20, "end": now - 1, "paid": True}
    ]
    planned = plan_lf_planet(planet, now=now)
    assert planned["build"] is None
    assert planned["build_idle"] is False
    planned = plan_lf_planet(planet, now=now + 3)
    assert planned["build_idle"] is True


def main() -> None:
    test_food_ahead_of_housing_all_races()
    test_plus10_vs_plus1()
    test_research_plus5_vs_plus1()
    test_slot04_needs_population()
    test_lab_after_housing_food()
    test_budget_20_pct()
    test_never_picks_empty_slots_or_artifacts()
    test_click_refuses_when_status_not_on()
    test_manual_goal_beats_auto()
    test_energy_blocks_food()
    test_dispatch_combined_pack()
    test_dispatch_separate_lf_pack()
    test_queue_data_end_plus_3s()
    test_failed_click_sets_backoff_and_skips_revisit()
    test_plan_skips_busy_queue()
    test_presets_all_tiers_all_races()
    test_lf_cheaper_delays_eco()
    test_tie_parallel_and_eco_priority()
    test_sats_for_lf_energy()
    test_include_lf_false_skips_queue()
    print("OK: planer FŻ, presety tierów, wspólna oś min(t_eco, t_lf)")


if __name__ == "__main__":
    main()
