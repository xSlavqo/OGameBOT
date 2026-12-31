"""Etap 2A FŻ: planer bazy, +10/+5, populacja T2, budżet 20%, Dosył, bezpieczniki."""

from __future__ import annotations

import inspect
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend.bot.core.state.settings import begin_test_settings

begin_test_settings()

from backend.bot.core.state.settings import settings
from backend.bot.data.lifeforms import (
    building_id_for_slot,
    population_requirement,
)
from backend.bot.game.account.model import Account, Planet
from backend.bot.game.lifeforms.click import (
    _covers_planet,
    _pick_planet,
    clear_lf_backoff,
    click_lf_upgrade,
    lf_queue_in_backoff,
    lf_tech_is_on,
    mark_lf_queue_backoff,
    note_lf_planet_served,
    run_lf_visit,
)
from backend.bot.game.lifeforms.dispatch import apply_lf_dispatch
from backend.bot.game.lifeforms.goals import lf_building_level, lf_tech_level, selected_tech_ids
from backend.bot.game.account.lifeforms import _READ_LF_BUILDINGS_JS, _queue_from_scan
from backend.bot.game.account.axis import simulate_planet_axis
from backend.bot.game.account.hub_queue import _trim_pack_to_ships
from backend.bot.game.account.orchestrator import plan_account
from backend.bot.game.account.schedule import _lf_energy_short, _scheme_fingerprint, schedule_scheme
from backend.bot.data.lifeforms import population_capacity
from backend.bot.game.lifeforms.planner import (
    expire_lf_queues,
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
    begin_test_settings()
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
    begin_test_settings()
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

    # Labo już na suficie — inaczej po 21/22 planer brałby slot 03 zamiast Jedzenia.
    near = _planet(race, {h: 50, f: 49, 11103: 5})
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
    begin_test_settings()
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
    begin_test_settings()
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
    begin_test_settings()
    planet = _planet("mecha", {13101: 50, 13102: 51, 13103: 0})
    step = next_lf_build(planet)
    assert step is not None and step["tech_id"] == 13103
    assert step["why"] == "lab"


def test_lab_right_after_unlock() -> None:
    begin_test_settings()
    # Ludzie: Labo wymaga 21/22 — przy 21/21 jeszcze Jedzenie, przy 21/22 już Labo.
    before = _planet("humans", {11101: 21, 11102: 21, 11103: 0}, lf_target_tier="tier2")
    step = next_lf_build(before)
    assert step is not None and step["tech_id"] == 11102, step
    assert step["why"] == "food"

    unlocked = _planet("humans", {11101: 21, 11102: 22, 11103: 0}, lf_target_tier="tier2")
    step = next_lf_build(unlocked)
    assert step is not None and step["tech_id"] == 11103, step
    assert step["why"] == "lab"

    # Kaelesh tier2: Refugium 40 / Kondensator 37 / Komnata 0 → najpierw Labo, nie 01/02.
    kael = _planet("kaelesh", {14101: 40, 14102: 37, 14103: 0}, lf_target_tier="tier2")
    step = next_lf_build(kael)
    assert step is not None and step["tech_id"] == 14103, step
    assert step["why"] == "lab"
    assert "Komnata" in str(step.get("name") or "")

    # Po dobiciu Labo do sufitu wraca Kondensator (Jedzenie w tyle za Mieszkaniami).
    after_lab = _planet("kaelesh", {14101: 40, 14102: 37, 14103: 5}, lf_target_tier="tier2")
    step = next_lf_build(after_lab)
    assert step is not None and step["tech_id"] == 14102, step
    assert step["why"] == "food"

    # start/tier1: Labo tylko do 1, potem znowu 01/02.
    start_lab = _planet("kaelesh", {14101: 21, 14102: 22, 14103: 0}, lf_target_tier="start")
    step = next_lf_build(start_lab)
    assert step is not None and step["tech_id"] == 14103, step
    start_done = _planet("kaelesh", {14101: 20, 14102: 21, 14103: 1}, lf_target_tier="start")
    step = next_lf_build(start_done)
    assert step is not None and step["tech_id"] == 14101, step
    assert step["why"] == "housing"


def test_budget_20_pct() -> None:
    begin_test_settings()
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
    begin_test_settings()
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
    begin_test_settings()
    page = _FakePage(set())
    assert lf_tech_is_on(page, 11101, research=False) is False
    assert click_lf_upgrade(page, 11101, plus=1, research=False) is False
    page_empty_slot = _FakePage(set())
    assert click_lf_upgrade(page_empty_slot, 11201, plus=5, research=True) is False


def test_manual_goal_beats_auto() -> None:
    begin_test_settings()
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
    begin_test_settings()
    planet = _planet("humans", {11101: 0, 11102: 0}, energy=0)
    step = next_lf_build(planet)
    # Jedzenie zjada energię — krok zostaje w planie pod satelity, klik i tak sprawdzi energy_ok.
    assert step is not None, step
    assert step["why"] == "food", step
    assert int(step.get("energy_needed") or step.get("energy") or 0) > 0, step
    planned = plan_lf_planet(planet)
    assert planned.get("build") is not None, planned
    assert _covers_planet(planet, planned["build"]) is False


def test_dispatch_combined_pack() -> None:
    begin_test_settings()
    planet = _planet("humans", {11101: 0, 11102: 0}, metal=0, crystal=0, deuterium=0)
    planet.lf_autobuild = True
    old_lf = bool(getattr(settings, "lf_build_enabled", False))
    old_pct = int(getattr(settings, "lf_budget_pct", 20) or 20)
    try:
        settings.lf_build_enabled = True
        settings.autobuild_enabled = True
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
    begin_test_settings()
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
        assert row.get("priority") != "niski"
    finally:
        settings.lf_build_enabled = old_lf


def test_queue_data_end_plus_3s() -> None:
    begin_test_settings()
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
    begin_test_settings()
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
    begin_test_settings()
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
    begin_test_settings()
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
    begin_test_settings()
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
    lf0 = (one.get("lf_buildings") or [None])[0]
    if lf0 is not None and lf0.get("start_at") is not None:
        assert float(lf0["start_at"]) > float(one["buildings"][0]["start_at"]) + 0.5


def test_sats_for_lf_energy() -> None:
    begin_test_settings()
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


def test_axis_lf_no_duplicate_from_to() -> None:
    begin_test_settings()
    now = 1_700_000_400.0
    # Jak 005: jedzenie 7, mieszkania 10 — paczki +10 nie mogą iść dwa razy z rzędu.
    planet = _planet(
        "kaelesh",
        {14101: 10, 14102: 7},
        lf_target_tier="tier2",
        metal=5_000_000,
        crystal=5_000_000,
        deuterium=5_000_000,
        energy=50_000,
    )
    planet.buildings["21"] = 2
    planet.storage = {"metal": 10_000_000, "crystal": 10_000_000, "deuterium": 10_000_000}
    planet.hourly = {"metal": 50_000, "crystal": 50_000, "deuterium": 10_000}
    old_lf = bool(getattr(settings, "lf_build_enabled", False))
    try:
        settings.lf_build_enabled = True
        row = schedule_scheme(planet, {"name": "roi"}, now=now, include_lf=True)
    finally:
        settings.lf_build_enabled = old_lf
    planets = {str(planet.id): row}
    lf_rows = list(planets[str(planet.id)].get("lf_buildings") or [])
    assert lf_rows, planets[str(planet.id)]
    seen: set[tuple[int, int, int]] = set()
    for item in lf_rows:
        key = (
            int(item.get("tech_id") or 0),
            int(item.get("from_level") or 0),
            int(item.get("to_level") or 0),
        )
        assert key not in seen, (key, lf_rows)
        seen.add(key)
    food = [item for item in lf_rows if int(item.get("tech_id") or 0) == 14102]
    assert food, lf_rows
    assert int(food[0].get("from_level") or 0) == 7
    assert int(food[0].get("to_level") or 0) == 17
    later_food = [item for item in food[1:] if int(item.get("from_level") or 0) >= 17]
    assert later_food, food
    assert int(later_food[0].get("from_level") or 0) == 17


def test_include_lf_false_skips_queue() -> None:
    begin_test_settings()
    now = 1_700_000_300.0
    planet = _planet("humans", {11101: 0, 11102: 0}, lf_target_tier="start")
    eco = [_eco_mine(now, metal=100, crystal=50)]
    axis = simulate_planet_axis(planet, now, eco_orders=eco, include_lf=False)
    assert axis["lf_buildings"] == []
    assert axis["buildings"]


def test_plan_skips_busy_queue() -> None:
    begin_test_settings()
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
    # Po buforze wygasły wpis znika z planety.
    assert planet.lf_building_queue is None


def test_expired_lf_queue_clears_to_none() -> None:
    begin_test_settings()
    now = 1_700_000_500.0
    planet = _planet("kaelesh", {14101: 10, 14102: 7}, lf_target_tier="tier2")
    planet.lf_building_queue = [
        {
            "id": 14102,
            "name": "Kondensator Antymaterii",
            "to": 8,
            "start": now - 100,
            "end": now - 90,
            "ready_at": now - 87,
            "paid": True,
        }
    ]
    planet.lf_research_queue = [
        {"id": 14201, "to": 2, "start": now - 50, "end": now - 40, "ready_at": now - 37, "paid": True}
    ]
    planet.lf_technologies = {
        "1": {"slot": 1, "state": "selected", "tech_id": 14201, "level": 1, "race": "kaelesh"},
    }
    planned = plan_lf_planet(planet, now=now)
    assert planet.lf_building_queue is None, planet.lf_building_queue
    assert planet.lf_research_queue is None, planet.lf_research_queue
    assert planned["build_idle"] is True
    assert planned["research_idle"] is True
    assert lf_building_level(planet, 14102) == 8
    assert lf_tech_level(planet, 14201) == 2

    from backend.bot.game.account.lifeforms import apply_lf_buildings_scan, apply_lf_research_scan

    apply_lf_buildings_scan(
        planet,
        {
            "race": "kaelesh",
            "buildings": {"14101": 10, "14102": 7},
            "queue": [],
        },
        now=now,
    )
    apply_lf_research_scan(planet, {"queue": []}, now=now)
    assert planet.lf_building_queue is None
    assert planet.lf_research_queue is None

    html = """
    <div id="lfbuildings"><div id="technologies">
      <li class="technology" data-technology="14102" data-status="on">
        <span class="level" data-value="7"></span>
      </li>
    </div></div>
    <div id="productionboxlfbuildingcomponent">
      <table class="construction active"><tr><td class="idle">Brak bieżących budów.</td></tr></table>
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
    assert data.get("queue") == []
    apply_lf_buildings_scan(planet, data, now=now)
    assert planet.lf_building_queue is None


def test_engine_alarm_before_lf_and_exit() -> None:
    begin_test_settings()
    from backend.bot.engine import _loop_until_stop
    from backend.bot.game.account.autobuild import tick_autobuild
    from backend.bot.game.fleet import alarm_fs as alarm_mod
    from backend.bot.game.lifeforms.click import tick_lf_build

    src = inspect.getsource(_loop_until_stop)
    alarm_at = src.find("tick_alarm_fs")
    assert alarm_at >= 0
    assert alarm_at < src.find("tick_lf_scan")
    assert alarm_at < src.find("tick_autobuild")
    assert alarm_at < src.find("tick_expeditions")
    assert alarm_at < src.find("tick_dispatch")
    assert src.find("tick_lf_build") > src.find("tick_dispatch")
    assert src.find("tick_lf_build") > src.find("tick_lf_discovery")

    old_auto = bool(getattr(settings, "autobuild_enabled", False))
    old_lf = bool(getattr(settings, "lf_build_enabled", False))
    old_alarm = bool(getattr(settings, "alarm_fs_enabled", True))
    old_ids = set(alarm_mod._attacked_ids)
    try:
        settings.autobuild_enabled = True
        settings.lf_build_enabled = True
        settings.alarm_fs_enabled = True
        alarm_mod._attacked_ids.add("11")
        auto = tick_autobuild(None)
        lf = tick_lf_build(None)
        from backend.bot.game.account.lifeforms import tick_lf_scan

        scan = tick_lf_scan(None)
        assert auto.get("reason") == "alarm_fs", auto
        assert lf.get("reason") == "alarm_fs", lf
        assert scan.get("reason") == "alarm_fs", scan
    finally:
        settings.autobuild_enabled = old_auto
        settings.lf_build_enabled = old_lf
        settings.alarm_fs_enabled = old_alarm
        alarm_mod._attacked_ids.clear()
        alarm_mod._attacked_ids.update(old_ids)


def test_trim_keeps_lf_combined() -> None:
    begin_test_settings()
    lad = 25_000 * 1.5
    row = {
        "planet_id": "11",
        "name": "Test",
        "is_hub": False,
        "can_send": True,
        "skip_code": "",
        "priority": "sredni",
        "send_at": time.time(),
        "local_metal": 0,
        "local_crystal": 0,
        "local_deuterium": 0,
        "orders": [
            {
                "item_id": 1,
                "to_level": 11,
                "metal": 20_000,
                "crystal": 0,
                "deuterium": 0,
                "seconds": 600,
                "role": "eco",
            },
            {
                "item_id": 1,
                "to_level": 12,
                "metal": 20_000,
                "crystal": 0,
                "deuterium": 0,
                "seconds": 600,
                "role": "eco",
            },
            {
                "item_id": 1,
                "to_level": 13,
                "metal": 20_000,
                "crystal": 0,
                "deuterium": 0,
                "seconds": 600,
                "role": "eco",
            },
        ],
        "metal": 68_000,
        "crystal": 3_000,
        "deuterium": 0,
        "purpose": "",
        "lf_combined": True,
        "lf_metal": 8_000,
        "lf_crystal": 3_000,
        "lf_deuterium": 0,
    }
    ships_pool = {"known": True, "dt": 1, "mt": 0, "lad_dt": int(lad), "lad_mt": 7500}
    ok = _trim_pack_to_ships(row, ships_pool)
    assert ok is True
    assert int(row["n"]) == 1, row
    # 1 kopalnia 20k + dopłata FŻ 8k/3k — część FŻ nie znika przy przycięciu.
    assert int(row["metal"]) == 28_000, row
    assert int(row["crystal"]) == 3_000, row
    assert row.get("lf_combined") is True


def test_expired_lf_queue_writes_level_on_account() -> None:
    begin_test_settings()
    now = 1_700_000_800.0
    planet = _planet(
        "kaelesh",
        {14101: 10, 14102: 7},
        lf_target_tier="tier2",
        lf_technologies={
            "1": {"slot": 1, "state": "selected", "tech_id": 14201, "level": 1, "race": "kaelesh"},
        },
    )
    planet.resources_at = now - 20
    planet.lf_building_queue = [
        {
            "id": 14102,
            "name": "Kondensator Antymaterii",
            "to": 8,
            "start": now - 100,
            "end": now - 90,
            "ready_at": now - 87,
            "paid": True,
        }
    ]
    planet.lf_research_queue = [
        {"id": 14201, "to": 2, "start": now - 50, "end": now - 40, "ready_at": now - 37, "paid": True}
    ]
    expire_lf_queues(planet, now=now)
    assert planet.lf_building_queue is None
    assert planet.lf_research_queue is None
    assert lf_building_level(planet, 14102) == 8
    assert lf_tech_level(planet, 14201) == 2

    planet.lf_buildings["14102"] = 7
    planet.lf_technologies["1"]["level"] = 1
    planet.lf_building_queue = [
        {
            "id": 14102,
            "to": 8,
            "start": now - 100,
            "end": now - 90,
            "ready_at": now - 87,
            "paid": True,
        }
    ]
    planet.lf_research_queue = [
        {"id": 14201, "to": 2, "start": now - 50, "end": now - 40, "ready_at": now - 37, "paid": True}
    ]
    planet.catch_up(now - 20, now)
    assert lf_building_level(planet, 14102) == 8
    assert lf_tech_level(planet, 14201) == 2
    assert planet.lf_building_queue is None
    assert planet.account.planet(planet.id) is planet


def test_axis_skips_lf_when_disabled() -> None:
    begin_test_settings()
    now = 1_700_000_900.0
    planet = _planet(
        "humans",
        {11101: 0, 11102: 0},
        lf_target_tier="start",
        metal=1100,
        crystal=450,
        deuterium=0,
        energy=50_000,
    )
    planet.buildings["1"] = 10
    planet.buildings["21"] = 2
    planet.buildings["14"] = 5
    planet.storage = {"metal": 1_000_000, "crystal": 1_000_000, "deuterium": 1_000_000}
    planet.hourly = {"metal": 3600, "crystal": 3600, "deuterium": 0}
    planet.resources_at = now
    eco = [_eco_mine(now, metal=20_000, crystal=10_000)]
    old_lf = bool(getattr(settings, "lf_build_enabled", False))
    try:
        settings.lf_build_enabled = True
        planet.lf_autobuild = True
        with_lf = simulate_planet_axis(planet, now, eco_orders=eco, include_lf=True)
        t_with = float(with_lf["buildings"][0]["start_at"])

        planet.lf_autobuild = False
        row_off = schedule_scheme(planet, {"name": "roi"}, now=now, include_lf=True)
        assert row_off.get("lf_buildings") == [], row_off
        assert row_off.get("include_lf") is False
        painted = plan_account(planet.account, trips=[], now=now)
        prow = (painted.get("planets") or {}).get(str(planet.id)) or {}
        assert prow.get("lf_buildings") == [], prow
        t_off = float((prow.get("buildings") or eco)[0]["start_at"])
        # Bez FŻ kopalnia nie czeka na krok, którego bot nie kliknie.
        assert t_off + 1.0 < t_with or t_off <= now + 1.0, (t_off, t_with)

        planet.lf_autobuild = True
        settings.lf_build_enabled = False
        row_global = schedule_scheme(planet, {"name": "roi"}, now=now, include_lf=True)
        assert row_global.get("lf_buildings") == [], row_global
        painted = plan_account(planet.account, trips=[], now=now)
        prow = (painted.get("planets") or {}).get(str(planet.id)) or {}
        assert prow.get("lf_buildings") == [], prow

        settings.lf_build_enabled = True
        planet.lf_target_tier = "off"
        row_tier = schedule_scheme(planet, {"name": "roi"}, now=now, include_lf=True)
        assert row_tier.get("lf_buildings") == [], row_tier
    finally:
        settings.lf_build_enabled = old_lf
        planet.lf_autobuild = True


def test_run_lf_visit_lfsettings_keeps_race() -> None:
    begin_test_settings()
    from unittest.mock import patch

    clear_lf_backoff()
    planet = _planet("humans", {11101: 0, 11102: 0}, lf_target_tier="start")
    planet.lf_autobuild = True
    planet.lf_population = 1200
    account = planet.account
    saved_buildings = dict(planet.lf_buildings)
    wiped = {"n": 0}

    class _Page:
        url = "https://s1-pl.ogame.gameforge.com/game/index.php?page=ingame&component=lfsettings&cp=11"

        def evaluate(self, _js, *_a, **_k):
            return True

    def _load():
        return account

    def _mutate(fn, save=True):
        del save
        wiped["n"] += 1
        return fn(account)

    old_lf = bool(getattr(settings, "lf_build_enabled", False))
    try:
        settings.lf_build_enabled = True
        with (
            patch("backend.bot.game.lifeforms.click.load_account", side_effect=_load),
            patch("backend.bot.game.lifeforms.click.human_delay", return_value=None),
            patch("backend.bot.game.lifeforms.click.go_to_lifeform_buildings", return_value=True),
            patch("backend.bot.game.expeditions.ui.switch_home_planet", return_value=None),
            patch("backend.bot.game.account.lifeforms.mutate_account", side_effect=_mutate),
        ):
            first = run_lf_visit(_Page(), planet)
            in_backoff = lf_queue_in_backoff(str(planet.id), "lf_building")
            clear_lf_backoff()
            second = run_lf_visit(_Page(), planet)
        assert first.get("reason") == "lf_nav_dom", first
        assert planet.lf_race == "humans"
        assert planet.lf_buildings == saved_buildings
        assert planet.lf_population == 1200
        assert wiped["n"] == 0
        assert in_backoff
        # Druga wizyta też nie kasuje rasy — to chwilowy błąd nawigacji/DOM.
        assert second.get("reason") == "lf_nav_dom", second
        assert planet.lf_race == "humans"
        assert wiped["n"] == 0
    finally:
        settings.lf_build_enabled = old_lf
        clear_lf_backoff()


def test_run_lf_visit_missing_buildings_keeps_race() -> None:
    begin_test_settings()
    from unittest.mock import patch

    clear_lf_backoff()
    planet = _planet("kaelesh", {14101: 40, 14102: 50}, lf_target_tier="start")
    planet.lf_autobuild = True
    planet.lf_population = 3_279_960
    account = planet.account
    saved_buildings = dict(planet.lf_buildings)

    class _Page:
        url = "https://s1-pl.ogame.gameforge.com/game/index.php?page=ingame&component=lfbuildings&cp=11"

        def evaluate(self, _js, *_a, **_k):
            return False

    def _load():
        return account

    old_lf = bool(getattr(settings, "lf_build_enabled", False))
    try:
        settings.lf_build_enabled = True
        with (
            patch("backend.bot.game.lifeforms.click.load_account", side_effect=_load),
            patch("backend.bot.game.lifeforms.click.human_delay", return_value=None),
            patch("backend.bot.game.lifeforms.click.go_to_lifeform_buildings", return_value=True),
            patch("backend.bot.game.expeditions.ui.switch_home_planet", return_value=None),
        ):
            out = run_lf_visit(_Page(), planet)
        assert out.get("reason") == "lf_nav_dom", out
        assert planet.lf_race == "kaelesh"
        assert planet.lf_buildings == saved_buildings
        assert planet.lf_population == 3_279_960
        assert lf_queue_in_backoff(str(planet.id), "lf_building")
    finally:
        settings.lf_build_enabled = old_lf
        clear_lf_backoff()


def test_housing_pop_unlocks_t2_on_axis() -> None:
    begin_test_settings()
    now = 1_700_001_000.0
    pop40 = population_capacity(11101, 40)
    planet = _planet(
        "humans",
        {11101: 40, 11102: 42, 11103: 5, 11104: 0},
        lf_target_tier="tier2",
        lf_caps_override=True,
        lf_target_housing=41,
        lf_target_lab=5,
        lf_target_t2=8,
        lf_population=pop40,
        metal=50_000_000,
        crystal=50_000_000,
        deuterium=50_000_000,
        energy=50_000,
    )
    planet.account.economy_speed = 10
    planet.buildings["14"] = 5
    planet.buildings["15"] = 1
    planet.buildings["21"] = 4
    planet.storage = {"metal": 100_000_000, "crystal": 100_000_000, "deuterium": 100_000_000}
    planet.hourly = {"metal": 10_000, "crystal": 10_000, "deuterium": 1_000}
    axis = simulate_planet_axis(planet, now, eco_orders=[], include_lf=True)
    lf_rows = list(axis.get("lf_buildings") or [])
    housing = [row for row in lf_rows if int(row.get("tech_id") or 0) == 11101]
    t2 = [row for row in lf_rows if int(row.get("tech_id") or 0) == 11104]
    assert housing, lf_rows
    # Po mieszkaniach populacja z wzoru przekracza 20M — T2 wchodzi na oś bez skanu.
    assert t2, lf_rows
    assert float(t2[0]["start_at"]) >= float(housing[0]["complete_at"]) - 1e-6


def test_fingerprint_changes_with_pop_and_goals() -> None:
    begin_test_settings()
    planet = _planet("humans", {11101: 10, 11102: 11}, lf_target_tier="start")
    before = _scheme_fingerprint(planet, 10, now=1_700_001_100.0)
    planet.lf_population = 123_456
    after_pop = _scheme_fingerprint(planet, 10, now=1_700_001_100.0)
    assert after_pop != before
    planet.lf_goals = [{"kind": "building", "slot": 1, "to": 20}]
    after_goals = _scheme_fingerprint(planet, 10, now=1_700_001_100.0)
    assert after_goals != after_pop


def test_lab_without_energy_stays_for_sats() -> None:
    begin_test_settings()
    planet = _planet(
        "humans",
        {11101: 21, 11102: 22, 11103: 0},
        lf_target_tier="start",
        energy=0,
    )
    step = next_lf_build(planet)
    assert step is not None, step
    assert int(step.get("tech_id") or 0) == 11103, step
    assert int(step.get("energy_needed") or step.get("energy") or 0) > 0, step
    planned = plan_lf_planet(planet)
    assert planned.get("build") is not None, planned
    assert int(planned["build"].get("tech_id") or 0) == 11103, planned
    assert _lf_energy_short(planet) is True


def test_dispatch_incoming_hold_and_deuterium_reserve() -> None:
    begin_test_settings()
    from backend.bot.game.account.model import Moon

    planet = _planet("humans", {11101: 0, 11102: 0}, metal=0, crystal=0, deuterium=0)
    planet.lf_autobuild = True
    old_lf = bool(getattr(settings, "lf_build_enabled", False))
    old_pct = int(getattr(settings, "lf_budget_pct", 20) or 20)
    old_res_d = int(getattr(settings, "dispatch_reserve_deuterium", 0) or 0)
    try:
        settings.lf_build_enabled = True
        settings.lf_budget_pct = 20
        planet.account.moons["hub"] = Moon(
            {"planet_id": "hub", "metal": 1_000_000, "crystal": 1_000_000, "deuterium": 100_000}
        )
        planet.account.active_hub_id = "hub"

        class _Hub:
            id = "hub"
            is_moon = True

        # incoming już w local_* — FŻ nie dokłada drugi raz tej samej kupki.
        row_in = {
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
            "local_metal": 10_000_000,
            "local_crystal": 10_000_000,
            "local_deuterium": 10_000_000,
            "cap_metal": 20_000_000,
            "cap_crystal": 20_000_000,
            "cap_deuterium": 20_000_000,
            "orders": [{"item_id": 1, "to_level": 10}],
        }
        apply_lf_dispatch(planet.account, row_in, planet, _Hub(), now=time.time())
        assert int(row_in["metal"]) == 1000, row_in
        assert row_in.get("lf_combined") is not True

        row_hold = dict(row_in)
        row_hold["local_metal"] = 0
        row_hold["local_crystal"] = 0
        row_hold["skip_code"] = "dolot_hold"
        row_hold["skip"] = "dolot_hold"
        row_hold["metal"] = 1000
        apply_lf_dispatch(planet.account, row_hold, planet, _Hub(), now=time.time())
        assert str(row_hold.get("skip_code") or "") == "dolot_hold"
        assert int(row_hold["metal"]) == 1000
        assert row_hold.get("pack_kind") == "build"

        # Labo 1 kosztuje 10k D. Zapas 80k z 100k → pula 20k, 20% = 4k — osobny lot nie wchodzi.
        lab = _planet(
            "humans",
            {11101: 21, 11102: 22, 11103: 0},
            lf_target_tier="start",
            metal=0,
            crystal=0,
            deuterium=0,
        )
        lab.lf_autobuild = True
        lab.account.moons["hub"] = Moon(
            {"planet_id": "hub", "metal": 1_000_000, "crystal": 1_000_000, "deuterium": 100_000}
        )
        settings.dispatch_reserve_deuterium = 80_000
        row_lf = {
            "planet_id": lab.id,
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
        apply_lf_dispatch(lab.account, row_lf, lab, _Hub(), now=time.time())
        assert row_lf.get("pack_kind") != "lf", row_lf
        settings.dispatch_reserve_deuterium = 0
        row_ok = dict(row_lf)
        apply_lf_dispatch(lab.account, row_ok, lab, _Hub(), now=time.time())
        assert row_ok.get("pack_kind") == "lf", row_ok
        assert int(row_ok.get("deuterium") or 0) > 0
    finally:
        settings.lf_build_enabled = old_lf
        settings.lf_budget_pct = old_pct
        settings.dispatch_reserve_deuterium = old_res_d


def test_trim_lf_combined_subtracts_local_once() -> None:
    begin_test_settings()
    row = {
        "planet_id": "11",
        "name": "Test",
        "is_hub": False,
        "can_send": True,
        "skip_code": "",
        "priority": "sredni",
        "send_at": time.time(),
        "local_metal": 15_000,
        "local_crystal": 0,
        "local_deuterium": 0,
        "orders": [
            {
                "item_id": 1,
                "to_level": 11,
                "metal": 20_000,
                "crystal": 0,
                "deuterium": 0,
                "seconds": 600,
                "role": "eco",
            },
            {
                "item_id": 1,
                "to_level": 12,
                "metal": 20_000,
                "crystal": 0,
                "deuterium": 0,
                "seconds": 600,
                "role": "eco",
            },
            {
                "item_id": 1,
                "to_level": 13,
                "metal": 20_000,
                "crystal": 0,
                "deuterium": 0,
                "seconds": 600,
                "role": "eco",
            },
        ],
        "metal": 53_000,
        "crystal": 3_000,
        "deuterium": 0,
        "purpose": "",
        "lf_combined": True,
        "lf_metal": 8_000,
        "lf_crystal": 3_000,
        "lf_deuterium": 0,
    }
    # 20k ładowności: 2 kopalnie + FŻ nie wchodzą, 1 kopalnia + FŻ tak.
    ships_pool = {"known": True, "dt": 1, "mt": 0, "lad_dt": 20_000, "lad_mt": 7500}
    ok = _trim_pack_to_ships(row, ships_pool)
    assert ok is True
    assert int(row["n"]) == 1, row
    # 1 kopalnia 20k + FŻ 8k − kupka 15k = 13k (kupka raz, nie dwa razy).
    assert int(row["metal"]) == 13_000, row
    assert int(row["crystal"]) == 3_000, row
    assert row.get("lf_combined") is True

    row_hi = dict(row)
    row_hi["orders"] = [
        {
            "item_id": 1,
            "to_level": 11,
            "metal": 20_000,
            "crystal": 0,
            "deuterium": 0,
            "seconds": 600,
            "role": "eco",
        },
        {
            "item_id": 1,
            "to_level": 12,
            "metal": 20_000,
            "crystal": 0,
            "deuterium": 0,
            "seconds": 600,
            "role": "eco",
        },
        {
            "item_id": 1,
            "to_level": 13,
            "metal": 20_000,
            "crystal": 0,
            "deuterium": 0,
            "seconds": 600,
            "role": "eco",
        },
    ]
    row_hi["local_metal"] = 25_000
    row_hi["metal"] = 43_000
    row_hi["crystal"] = 3_000
    ok_hi = _trim_pack_to_ships(row_hi, ships_pool)
    assert ok_hi is True
    assert int(row_hi["n"]) == 1, row_hi
    # Kupka 25k: brak = 20k + 8k − 25k = 3k, bez zawyżenia do 23k.
    assert int(row_hi["metal"]) == 3_000, row_hi


def test_housing_expire_raises_pop() -> None:
    begin_test_settings()
    now = 1_700_001_200.0
    pop40 = population_capacity(11101, 40)
    pop41 = population_capacity(11101, 41)
    assert pop40 < 20_000_000
    assert pop41 >= 20_000_000
    planet = _planet(
        "humans",
        {11101: 40, 11102: 42, 11103: 5, 11104: 0},
        lf_target_tier="tier2",
        lf_caps_override=True,
        lf_target_housing=41,
        lf_target_lab=5,
        lf_target_t2=8,
        lf_population=pop40,
        energy=50_000,
    )
    planet.lf_building_queue = [
        {
            "id": 11101,
            "name": "Sektor Mieszkaniowy",
            "to": 41,
            "start": now - 100,
            "end": now - 10,
            "ready_at": now - 7,
            "paid": True,
        }
    ]
    expire_lf_queues(planet, now=now)
    assert lf_building_level(planet, 11101) == 41
    assert int(planet.lf_population) >= pop41
    step = next_lf_build(planet)
    assert step is not None, step
    assert int(step.get("tech_id") or 0) == 11104, step
    assert step.get("why") == "t2"


def test_food_plus1_without_energy_stays_for_sats() -> None:
    begin_test_settings()
    planet = _planet(
        "humans",
        {11101: 21, 11102: 21, 11103: 0},
        lf_target_tier="start",
        energy=0,
    )
    step = next_lf_build(planet)
    assert step is not None, step
    assert int(step.get("tech_id") or 0) == 11102, step
    assert int(step.get("to_level") or 0) == 22, step
    assert int(step.get("energy_needed") or 0) > 0, step
    planned = plan_lf_planet(planet)
    assert planned.get("build") is not None, planned
    assert int(planned["build"].get("batch") or 0) == 1, planned["build"]
    assert int(planned["build"].get("energy_needed") or planned["build"].get("energy") or 0) > 0
    assert _lf_energy_short(planet) is True
    assert _covers_planet(planet, planned["build"]) is False


def test_tick_lf_scan_exits_on_alarm() -> None:
    begin_test_settings()
    from backend.bot.game.account.lifeforms import tick_lf_scan
    from backend.bot.game.fleet import alarm_fs as alarm_mod

    old_alarm = bool(getattr(settings, "alarm_fs_enabled", True))
    old_ids = set(alarm_mod._attacked_ids)
    try:
        settings.alarm_fs_enabled = True
        alarm_mod._attacked_ids.add("11")
        scan = tick_lf_scan(None)
        assert scan.get("reason") == "alarm_fs", scan
        assert scan.get("ok") is True
    finally:
        settings.alarm_fs_enabled = old_alarm
        alarm_mod._attacked_ids.clear()
        alarm_mod._attacked_ids.update(old_ids)


def test_covers_planet_respects_queue_reserve() -> None:
    begin_test_settings()
    planet = _planet("humans", {11101: 21, 11102: 21}, lf_target_tier="start", energy=50_000)
    planet.buildings["1"] = 10
    now = time.time()
    planet.build_queue = [
        {"id": 1, "to": 11, "paid": True, "start": now, "end": now + 3600},
        {"id": 1, "to": 12, "paid": False},
    ]
    step = plan_lf_planet(planet).get("build")
    assert step is not None, step
    frozen = planet.frozen_queue_cost()
    assert int(frozen.get("metal") or 0) > 0, frozen
    need_m = int(step.get("metal") or 0)
    planet.metal = need_m + int(frozen["metal"]) - 1
    planet.crystal = max(int(planet.crystal), int(step.get("crystal") or 0) + int(frozen["crystal"]))
    planet.deuterium = max(int(planet.deuterium), int(step.get("deuterium") or 0) + int(frozen["deuterium"]))
    assert int(planet.metal) >= need_m
    assert _covers_planet(planet, step) is False
    planet.build_queue = []
    planet.metal = need_m
    assert _covers_planet(planet, step) is True


def test_pick_planet_rotates() -> None:
    begin_test_settings()
    clear_lf_backoff()
    first = _planet("humans", {11101: 0, 11102: 0}, energy=50_000)
    first.lf_autobuild = True
    second = Planet(
        {
            "id": "22",
            "name": "Druga",
            "galaxy": 1,
            "system": 2,
            "position": 4,
            "buildings": {"14": 5, "15": 1},
            "resources": {
                "metal": 50_000_000,
                "crystal": 50_000_000,
                "deuterium": 50_000_000,
                "energy": 50_000,
            },
            "temperature_max": 20,
            "lf_race": "humans",
            "lf_buildings": {"11101": 0, "11102": 0},
            "lf_autobuild": True,
            "lf_target_housing": 50,
            "lf_target_lab": 5,
            "lf_target_t2": 7,
        },
        first.account,
    )
    first.account.planets[second.id] = second
    old_lf = bool(getattr(settings, "lf_build_enabled", False))
    try:
        settings.lf_build_enabled = True
        now = time.time()
        picked = _pick_planet(first.account, now=now)
        assert picked is not None
        note_lf_planet_served(str(picked.id))
        nxt = _pick_planet(first.account, now=now)
        assert nxt is not None
        assert str(nxt.id) != str(picked.id), (picked.id, nxt.id)
        note_lf_planet_served(str(nxt.id))
        again = _pick_planet(first.account, now=now)
        assert again is not None
        assert str(again.id) == str(picked.id)
    finally:
        settings.lf_build_enabled = old_lf
        clear_lf_backoff()


def main() -> None:
    test_food_ahead_of_housing_all_races()
    test_plus10_vs_plus1()
    test_research_plus5_vs_plus1()
    test_slot04_needs_population()
    test_lab_after_housing_food()
    test_lab_right_after_unlock()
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
    test_expired_lf_queue_clears_to_none()
    test_presets_all_tiers_all_races()
    test_lf_cheaper_delays_eco()
    test_tie_parallel_and_eco_priority()
    test_sats_for_lf_energy()
    test_axis_lf_no_duplicate_from_to()
    test_include_lf_false_skips_queue()
    test_engine_alarm_before_lf_and_exit()
    test_trim_keeps_lf_combined()
    test_expired_lf_queue_writes_level_on_account()
    test_axis_skips_lf_when_disabled()
    test_run_lf_visit_lfsettings_keeps_race()
    test_run_lf_visit_missing_buildings_keeps_race()
    test_housing_pop_unlocks_t2_on_axis()
    test_fingerprint_changes_with_pop_and_goals()
    test_lab_without_energy_stays_for_sats()
    test_dispatch_incoming_hold_and_deuterium_reserve()
    test_trim_lf_combined_subtracts_local_once()
    test_housing_expire_raises_pop()
    test_food_plus1_without_energy_stays_for_sats()
    test_tick_lf_scan_exits_on_alarm()
    test_covers_planet_respects_queue_reserve()
    test_pick_planet_rotates()
    print("OK: planer FŻ, presety tierów, wspólna oś min(t_eco, t_lf)")


if __name__ == "__main__":
    main()
