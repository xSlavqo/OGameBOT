"""Etap 1 FŻ: wzory, model Account, parser data-technology."""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend.bot.core.state.settings import begin_test_settings

begin_test_settings()

from backend.bot.data.lifeforms import (
    BUILDINGS,
    TECHNOLOGIES,
    building_cost,
    building_energy,
    food_capacity,
    population_capacity,
    research_cost,
)
from backend.bot.game.account.lifeforms import (
    _DETECT_LF_NO_RACE_JS,
    _READ_LF_BUILDINGS_JS,
    _READ_LF_RESEARCH_JS,
    apply_lf_buildings_scan,
    apply_lf_no_race_scan,
    apply_lf_research_scan,
    scan_planet_lifeforms,
)
from backend.bot.game.account.model import Account, Moon, Planet


def test_catalog_counts() -> None:
    begin_test_settings()
    assert len(BUILDINGS) == 48
    assert len(TECHNOLOGIES) == 72


def test_kaelesh_population_and_food() -> None:
    begin_test_settings()
    assert population_capacity(14101, 34) == 5_710_980
    assert food_capacity(14102, 38) == 94_790
    # Wzór kosztowy dałby złą populację — pilnujemy właściwego wzoru.
    assert population_capacity(14101, 34) != 4_584_966


def test_costs_and_energy_all_races() -> None:
    begin_test_settings()
    # Ludzie: Sektor Mieszkaniowy 10, Farma Biosfery energia 1 i 10
    assert building_cost(11101, 1) == {"metal": 7, "crystal": 2, "deuterium": 0}
    assert building_cost(11101, 10) == {"metal": 361, "crystal": 103, "deuterium": 0}
    assert building_energy(11102, 1) == 8
    assert building_energy(11102, 10) == 97

    # Rock'talowie: Enklawa 1 / 10, Farma Kryształów energia, rabat 8,5% na Enklawę 58
    assert building_cost(12101, 1) == {"metal": 9, "crystal": 3, "deuterium": 0}
    rock10 = building_cost(12101, 10)
    assert rock10["metal"] == 464
    assert rock10["crystal"] == 154
    assert building_energy(12102, 1) == 10
    assert building_energy(12102, 10) == 134
    assert building_cost(12101, 58, reduction=0.085)["metal"] == 15_574_805

    # Mechy: Linia Produkcyjna 1, Fabryka Komórek Fuzyjnych energia
    assert building_cost(13101, 1) == {"metal": 6, "crystal": 2, "deuterium": 0}
    assert building_energy(13102, 1) == 8
    assert building_energy(13102, 10) == 97

    # Kaeleshowie: Refugium 1, Kondensator Antymaterii energia
    assert building_cost(14101, 1) == {"metal": 4, "crystal": 3, "deuterium": 0}
    assert building_energy(14102, 1) == 9
    assert building_energy(14102, 10) == 109

    # Badanie FŻ: ten sam wzór kosztu co budynek
    assert research_cost(11201, 1) == {"metal": 5000, "crystal": 2500, "deuterium": 500}
    assert research_cost(11201, 5) == {"metal": 71402, "crystal": 35701, "deuterium": 7140}


def test_energy_level_zero_and_no_energy() -> None:
    begin_test_settings()
    assert building_energy(11101, 0) == 0
    assert building_energy(11101, 5) == 0
    assert building_energy(11102, 0) == 0


def test_old_account_gets_lf_defaults() -> None:
    begin_test_settings()
    account = Account.from_dict(
        {
            "planets": {
                "11": {
                    "id": "11",
                    "name": "Test",
                    "galaxy": 1,
                    "system": 2,
                    "position": 3,
                    "buildings": {"1": 10},
                    "resources": {"metal": 1, "crystal": 2, "deuterium": 3, "energy": 4},
                }
            }
        }
    )
    planet = account.planet("11")
    assert planet is not None
    assert planet.lf_race is None
    assert planet.lf_population == 0
    assert planet.lf_food == 0
    assert planet.lf_buildings == {}
    assert planet.lf_building_queue == []
    assert planet.lf_technologies == {}
    assert planet.lf_research_queue == []
    assert planet.lf_scanned_at == 0.0
    assert planet.lf_autobuild is False
    assert planet.lf_target_housing == 50
    assert planet.lf_target_lab == 5
    assert planet.lf_target_t2 == 7
    assert planet.lf_target_tier == ""
    assert planet.lf_caps_override is False
    assert planet.lf_auto_research_target == 0
    assert planet.lf_goals == []
    dumped = planet.to_dict()
    assert dumped["lf_race"] is None
    assert dumped["lf_buildings"] == {}
    again = Planet(dumped, account)
    assert again.lf_race is None
    assert again.lf_scanned_at == 0.0


