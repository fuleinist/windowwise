"""Model and planner tests. No network access."""

from __future__ import annotations

import time

import pytest

from windowwise import locations
from windowwise.model import (
    CLOSE,
    OPEN,
    PURGE,
    Assumptions,
    HourEnv,
    Room,
    apply_action,
    plan_room,
)


def series(pm25: float, hours: int = 24, temp: float = 24.0) -> list[HourEnv]:
    return [
        HourEnv(
            time=f"2026-11-16T{index:02d}:00",
            hour_of_day=index % 24,
            pm25=pm25,
            temperature=temp,
        )
        for index in range(hours)
    ]


def test_postcode_lookup():
    place = locations.lookup("2126")
    assert place.suburb == "Cherrybrook"
    assert place.state == "NSW"


def test_postcode_pads_short_input():
    assert locations.lookup("800").postcode == "0800"


def test_unknown_postcode_raises():
    with pytest.raises(locations.UnknownPostcode):
        locations.lookup("9999")


def test_search_finds_suburb():
    names = [row.suburb for row in locations.search("fitzroy")]
    assert "Fitzroy" in names


def test_co2_rises_when_closed_and_occupied():
    room = Room(volume_m3=40, people=2, occupied_from=0, occupied_to=23)
    a = Assumptions().clamped()
    pm, co2 = apply_action(5.0, 500.0, CLOSE, series(5.0)[0], 2, room, a)
    assert co2 > 900


def test_co2_falls_when_open():
    room = Room(volume_m3=40, people=0, occupied_from=0, occupied_to=23)
    a = Assumptions().clamped()
    _, co2 = apply_action(5.0, 2500.0, OPEN, series(5.0)[0], 0, room, a)
    assert co2 < 2500


def test_closed_room_holds_pm_below_outdoor():
    room = Room(volume_m3=40, people=0)
    a = Assumptions().clamped()
    pm, _ = apply_action(10.0, 500.0, CLOSE, series(120.0)[0], 0, room, a)
    assert pm < 60


def test_smoke_day_keeps_indoor_below_outdoor():
    room = Room(name="Bedroom", volume_m3=40, people=2, occupied_from=22, occupied_to=7)
    plan = plan_room(room, series(120.0), Assumptions().clamped())
    assert plan.peak_pm25 < 120
    assert plan.hours_over_pm_target >= 0
    assert len(plan.hours) == 24


def test_clean_air_with_high_co2_opens():
    room = Room(name="Office", volume_m3=30, people=2, occupied_from=0, occupied_to=23)
    a = Assumptions(initial_co2=1800.0).clamped()
    plan = plan_room(room, series(3.0, hours=6), a)
    assert plan.hours[0].action in (OPEN, PURGE)


def test_no_open_while_outdoor_is_filthy():
    room = Room(name="Living", volume_m3=60, people=2, occupied_from=0, occupied_to=23)
    a = Assumptions(initial_pm25=6.0).clamped()
    plan = plan_room(room, series(130.0), a)
    for hour in plan.hours:
        if hour.pm25_outdoor > 60 and hour.pm25_indoor < 25:
            assert hour.action != OPEN


def test_every_hour_has_action_and_reason():
    room = Room(volume_m3=45, people=2, occupied_from=8, occupied_to=18)
    plan = plan_room(room, series(18.0), Assumptions().clamped())
    assert len(plan.hours) == 24
    for hour in plan.hours:
        assert hour.action in (CLOSE, OPEN, PURGE)
        assert hour.reason.strip()
        assert hour.pm25_indoor >= 0
        assert hour.co2_indoor >= 400


def test_plan_is_fast():
    room = Room(volume_m3=50, people=2, occupied_from=7, occupied_to=23)
    start = time.perf_counter()
    plan_room(room, series(40.0), Assumptions().clamped())
    elapsed = time.perf_counter() - start
    assert elapsed < 2.0


def test_purge_trades_co2_for_cleaner_air():
    """A ten minute purge admits less smoke than an open window.

    It also removes less CO2, because the high air change lasts only part
    of the hour. Both facts are physical, so both are asserted.
    """

    room = Room(volume_m3=40, people=0)
    a = Assumptions().clamped()
    hour = series(90.0)[0]
    pm_open, co2_open = apply_action(60.0, 2000.0, OPEN, hour, 0, room, a)
    pm_purge, co2_purge = apply_action(60.0, 2000.0, PURGE, hour, 0, room, a)
    pm_close, co2_close = apply_action(60.0, 2000.0, CLOSE, hour, 0, room, a)

    assert pm_close < pm_purge < pm_open
    assert co2_open < co2_purge < co2_close


def test_assumptions_are_clamped():
    a = Assumptions(closed_ach=-5, pm25_target=9999, purge_minutes=500).clamped()
    assert a.closed_ach >= 0.05
    assert a.pm25_target <= 100
    assert a.purge_minutes <= 60


def test_room_occupancy_wraps_midnight():
    room = Room(people=2, occupied_from=22, occupied_to=7)
    assert room.occupancy(23) == 2
    assert room.occupancy(3) == 2
    assert room.occupancy(12) == 0