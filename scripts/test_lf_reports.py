"""Raporty odkryć FŻ (messagetype 61): parse, zapis, agregacja, dzień."""

from __future__ import annotations

import json
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend.bot.core.state.settings import begin_test_settings

begin_test_settings()

from backend.bot.game.expeditions import lf_reports
from backend.bot.game.expeditions import messages as expo_msg
from backend.bot.game.expeditions import reports as expo_reports
from backend.bot.game.expeditions.daily import build_daily_summary_text
from backend.bot.game.expeditions.lf_reports import (
    aggregate_lf_stats,
    daily_lf_line,
    parse_raw_item,
)
from backend.bot.game.expeditions.reports import aggregate_stats


class _Loc:
    def __init__(self, n: int = 1) -> None:
        self._n = n

    def count(self) -> int:
        return self._n

    @property
    def first(self) -> "_Loc":
        return self


class _FakePage:
    url = "https://s285-pl.ogame.gameforge.com/game/index.php?page=ingame&component=messages"

    def __init__(self, rows: list[dict]) -> None:
        self._rows = rows

    def wait_for_selector(self, *args, **kwargs) -> None:
        return None

    def locator(self, _sel: str) -> _Loc:
        return _Loc(1)

    def evaluate(self, _script: str) -> list[dict]:
        return list(self._rows)


def _use_temp_stores() -> Path:
    folder = Path(tempfile.mkdtemp(prefix="ogame-lf-reports-"))
    expo_path = folder / "expo_reports.json"
    lf_path = folder / "lf_discovery_reports.json"
    expo_path.write_text(json.dumps({"reports": []}, indent=2), encoding="utf-8")
    lf_path.write_text(json.dumps({"reports": []}, indent=2), encoding="utf-8")
    expo_reports.REPORTS_PATH = expo_path
    expo_reports._loaded = False
    expo_reports._reports.clear()
    expo_reports._by_id.clear()
    lf_reports.REPORTS_PATH = lf_path
    lf_reports._loaded = False
    lf_reports._reports.clear()
    lf_reports._by_id.clear()
    return folder


def _now() -> str:
    return str(int(time.time()))


def _lf_raw(msg_id: str, **extra) -> dict:
    row = {
        "msg_id": msg_id,
        "result": "",
        "resources_json": "",
        "ships_json": "",
        "navigation_json": "",
        "coords": extra.pop("coords", "3:99:4"),
        "timestamp": extra.pop("timestamp", _now()),
        "date": extra.pop("date", ""),
        "depletion": "0",
        "size": "0",
        "messagetype": "61",
        "discoverytype": extra.pop("discoverytype", ""),
        "artifactsfound": extra.pop("artifactsfound", ""),
        "artifactssize": extra.pop("artifactssize", ""),
        "lifeform": extra.pop("lifeform", ""),
        "lifeformdiscovered": extra.pop("lifeformdiscovered", ""),
        "lifeformgainedexperience": extra.pop("lifeformgainedexperience", ""),
        "lifeformalreadyowned": extra.pop("lifeformalreadyowned", ""),
    }
    row.update(extra)
    return row


def _expo_raw(msg_id: str) -> dict:
    return {
        "msg_id": msg_id,
        "result": "resources",
        "resources_json": '{"metal": 1000}',
        "ships_json": "",
        "navigation_json": "",
        "coords": "3:99:16",
        "timestamp": _now(),
        "date": "",
        "depletion": "0",
        "size": "0",
        "messagetype": "41",
        "discoverytype": "",
        "artifactsfound": "",
        "artifactssize": "",
        "lifeform": "",
        "lifeformdiscovered": "",
        "lifeformgainedexperience": "",
        "lifeformalreadyowned": "",
    }


