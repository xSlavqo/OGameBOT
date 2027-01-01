"""Okno lądowania zbiórki: czekanie z wylotem, twardy stop, następny cel FS."""

from __future__ import annotations

import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend.bot.core.state.settings import begin_test_settings

begin_test_settings()

from backend.bot.log.logger import begin_test_logs

TEST_LOG_DIR = begin_test_logs()

from backend.bot.core.state.settings import PROJECT_DIR, settings
from backend.bot.game.account import store
from backend.bot.game.fleet import fs_gather as gather
from backend.bot.game.fleet import fs_gather_send as send
from scripts.test_fs_gather import (
    EXPO,
    MOON_C,
    PARTNER,
    PLANET_C,
    _lead_flying,
    _seed_scans,
    _use_temp,
)

FLIGHT_10_S = 71 * 60  # 71 min jak w diagnozie 1.01.2027


def _ts(hour: int, minute: int, second: int = 0) -> float:
    return datetime(2027, 1, 1, hour, minute, second).timestamp()


def _fake_flight(origin, dest, ships, percent):
    del origin, dest, ships
    pct = max(10, int(percent or 10))
    seconds = int(FLIGHT_10_S * 10 / pct)
    return {"seconds": seconds, "deuterium": 1000, "distance": 4000}


def _fake_flight_long(origin, dest, ships, percent):
    """Zbiórka 5 h, skok FS 10 min — da się nie zdążyć nawet na następny cel."""
    del ships
    pct = max(10, int(percent or 10))
    pair = {tuple(origin), tuple(dest)}
    fs_pair = {(1, 10, 8), (1, 50, 8)}
    base = 600 if pair == fs_pair else 5 * 3600
    seconds = int(base * 10 / pct)
    return {"seconds": seconds, "deuterium": 1000, "distance": 4000}


def _assert_temp_logs() -> None:
    live_ui = Path(PROJECT_DIR) / "logs" / "ui.log"
    assert TEST_LOG_DIR.resolve() != live_ui.parent.resolve()
    assert "ogame-test-logs-" in str(TEST_LOG_DIR) or TEST_LOG_DIR.exists()
    # Test nie może wskazywać na żywy katalog logów.
    from backend.bot.log.logger import current_log_dir

    assert Path(current_log_dir()).resolve() != (Path(PROJECT_DIR) / "logs").resolve()


def test_diag_wait_until_window() -> None:
    """Lot 71 min, wiodący 21:56:03, teraz 20:25 → wylot ok. 20:42, lądowanie w oknie."""
    begin_test_settings()
    _assert_temp_logs()
    now = _ts(20, 25, 5)
    lead_eta = _ts(21, 56, 3)
    origin = (3, 100, 10)
    dest = (3, 100, 8)
    ships = {"203": 5880}
    real = gather._flight_info
    gather._flight_info = _fake_flight
    try:
        pick = gather.pick_speed_to_land_before(
            origin, dest, ships, now=now, lead_eta=lead_eta
        )
    finally:
        gather._flight_info = real
    assert pick is not None, "powinien zdążyć na 10%"
    assert int(pick["speed_percent"]) == 10, pick
    assert pick.get("wait") is True, pick
    depart = float(pick["depart_at"])
    land = float(pick["land_at"])
    expect_depart = _ts(20, 42, 3)
    assert abs(depart - expect_depart) < 90, (depart, expect_depart, datetime.fromtimestamp(depart))
    assert gather.land_in_lead_window(land, lead_eta), (land, lead_eta, pick)
    before = lead_eta - land
    assert 0 <= before <= gather.LAND_WINDOW_S + 0.5, before
    # Start teraz lądowałby ~19–20 min za wcześnie.
    land_now = now + FLIGHT_10_S
    assert lead_eta - land_now > gather.LAND_WINDOW_S, land_now
    reason = str(pick.get("wait_reason") or "")
    assert "za wcześnie" in reason, reason
    assert "10%" in reason, reason


def test_hard_stop_outside_window() -> None:
    begin_test_settings()
    now = _ts(20, 25, 5)
    lead_eta = _ts(21, 56, 3)
    real = gather._flight_info
    gather._flight_info = _fake_flight
    send._flight_info = _fake_flight
    try:
        check = send.check_gather_land_window(
            origin=(3, 100, 10),
            dest=(3, 100, 8),
            ships={"203": 5880},
            speed=10,
            now=now,
            lead_eta=lead_eta,
        )
    finally:
        gather._flight_info = real
        send._flight_info = real
    assert check.get("ok") is False, check
    land = float(check.get("land_at") or 0)
    assert land < float(check.get("window_lo") or 0), check
    src = (ROOT / "backend/bot/game/fleet/fs_gather_send.py").read_text(encoding="utf-8")
    assert "check_gather_land_window" in src
    assert "log_hard_stop" in src
    # Po czasie wylotu lądowanie mieści się w oknie.
    depart = _ts(20, 42, 3)
    gather._flight_info = _fake_flight
    send._flight_info = _fake_flight
    try:
        ok = send.check_gather_land_window(
            origin=(3, 100, 10),
            dest=(3, 100, 8),
            ships={"203": 5880},
            speed=10,
            now=depart,
            lead_eta=lead_eta,
        )
    finally:
        gather._flight_info = real
        send._flight_info = real
    assert ok.get("ok") is True, ok