def test_account_roundtrip_keeps_lf_fields() -> None:
    begin_test_settings()
    account = Account.from_dict(
        {
            "planets": {
                "11": {
                    "id": "11",
                    "name": "Kael",
                    "lf_race": "kaelesh",
                    "lf_population": 5710980,
                    "lf_food": 94790,
                    "lf_buildings": {"14101": 34, "14102": 38},
                    "lf_building_queue": [
                        {"id": 14101, "name": "Refugium", "to": 35, "start": 10, "end": 20, "paid": True}
                    ],
                    "lf_technologies": {"2": {"tech_id": 13202, "level": 4}},
                    "lf_research_queue": [
                        {"id": 13202, "to": 5, "start": 11, "end": 22, "paid": True}
                    ],
                    "lf_scanned_at": 123.5,
                }
            }
        }
    )
    planet = account.planet("11")
    assert planet is not None
    assert planet.lf_race == "kaelesh"
    assert planet.lf_population == 5710980
    assert planet.lf_technologies["2"]["tech_id"] == 13202
    dumped = account.to_dict()
    loaded = Account.from_dict(dumped)
    again = loaded.planet("11")
    assert again is not None
    assert again.lf_food == 94790
    assert again.lf_buildings["14101"] == 34
    assert again.lf_research_queue[0]["id"] == 13202
    assert again.lf_scanned_at == 123.5
    rows = dumped["planets"]["11"]["lf_tech_rows"]
    assert rows[0]["name"] == "Napęd Plazmowy"


def test_apply_scan_reads_foreign_race_tech_by_id() -> None:
    begin_test_settings()
    account = Account()
    planet = Planet({"id": "11", "name": "004"}, account)
    apply_lf_buildings_scan(
        planet,
        {
            "race": "kaelesh",
            "population": 100,
            "food": 50,
            "buildings": {"14101": 34, "14102": 38},
            "queue": [{"id": 14101, "to": 35, "start": 1, "end": 9}],
        },
        now=50.0,
    )
    apply_lf_research_scan(
        planet,
        {
            "population": 5710980,
            "food": 94790,
            "technologies": {"13202": 3, "14201": 1},
            "queue": [],
        },
        now=51.0,
    )
    assert planet.lf_race == "kaelesh"
    # Kolejka end=9 przy now=50 już wygasła — poziom idzie na `to` z kolejki.
    assert planet.lf_buildings["14101"] == 35
    assert planet.lf_building_queue is None
    assert planet.lf_technologies["2"]["tech_id"] == 13202
    assert planet.lf_technologies["1"]["tech_id"] == 14201
    assert planet.lf_population == 5710980
    assert planet.lf_food == 94790
    assert planet.lf_scanned_at == 51.0


def test_apply_no_race_clears_lf_and_marks_scan() -> None:
    begin_test_settings()
    account = Account()
    planet = Planet(
        {
            "id": "22",
            "name": "002",
            "lf_race": "humans",
            "lf_buildings": {"11101": 12},
            "lf_building_queue": [{"id": 11101, "to": 13, "start": 1, "end": 9, "paid": True}],
            "lf_technologies": {"1": {"tech_id": 11201, "level": 2}},
            "lf_research_queue": [{"id": 11201, "to": 3, "start": 1, "end": 9, "paid": True}],
            "lf_scanned_at": 10.0,
        },
        account,
    )
    apply_lf_no_race_scan(planet, now=77.0)
    assert planet.lf_race is None
    assert planet.lf_buildings == {}
    assert planet.lf_building_queue is None
    assert planet.lf_technologies == {}
    assert planet.lf_research_queue is None
    assert planet.lf_scanned_at == 77.0
    dumped = planet.to_dict()
    assert dumped["lf_race"] is None
    assert dumped["lf_building_queue"] is None
    assert dumped["lf_research_queue"] is None
    assert dumped["lf_scanned_at"] == 77.0
    again = Planet(dumped, account)
    assert again.lf_race is None
    assert again.lf_building_queue is None
    assert again.lf_research_queue is None
    assert again.lf_scanned_at == 77.0