def test_parse_four_variants() -> None:
    begin_test_settings()
    artifacts = parse_raw_item(
        _lf_raw(
            "lf-art",
            discoverytype="artifacts",
            artifactsfound="42",
            artifactssize="huge",
        )
    )
    assert artifacts is not None
    assert artifacts["result"] == "artifacts"
    assert artifacts["artifacts_found"] == 42
    assert artifacts["artifacts_size"] == "huge"

    xp = parse_raw_item(
        _lf_raw(
            "lf-xp",
            discoverytype="lifeform-xp",
            lifeform="1",
            lifeformdiscovered="Ludzie",
            lifeformgainedexperience="1500",
            lifeformalreadyowned="1",
        )
    )
    assert xp is not None
    assert xp["result"] == "lifeform_xp"
    assert xp["lifeform_name"] == "Ludzie"
    assert xp["xp_gained"] == 1500

    new_race = parse_raw_item(
        _lf_raw(
            "lf-new",
            discoverytype="",
            lifeform="2",
            lifeformdiscovered="Rock'talowie",
            lifeformgainedexperience="800",
            lifeformalreadyowned="0",
        )
    )
    assert new_race is not None
    assert new_race["result"] == "lifeform_xp"
    assert new_race["lifeform_name"] == "Rock'talowie"
    assert new_race["xp_gained"] == 800

    lost = parse_raw_item(_lf_raw("lf-lost", discoverytype="ship-lost"))
    assert lost is not None
    assert lost["result"] == "ship_lost"
    assert lost["ships_lost"] == 1

    empty = parse_raw_item(_lf_raw("lf-empty", discoverytype=""))
    assert empty is not None
    assert empty["result"] == "nothing"
    assert empty["artifacts_found"] == 0
    assert empty["xp_gained"] == 0
    assert empty["ships_lost"] == 0


def test_scan_splits_41_and_61() -> None:
    begin_test_settings()
    folder = _use_temp_stores()
    expo_msg.human_delay = lambda *a, **k: None
    page = _FakePage(
        [
            _expo_raw("ex-41"),
            _lf_raw(
                "lf-art",
                discoverytype="artifacts",
                artifactsfound="10",
                artifactssize="big",
            ),
            _lf_raw(
                "lf-xp",
                discoverytype="lifeform-xp",
                lifeformdiscovered="Mechy",
                lifeformgainedexperience="200",
            ),
            _lf_raw("lf-lost", discoverytype="ship-lost"),
            _lf_raw("lf-empty"),
        ]
    )
    added, added_lf = expo_msg.scan_expedition_reports(page)
    expo_ids = {str(r.get("msg_id")) for r in added}
    lf_ids = {str(r.get("msg_id")) for r in added_lf}
    assert expo_ids == {"ex-41"}, expo_ids
    assert lf_ids == {"lf-art", "lf-xp", "lf-lost", "lf-empty"}, lf_ids

    kept_expo = {str(r.get("msg_id")) for r in expo_reports.get_all_reports()}
    kept_lf = {str(r.get("msg_id")) for r in lf_reports.get_all_reports()}
    assert kept_expo == {"ex-41"}, kept_expo
    assert kept_lf == {"lf-art", "lf-xp", "lf-lost", "lf-empty"}, kept_lf
    assert "ex-41" not in kept_lf
    assert "lf-art" not in kept_expo

    disk_expo = json.loads((folder / "expo_reports.json").read_text(encoding="utf-8"))
    disk_lf = json.loads((folder / "lf_discovery_reports.json").read_text(encoding="utf-8"))
    assert {str(r.get("msg_id")) for r in disk_expo.get("reports") or []} == {"ex-41"}
    assert {str(r.get("msg_id")) for r in disk_lf.get("reports") or []} == {
        "lf-art",
        "lf-xp",
        "lf-lost",
        "lf-empty",
    }

    added2, added_lf2 = expo_msg.scan_expedition_reports(page)
    assert added2 == []
    assert added_lf2 == []