def test_next_fs_target_also_waits() -> None:
    """Po 5e flota na następnym celu FS może lecieć, ale też czeka na okno."""
    begin_test_settings()
    _use_temp()
    send.reset_gather_send_memory()
    acc = store.load_account()
    _seed_scans(acc)

    def _put(live) -> bool:
        moon = live.moon(PARTNER)
        moon.ships = {"203": 40, "210": 5}
        moon.ships_at = __import__("time").time()
        moon.deuterium = 800_000
        return True

    store.mutate_account(_put, save=True)
    acc = store.load_account()
    now = _ts(20, 25, 5)
    lead_eta = _ts(21, 56, 3)
    lead = {
        "status": "flying",
        "dest_id": EXPO,
        "eta": lead_eta,
        "ships": {"202": 10, "203": 20, "210": 5},
        "fleet_id": "837987",
    }
    state = {"partner_id": PARTNER, "standing_id": EXPO, "fleet_id": "837987"}
    real = gather._flight_info
    gather._flight_info = _fake_flight
    send._flight_info = _fake_flight
    try:
        plan = gather.build_gather_plan(acc, lead, state, now=now)
        row = next((r for r in plan.get("rows") or [] if r.get("place_id") == PARTNER), None)
        assert row is not None, plan.get("rows")
        assert row.get("can_make_hop") is True, row
        legs = row.get("legs") or []
        assert legs, row
        assert str(legs[0].get("to_id") or legs[0].get("to")) == EXPO, legs[0]
        depart = float(legs[0].get("depart_at") or 0)
        assert depart > now + 60, (depart, now, legs[0])
        land = float(legs[0].get("land_at") or legs[0].get("arrive_at") or 0)
        assert gather.land_in_lead_window(land, lead_eta), (land, lead_eta)
        jobs = send.choose_ready_jobs(acc, plan, lead, state, now=now)
        partner_jobs = [j for j in jobs if j.get("from_id") == PARTNER]
        assert not partner_jobs, partner_jobs
        waits = plan.get("waits") or []
        texts = " ".join(str(w.get("text") or "") + " " + str(w.get("reason") or "") for w in waits)
        assert "czeka na wylot" in texts or float(row.get("depart_at") or 0) > now, (waits, row)
        # 5e: gdyby zdążyła i okno by pasowało, hop jest dozwolony (can_make).
        hop = send.wait_fs_reason(PARTNER, gather._lead_targets(acc, lead, state), can_make_hop=True, moon_name="005 (k)")
        assert hop == "", hop
    finally:
        gather._flight_info = real
        send._flight_info = real


def test_cannot_make_even_100() -> None:
    begin_test_settings()
    now = _ts(20, 25, 5)
    lead_eta = now + 60  # 100% przy 7,1 min nie zdąży
    real = gather._flight_info
    gather._flight_info = _fake_flight
    try:
        pick = gather.pick_speed_to_land_before(
            (3, 100, 10),
            (3, 100, 8),
            {"203": 40},
            now=now,
            lead_eta=lead_eta,
        )
    finally:
        gather._flight_info = real
    assert pick is None

    _use_temp()
    acc = store.load_account()
    _seed_scans(acc)

    def _put(live) -> bool:
        moon = live.moon(MOON_C)
        moon.ships = {"203": 18, "210": 3}
        moon.ships_at = __import__("time").time()
        return True

    store.mutate_account(_put, save=True)
    acc = store.load_account()
    lead = {
        "status": "flying",
        "dest_id": EXPO,
        "eta": now + 30,
        "ships": {"202": 10, "203": 20, "210": 5},
    }
    # next_eta też za krótkie przy 71 min na 10% / 7 min na 100%? next jest dalej.
    # Ustawiamy bardzo krótki lot w mocku już jest 71 min — 30 s do wiodącego = None.
    gather._flight_info = _fake_flight_long
    try:
        plan = gather.build_gather_plan(
            acc, lead, {"partner_id": PARTNER, "standing_id": PARTNER}, now=now
        )
    finally:
        gather._flight_info = real
    row = next((r for r in plan.get("rows") or [] if r.get("place_id") == MOON_C), None)
    assert row is not None, plan.get("rows")
    assert not (row.get("legs") or []), row
    assert row.get("can_make_hop") is False, row
    assert any("nie zdąży" in str(w) for w in (row.get("warnings") or [])), row


def test_live_files_untouched_marker() -> None:
    """Ścieżki testu nie wskazują na żywe runtime ani logs."""
    path = _use_temp()
    runtime_live = (ROOT / "runtime").resolve()
    assert runtime_live not in path.resolve().parents
    assert path.resolve().parent != runtime_live
    live_ui = (ROOT / "logs" / "ui.log").resolve()
    from backend.bot.log.logger import current_log_dir

    assert current_log_dir().resolve() != live_ui.parent
    settings.continuous_fs_enabled = True


def main() -> None:
    test_diag_wait_until_window()
    test_hard_stop_outside_window()
    test_next_fs_target_also_waits()
    test_cannot_make_even_100()
    test_live_files_untouched_marker()
    print("OK: okno zbiórki FS — czekanie, twardy stop, następny cel, niezdążenie")


if __name__ == "__main__":
    main()