def _lf_scan_account() -> tuple[Account, Planet]:
    account = Account()
    planet = Planet(
        {
            "id": "22",
            "name": "002",
            "lf_race": "kaelesh",
            "lf_buildings": {"14101": 40, "14102": 50},
            "lf_technologies": {"1": {"tech_id": 14201, "level": 2}},
            "lf_population": 3279960,
            "lf_scanned_at": 10.0,
        },
        account,
    )
    account.planets[planet.id] = planet
    return account, planet


def test_scan_lfsettings_url_alone_does_not_wipe_race() -> None:
    begin_test_settings()
    from unittest.mock import patch

    account, planet = _lf_scan_account()

    class _Page:
        url = "https://s1-pl.ogame.gameforge.com/game/index.php?page=ingame&component=lfsettings&cp=22"

        def evaluate(self, _js, *_a, **_k):
            return False

    def _load():
        return account

    def _mutate(fn, save=True):
        del save
        return fn(account)

    with (
        patch("backend.bot.game.account.lifeforms.load_account", side_effect=_load),
        patch("backend.bot.game.account.lifeforms.mutate_account", side_effect=_mutate),
        patch("backend.bot.game.account.lifeforms.human_delay", return_value=None),
        patch("backend.bot.game.account.lifeforms.go_to_lifeform_buildings", return_value=True),
        patch("backend.bot.game.account.lifeforms.detect_lf_no_race", return_value=False),
        patch("backend.bot.game.account.lifeforms.detect_lf_buildings_view", return_value=False),
        patch("backend.bot.game.account.lifeforms._planet_id_from_page", return_value="22"),
        patch("backend.bot.game.expeditions.ui.switch_home_planet", return_value=None),
    ):
        out = scan_planet_lifeforms(_Page(), "22")
    assert out.get("reason") == "lfbuildings_view", out
    assert planet.lf_race == "kaelesh"
    assert planet.lf_buildings == {"14101": 40, "14102": 50}
    assert planet.lf_population == 3279960
    assert planet.lf_scanned_at == 10.0


def test_scan_wrong_cp_does_not_wipe_race() -> None:
    begin_test_settings()
    from unittest.mock import patch

    account, planet = _lf_scan_account()

    class _Page:
        url = "https://s1-pl.ogame.gameforge.com/game/index.php?page=ingame&component=lfsettings&cp=99"

        def evaluate(self, _js, *_a, **_k):
            return True

    def _load():
        return account

    def _mutate(fn, save=True):
        del save
        return fn(account)

    with (
        patch("backend.bot.game.account.lifeforms.load_account", side_effect=_load),
        patch("backend.bot.game.account.lifeforms.mutate_account", side_effect=_mutate),
        patch("backend.bot.game.account.lifeforms.human_delay", return_value=None),
        patch("backend.bot.game.account.lifeforms.detect_lf_no_race", return_value=True),
        patch("backend.bot.game.account.lifeforms._planet_id_from_page", return_value="99"),
        patch("backend.bot.game.expeditions.ui.switch_home_planet", return_value=None),
    ):
        out = scan_planet_lifeforms(_Page(), "22")
    assert out.get("reason") == "wrong_body", out
    assert planet.lf_race == "kaelesh"
    assert planet.lf_buildings["14101"] == 40
    assert planet.lf_scanned_at == 10.0


def test_scan_confirmed_no_race_on_correct_cp_clears() -> None:
    begin_test_settings()
    from unittest.mock import patch

    account, planet = _lf_scan_account()

    class _Page:
        url = "https://s1-pl.ogame.gameforge.com/game/index.php?page=ingame&component=lfsettings&cp=22"

        def evaluate(self, _js, *_a, **_k):
            return True

    def _load():
        return account

    def _mutate(fn, save=True):
        del save
        return fn(account)

    with (
        patch("backend.bot.game.account.lifeforms.load_account", side_effect=_load),
        patch("backend.bot.game.account.lifeforms.mutate_account", side_effect=_mutate),
        patch("backend.bot.game.account.lifeforms.human_delay", return_value=None),
        patch("backend.bot.game.account.lifeforms.detect_lf_no_race", return_value=True),
        patch("backend.bot.game.account.lifeforms._planet_id_from_page", return_value="22"),
        patch("backend.bot.game.expeditions.ui.switch_home_planet", return_value=None),
    ):
        out = scan_planet_lifeforms(_Page(), "22")
    assert out.get("reason") == "no_race", out
    assert out.get("ok") is True, out
    assert planet.lf_race is None
    assert planet.lf_buildings == {}
    assert planet.lf_technologies == {}
    assert planet.lf_scanned_at > 10.0