def test_aggregate_race_and_size() -> None:
    begin_test_settings()
    now = int(time.time())
    rows = [
        {
            "msg_id": "a1",
            "ts": now,
            "result": "artifacts",
            "artifacts_found": 10,
            "artifacts_size": "normal",
        },
        {
            "msg_id": "a2",
            "ts": now,
            "result": "artifacts",
            "artifacts_found": 25,
            "artifacts_size": "huge",
        },
        {
            "msg_id": "x1",
            "ts": now,
            "result": "lifeform_xp",
            "lifeform_name": "Ludzie",
            "xp_gained": 100,
        },
        {
            "msg_id": "x2",
            "ts": now,
            "result": "lifeform_xp",
            "lifeform_name": "Ludzie",
            "xp_gained": 50,
        },
        {
            "msg_id": "x3",
            "ts": now,
            "result": "lifeform_xp",
            "lifeform_name": "Kaeleshowie",
            "xp_gained": 70,
        },
        {
            "msg_id": "s1",
            "ts": now,
            "result": "ship_lost",
            "ships_lost": 1,
        },
        {
            "msg_id": "n1",
            "ts": now,
            "result": "nothing",
        },
        {
            "msg_id": "old",
            "ts": now - 10 * 24 * 3600,
            "result": "artifacts",
            "artifacts_found": 999,
            "artifacts_size": "big",
        },
    ]
    all_stats = aggregate_lf_stats(rows, period="all", now_ts=now)
    assert all_stats["total_runs"] == 8, all_stats
    assert all_stats["artifacts_total"] == 10 + 25 + 999
    assert all_stats["artifacts_by_size"]["normal"] == 10
    assert all_stats["artifacts_by_size"]["huge"] == 25
    assert all_stats["artifacts_by_size"]["big"] == 999
    assert all_stats["xp_total"] == 220
    assert all_stats["xp_by_race"]["Ludzie"]["xp"] == 150
    assert all_stats["xp_by_race"]["Ludzie"]["hits"] == 2
    assert all_stats["xp_by_race"]["Kaeleshowie"]["xp"] == 70
    assert all_stats["xp_by_race"]["Kaeleshowie"]["hits"] == 1
    assert all_stats["ships_lost"] == 1
    assert all_stats["by_result"]["nothing"] == 1
    assert all_stats["by_result"]["artifacts"] == 3

    today = aggregate_lf_stats(rows, period="today", now_ts=now)
    assert today["total_runs"] == 7, today
    assert today["artifacts_total"] == 35
    assert today["artifacts_by_size"]["big"] == 0

    week = aggregate_lf_stats(rows, period="week", now_ts=now)
    assert week["total_runs"] == 7, week

    expo_stats = aggregate_stats(
        [
            {
                "msg_id": "ex",
                "ts": now,
                "coords": "3:1:16",
                "result": "resources",
                "resources": {"metal": 5, "crystal": 0, "deuterium": 0},
            }
        ],
        period="all",
    )
    assert expo_stats["reports"] == 1


def test_daily_summary_includes_lf_section() -> None:
    begin_test_settings()
    expo = {
        "reports": 4,
        "resources": {"metal": 1000, "crystal": 0, "deuterium": 0},
        "dark_matter": 0,
        "ships": {},
        "by_result": {"resources": 4},
    }
    lf = {
        "total_runs": 6,
        "artifacts_total": 40,
        "artifacts_by_size": {"normal": 10, "big": 0, "huge": 30},
        "xp_total": 1500,
        "xp_by_race": {
            "Ludzie": {"xp": 800, "hits": 2},
            "Mechy": {"xp": 700, "hits": 1},
        },
        "ships_lost": 1,
        "by_result": {"artifacts": 2, "lifeform_xp": 3, "ship_lost": 1, "nothing": 0},
    }
    text = build_daily_summary_text(expo, lf, day_label="25.12")
    assert "Podsumowanie 25.12" in text
    assert "4 ekspedycji" in text
    assert "Odkrycia FŻ:" in text
    assert "6 lotów" in text
    assert "artefaktów" in text
    assert "Ludzie" in text
    assert "Mechy" in text
    assert "Pionier" in text

    line = daily_lf_line(lf)
    assert line.startswith("Odkrycia FŻ:")
    empty = build_daily_summary_text({"reports": 0}, {"total_runs": 0}, day_label="25.12")
    assert empty == ""
    only_lf = build_daily_summary_text({"reports": 0}, lf, day_label="25.12")
    assert "Odkrycia FŻ:" in only_lf


def main() -> None:
    test_parse_four_variants()
    test_scan_splits_41_and_61()
    test_aggregate_race_and_size()
    test_daily_summary_includes_lf_section()
    print("OK: raporty FŻ 61 — parse, brak mieszania z 41, agregacja, dzień")


if __name__ == "__main__":
    main()