_BUILDINGS_HTML = """
<div id="lfbuildings">
  <div id="technologies">
    <ul class="icons">
      <li class="technology lifeformTech14101" data-technology="14101" data-status="on">
        <span class="level" data-value="34"></span>
      </li>
      <li class="technology lifeformTech14102" data-technology="14102" data-status="on">
        <span class="level" data-value="38"></span>
      </li>
    </ul>
  </div>
</div>
<span id="resources_food" data-raw="94790">94.790</span>
<div id="productionboxlfbuildingcomponent">
  <table class="construction active"><tr><td class="idle">Brak</td></tr></table>
</div>
"""

_RESEARCH_HTML = """
<div id="lfresearch">
  <div class="tier1Container">
    <div class="populationSubHeading"><span>Populacja: 5.710.980</span></div>
    <ul class="icons">
      <li class="technology lifeformTech14201" data-technology="14201" data-status="on">
        <span class="level" data-value="2"></span>
      </li>
      <li class="technology lifeformTech13202" data-technology="13202" data-status="on">
        <span class="level" data-value="3"></span>
      </li>
      <li class="technology" data-technology="" data-status=""></li>
    </ul>
  </div>
  <div class="tier2Container"></div>
  <div class="tier3Container"></div>
</div>
<span id="resources_food" data-raw="94790">94.790</span>
<div id="productionboxlfresearchcomponent">
  <table class="construction active"><tr><td class="idle">Brak</td></tr></table>
</div>
"""

_BUILDINGS_QUEUE_HTML = """
<div id="lfbuildings">
  <div id="technologies">
    <ul class="icons">
      <li class="technology lifeformTech11101" data-technology="11101" data-status="active"
          data-start="100" data-end="200">
        <span class="level" data-value="24"></span>
        <span class="targetlevel" data-value="25"></span>
      </li>
    </ul>
  </div>
</div>
<div id="productionboxlfbuildingcomponent">
  <table class="construction active">
    <tr>
      <td>
        <a onclick="cancelbuilding(11101, 17)" data-tooltip-title="Anuluj Sektor Mieszkaniowy poziomu 25">x</a>
        <span class="level">25</span>
        <time class="countdown" data-start="100" data-end="200"></time>
      </td>
    </tr>
  </table>
</div>
"""

_LFSETTINGS_NO_RACE_HTML = """
<div id="lfsettingscomponent">
  <div id="lfsettings">
    <div class="lfsettingsContentWrapper informationalContent">
      <p><span class="icon icon_warning"></span>Nie wybrano żadnej formy życia.</p>
    </div>
    <div class="lfsettingsContentWrapper">
      <div class="lfsettingsContent">
        <h3>Ludzie</h3>
        <a class="select-button selectLifeform ipiHintable" id="selectLifeform1">Wybierz</a>
      </div>
    </div>
    <div class="lfsettingsContentWrapper">
      <div class="lfsettingsContent">
        <h3>Rock'talowie</h3>
        <a class="select-button selectLifeform ipiHintable" id="selectLifeform2">Wybierz</a>
      </div>
    </div>
  </div>
</div>
<script>
  var loca = {"LOCA_LIFEFORM_NONE":"Brak formy życia"};
</script>
"""

_LFSETTINGS_HAS_RACE_HTML = """
<div id="lfsettingscomponent">
  <div id="lfsettings">
    <div class="lfsettingsContentWrapper informationalContent">
      <p>Po przesiedleniu formy życia na tę planetę, istnieje możliwość osiedlenia jednej z dotychczas znalezionych form życia.</p>
    </div>
    <div class="lfsettingsContent">
      <img class="lifeformSelectedIcon" src="x.png">
      <a class="select-button disabled" id="selectLifeform2">Wybierz</a>
    </div>
  </div>
</div>
"""


def test_parser_reads_data_technology_not_names() -> None:
    begin_test_settings()
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        page = browser.new_page()
        page.set_content(_BUILDINGS_HTML)
        buildings = page.evaluate(_READ_LF_BUILDINGS_JS)
        page.set_content(_RESEARCH_HTML)
        research = page.evaluate(_READ_LF_RESEARCH_JS)
        page.set_content(_BUILDINGS_QUEUE_HTML)
        queued = page.evaluate(_READ_LF_BUILDINGS_JS)
        browser.close()

    assert buildings is not None
    assert buildings["race"] == "kaelesh"
    assert buildings["buildings"]["14101"] == 34
    assert buildings["buildings"]["14102"] == 38
    assert buildings["food"] == 94790
    assert buildings["queue"] == []

    assert research is not None
    # Napęd Plazmowy Mechów na stronie Kaeleshów — bierzemy ID, nie nazwę rasy planety.
    assert research["technologies"]["13202"] == 3
    assert research["technologies"]["14201"] == 2
    assert research["slots"]["1"]["tech_id"] == 14201
    assert research["slots"]["1"]["race"] == "kaelesh"
    assert research["slots"]["2"]["tech_id"] == 13202
    assert research["slots"]["2"]["race"] == "mecha"
    assert research["slots"]["3"]["state"] == "empty"
    assert research["population"] == 5710980
    assert research["food"] == 94790

    assert queued is not None
    assert queued["race"] == "humans"
    assert queued["queue"][0]["id"] == 11101
    assert queued["queue"][0]["to"] == 25
    assert queued["queue"][0]["end"] == 200


def test_parser_detects_planet_without_lifeform() -> None:
    begin_test_settings()
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        page = browser.new_page()
        page.set_content(_LFSETTINGS_NO_RACE_HTML)
        no_race = page.evaluate(_DETECT_LF_NO_RACE_JS)
        buildings = page.evaluate(_READ_LF_BUILDINGS_JS)
        page.set_content(_LFSETTINGS_HAS_RACE_HTML)
        has_race = page.evaluate(_DETECT_LF_NO_RACE_JS)
        page.set_content(_BUILDINGS_HTML)
        on_buildings = page.evaluate(_DETECT_LF_NO_RACE_JS)
        browser.close()

    assert no_race is True
    assert buildings is None
    assert has_race is False
    assert on_buildings is False


# Prawdziwy fragment lfresearch z Dawn, planeta 004: Tier 1 mix Kaelesh+Mechy, Tier 2/3 locked.
_LFRESEARCH_DAWN_HTML = """
<div id="lfresearch">
<header data-anchor="technologyDetails" style="background: url('https://s285-pl.ogame.gameforge.com/headerCache/lfresearch/kaelesh.jpg');">
  <h2>Badania form życia - 004</h2>
  <div id="slot01" class="slot"><resource-icon class="artifact"></resource-icon>Zebrane artefakty: 3124 / 3600</div>
</header>
<div class="tier1Container">
  <div class="populationSubHeading"><span>Populacja: 5.710.980</span></div>
  <ul class="icons">
    <li class="technology lifeformTech14201" data-technology="14201" data-status="on">
      <span class="level" data-value="0"><span class="stockAmount">0</span></span>
    </li>
    <li class="technology lifeformTech13202" data-technology="13202" data-status="on">
      <span class="level" data-value="0"><span class="stockAmount">0</span></span>
    </li>
    <li class="technology lifeformTech14203" data-technology="14203" data-status="on">
      <span class="level" data-value="0"><span class="stockAmount">0</span></span>
    </li>
    <li class="technology lifeformTech14204" data-technology="14204" data-status="on">
      <span class="level" data-value="0"><span class="stockAmount">0</span></span>
    </li>
    <li class="technology lifeformTech14205" data-technology="14205" data-status="on">
      <span class="level" data-value="0"><span class="stockAmount">0</span></span>
    </li>
    <li class="technology lifeformTech13206" data-technology="13206" data-status="on">
      <span class="level" data-value="0"><span class="stockAmount">0</span></span>
    </li>
  </ul>
</div>
<div class="tier2Container">
  <div class="populationSubHeading"><span>Populacja: 0</span></div>
  <ul class="icons">
    <li class="technology tooltip"><span class="icon medium research-locked"></span></li>
    <li class="technology tooltip"><span class="icon medium research-locked"></span></li>
    <li class="technology tooltip"><span class="icon medium research-locked"></span></li>
    <li class="technology tooltip"><span class="icon medium research-locked"></span></li>
    <li class="technology tooltip"><span class="icon medium research-locked"></span></li>
    <li class="technology tooltip"><span class="icon medium research-locked"></span></li>
  </ul>
</div>
<div class="tier3Container">
  <div class="populationSubHeading"><span>Populacja: 0</span></div>
  <ul class="icons">
    <li class="technology tooltip"><span class="icon medium research-locked"></span></li>
    <li class="technology tooltip"><span class="icon medium research-locked"></span></li>
    <li class="technology tooltip"><span class="icon medium research-locked"></span></li>
    <li class="technology tooltip"><span class="icon medium research-locked"></span></li>
    <li class="technology tooltip"><span class="icon medium research-locked"></span></li>
    <li class="technology tooltip"><span class="icon medium research-locked"></span></li>
  </ul>
</div>
</div>
"""


def test_parser_reads_dawn_lfresearch_slots_and_artifacts() -> None:
    begin_test_settings()
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        page = browser.new_page()
        page.set_content(_LFRESEARCH_DAWN_HTML)
        research = page.evaluate(_READ_LF_RESEARCH_JS)
        browser.close()

    assert research is not None
    assert research["race"] == "kaelesh"
    assert research["population"] == 5710980
    assert research["tier_populations"] == {"1": 5710980, "2": 0, "3": 0}
    assert research["artifacts"] == 3124
    assert research["artifacts_cap"] == 3600

    slot1 = research["slots"]["1"]
    assert slot1["state"] == "selected"
    assert slot1["tech_id"] == 14201
    assert slot1["race"] == "kaelesh"
    assert slot1["level"] == 0
    assert slot1["status"] == "on"

    slot2 = research["slots"]["2"]
    assert slot2["state"] == "selected"
    assert slot2["tech_id"] == 13202
    assert slot2["race"] == "mecha"
    assert slot2["status"] == "on"

    slot6 = research["slots"]["6"]
    assert slot6["tech_id"] == 13206
    assert slot6["race"] == "mecha"

    for slot in range(7, 19):
        row = research["slots"][str(slot)]
        assert row["state"] == "locked"
        assert "tech_id" not in row

    account = Account()
    planet = Planet({"id": "33622593", "name": "004"}, account)
    account.planets[planet.id] = planet
    apply_lf_research_scan(planet, research, now=90.0)
    assert planet.lf_race == "kaelesh"
    assert planet.lf_population == 5710980
    assert planet.lf_tier_populations["1"] == 5710980
    assert planet.lf_technologies["2"]["tech_id"] == 13202
    assert planet.lf_technologies["2"]["race"] == "mecha"
    assert planet.lf_technologies["2"]["slot"] == 2
    assert planet.lf_technologies["7"]["state"] == "locked"
    assert planet.lf_technologies["18"]["state"] == "locked"
    assert account.lf_artifacts == 3124
    assert account.lf_artifacts_cap == 3600
    dumped = account.to_dict()
    assert dumped["lf_artifacts"] == 3124
    api_rows = dumped["planets"]["33622593"]["lf_tech_rows"]
    assert len(api_rows) == 6
    assert [row["tech_id"] for row in api_rows] == [14201, 13202, 14203, 14204, 14205, 13206]
    assert all(row["level"] == 0 for row in api_rows)
    assert all(row["state"] == "selected" for row in api_rows)
    assert api_rows[0]["tier"] == 1
    assert api_rows[1]["race"] == "mecha"
    assert api_rows[1]["name"] == "Napęd Plazmowy"
    loaded = Account.from_dict(dumped)
    again = loaded.planet("33622593")
    assert again is not None
    assert again.lf_technologies["2"]["race"] == "mecha"
    assert again.lf_technologies["2"]["level"] == 0
    assert again.lf_technologies["13"]["state"] == "locked"
    assert loaded.lf_artifacts_cap == 3600
    again_rows = loaded.to_dict()["planets"]["33622593"]["lf_tech_rows"]
    assert len(again_rows) == 6
    assert again_rows[5]["tech_id"] == 13206
    assert again_rows[5]["level"] == 0


def test_expire_writes_level_without_verify_flag() -> None:
    begin_test_settings()
    from backend.bot.game.lifeforms.planner import expire_lf_queues

    account = Account()
    planet = Planet(
        {
            "id": "11",
            "name": "Test",
            "lf_race": "humans",
            "lf_buildings": {"11101": 10, "11102": 11},
            "lf_building_queue": [
                {
                    "id": 11102,
                    "to": 12,
                    "start": 10,
                    "end": 20,
                    "ready_at": 23,
                    "paid": True,
                }
            ],
        },
        account,
    )
    expire_lf_queues(planet, now=30.0)
    assert planet.lf_buildings["11102"] == 12
    assert planet.lf_building_queue is None
    dumped = planet.to_dict()
    assert "lf_needs_verify" not in dumped


def test_tick_lf_scan_rules() -> None:
    """Skan FŻ: tylko przycisk albo nieznane dane przy włączonej budowie; nigdy księżyc."""
    begin_test_settings()
    import time
    from unittest.mock import patch

    from backend.bot.core.state.settings import settings
    from backend.bot.game.account import lifeforms as lf

    now = time.time()
    account = Account()
    scanned = Planet({"id": "11", "name": "A", "lf_scanned_at": now - 10 * 3600}, account)
    fresh = Planet({"id": "22", "name": "B", "lf_scanned_at": 0}, account)
    account.planets["11"] = scanned
    account.planets["22"] = fresh
    account.moons["99"] = Moon({"planet_id": "99", "parent_planet_id": "11", "name": "A"})

    class _Page:
        url = "https://s285-pl.ogame.gameforge.com/game/index.php?page=ingame&component=overview"

    seen: list[str] = []

    def _scan(_page, planet_id: str) -> dict:
        seen.append(str(planet_id))
        return {"ok": True, "reason": "scanned", "planet_id": str(planet_id)}

    old_lf = bool(getattr(settings, "lf_build_enabled", False))
    old_scan = bool(getattr(settings, "lf_scan_now", False))
    lf._retry_at = 0.0
    lf._pending_planet_id = ""
    try:
        with (
            patch.object(lf, "load_account", return_value=account),
            patch.object(lf, "find_game_page", return_value=_Page()),
            patch.object(lf, "scan_planet_lifeforms", side_effect=_scan),
            patch.object(lf, "_planet_id_from_page", return_value="99"),
            patch.object(lf, "_expo_busy", return_value=False),
            patch.object(lf, "_planets_need_onboard", return_value=False),
            patch.object(lf, "_other_scan_pending", return_value=False),
            patch("backend.bot.game.fleet.alarm_fs.alarm_fs_busy", return_value=False),
        ):
            assert lf.lf_planet_id("99") == "11"
            assert lf.lf_planet_id("11") == "11"
            assert lf.lf_planet_id("404") == ""
            settings.lf_build_enabled = False
            settings.lf_scan_now = False
            idle = lf.tick_lf_scan(None)
            assert idle.get("reason") == "idle", idle
            assert seen == []

            settings.lf_build_enabled = True
            unknown = lf.tick_lf_scan(None)
            assert unknown.get("ok") is True, unknown
            assert seen == ["22"], seen

            seen.clear()
            fresh.lf_scanned_at = now
            settings.lf_build_enabled = True
            settings.lf_scan_now = False
            still = lf.tick_lf_scan(None)
            assert still.get("reason") == "idle", still
            assert seen == []

            settings.lf_build_enabled = False
            settings.lf_scan_now = True
            lf._pending_planet_id = ""
            www = lf.tick_lf_scan(None)
            assert www.get("ok") is True, www
            assert seen == ["11"], seen
            assert settings.lf_scan_now is False
    finally:
        settings.lf_build_enabled = old_lf
        settings.lf_scan_now = old_scan
        lf._pending_planet_id = ""
        lf._retry_at = 0.0


def main() -> None:
    test_catalog_counts()
    test_kaelesh_population_and_food()
    test_costs_and_energy_all_races()
    test_energy_level_zero_and_no_energy()
    test_old_account_gets_lf_defaults()
    test_account_roundtrip_keeps_lf_fields()
    test_apply_scan_reads_foreign_race_tech_by_id()
    test_apply_no_race_clears_lf_and_marks_scan()
    test_scan_lfsettings_url_alone_does_not_wipe_race()
    test_scan_wrong_cp_does_not_wipe_race()
    test_scan_confirmed_no_race_on_correct_cp_clears()
    test_parser_reads_data_technology_not_names()
    test_parser_detects_planet_without_lifeform()
    test_parser_reads_dawn_lfresearch_slots_and_artifacts()
    test_expire_writes_level_without_verify_flag()
    test_tick_lf_scan_rules()
    print("OK: wzory FŻ, model Account, parser lfresearch, brak rasy")


if __name__ == "__main__":
    main()
