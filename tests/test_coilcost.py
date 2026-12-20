"""Coil cost tests. The upstream fetch is monkeypatched, so no network is used."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from windowwise import coilcost, sources
from windowwise.api import app
from windowwise.model import HourEnv, Room

client = TestClient(app)

ROOM = Room(name="Bedroom", volume_m3=40.0)


def hours(
    pm25: float = 14.0,
    count: int = 34,
    temperature: float = 22.0,
    humidity: float = 58.0,
    wind: float = 9.0,
    start: int = 22,
) -> list[HourEnv]:
    """Forecast hours starting at hour `start`, 34 by default so a 22:00
    burn of 8 hours plus 4 decay hours all exist."""

    return [
        HourEnv(
            time=f"2026-11-16T{(start + index) % 24:02d}:00",
            hour_of_day=(start + index) % 24,
            pm25=pm25,
            pm10=pm25 * 1.6,
            temperature=temperature,
            humidity=humidity,
            wind=wind,
        )
        for index in range(count)
    ]


@pytest.fixture(autouse=True)
def fake_forecast(monkeypatch):
    def fake_fetch(lat, lon, force=False):
        return sources.Forecast(
            lat=lat,
            lon=lon,
            timezone="Australia/Sydney",
            fetched_at="2026-11-16T05:30:00+00:00",
            hours=hours(),
            current={
                "time": "2026-11-16T22:00",
                "pm25": 14.0,
                "pm10": 22.0,
                "no2": 11.0,
                "ozone": 44.0,
                "europeanAqi": 24,
                "usAqi": 52,
                "grassPollen": None,
                "temperature": 22.0,
                "humidity": 58.0,
                "wind": 9.0,
                "precipitation": 0.0,
                "radiation": 0.0,
            },
            pollen_available=False,
        )

    monkeypatch.setattr(sources, "fetch", fake_fetch)


def test_curve_has_twelve_points():
    data = coilcost.build_coilcost(ROOM, hours())
    for case in ("low", "high"):
        curve = data["cases"][case]["curve"]
        assert len(curve) == 12
        assert sum(1 for point in curve if point["burning"]) == 8
        assert all(point["pm25"] >= 0 for point in curve)


def test_high_peak_exceeds_low_peak_exceeds_initial():
    data = coilcost.build_coilcost(ROOM, hours())
    low_peak = data["cases"]["low"]["peak_pm25"]
    high_peak = data["cases"]["high"]["peak_pm25"]
    assert high_peak > low_peak > 8.0


def test_emission_constants():
    emission = coilcost.build_coilcost(ROOM, hours())["emission"]
    assert emission["low_mg_h"] == 51.0
    assert emission["high_mg_h"] == 117.0
    assert emission["cigarettes_low"] == 75
    assert emission["cigarettes_high"] == 137
    assert emission["who_24h_target"] == 15.0
    assert emission["total_low_mg"] == pytest.approx(408.0)
    assert emission["total_high_mg"] == pytest.approx(936.0)


def test_case_keys():
    case = coilcost.build_coilcost(ROOM, hours())["cases"]["high"]
    for key in ("peak_pm25", "mean_pm25_burn", "hours_over_who", "end_pm25", "curve"):
        assert key in case
    assert case["mean_pm25_burn"] > 0
    assert case["hours_over_who"] == 12
    assert case["end_pm25"] < case["peak_pm25"]


def test_window_start_hour_22():
    data = coilcost.build_coilcost(ROOM, hours(), start_hour=22, burn_hours=8)
    window = data["window"]
    assert window["start_time"].endswith("22:00")
    assert window["burn_hours"] == 8
    assert window["end_time"].endswith("09:00")
    curve = data["cases"]["low"]["curve"]
    assert curve[0]["time"].endswith("22:00") and curve[0]["burning"]
    assert curve[7]["time"].endswith("05:00") and curve[7]["burning"]
    assert curve[8]["time"].endswith("06:00") and not curve[8]["burning"]
    assert curve[11]["time"].endswith("09:00") and not curve[11]["burning"]


def test_window_falls_back_to_first_hours():
    # Hours 10:00 to 21:00. No hour matches start_hour 22.
    data = coilcost.build_coilcost(ROOM, hours(start=10, count=12), start_hour=22)
    assert data["window"]["start_time"].endswith("10:00")
    assert data["window"]["burn_hours"] == 8
    assert len(data["cases"]["high"]["curve"]) == 12


def test_short_forecast_uses_what_exists():
    data = coilcost.build_coilcost(ROOM, hours(count=5))
    assert data["window"]["burn_hours"] == 5
    assert len(data["cases"]["low"]["curve"]) == 5


def test_empty_hours_do_not_crash():
    data = coilcost.build_coilcost(ROOM, [])
    assert data["cases"]["low"]["curve"] == []
    assert data["cases"]["high"]["curve"] == []
    assert data["window"]["start_time"] is None
    assert any("no hours" in note for note in data["notes"])


def test_bite_index_bounds_and_factors():
    base = HourEnv(
        time="2026-11-16T22:00",
        hour_of_day=22,
        pm25=10.0,
        temperature=21.0,
        humidity=60.0,
        wind=9.0,
    )
    base_index = coilcost.bite_index(base)
    assert 0 <= base_index <= 100

    windy = HourEnv(time=base.time, hour_of_day=22, pm25=10.0, temperature=21.0, humidity=60.0, wind=25.0)
    assert coilcost.bite_index(windy) < base_index

    cold = HourEnv(time=base.time, hour_of_day=22, pm25=10.0, temperature=8.0, humidity=60.0, wind=9.0)
    assert coilcost.bite_index(cold) == 0

    dry = HourEnv(time=base.time, hour_of_day=22, pm25=10.0, temperature=21.0, humidity=35.0, wind=9.0)
    assert coilcost.bite_index(dry) < base_index

    daylight = HourEnv(
        time="2026-11-16T12:00", hour_of_day=12, pm25=10.0, temperature=21.0, humidity=60.0, wind=9.0
    )
    assert coilcost.bite_index(daylight) < base_index


def test_bite_band_text():
    assert coilcost.bite_band(10) == "Low"
    assert coilcost.bite_band(24) == "Low"
    assert coilcost.bite_band(30) == "Moderate"
    assert coilcost.bite_band(60) == "High"
    assert coilcost.bite_band(90) == "Very high"


def test_bite_rows_carry_band():
    data = coilcost.build_coilcost(ROOM, hours())
    rows = data["bite_index"]["hourly"]
    assert len(rows) == 8
    assert all(set(row) == {"time", "index", "band"} for row in rows)
    assert all(0 <= row["index"] <= 100 for row in rows)
    assert all(row["band"] == coilcost.bite_band(row["index"]) for row in rows)
    assert data["bite_index"]["max"] >= data["bite_index"]["mean"] > 0


def test_alternatives_ranked_indoor_coil_last():
    data = coilcost.build_coilcost(ROOM, hours())
    alternatives = data["alternatives"]
    assert [option["rank"] for option in alternatives] == [1, 2, 3, 4]
    assert alternatives[-1]["id"] == "indoor-coil"
    for option in alternatives:
        assert option["name"]
        assert option["protection"]
        assert option["note"]
    assert alternatives[-1]["added_peak_pm25"] >= alternatives[0]["added_peak_pm25"]


def test_select_window_unit():
    burn, decay = coilcost.select_window(hours(), 22, 8)
    assert len(burn) == 8
    assert len(decay) == 4
    empty_burn, empty_decay = coilcost.select_window([], 22, 8)
    assert empty_burn == []
    assert empty_decay == []


def test_post_coilcost_2126():
    response = client.post(
        "/api/coilcost",
        json={
            "postcode": "2126",
            "room": {"name": "Bedroom", "volume_m3": 40},
            "start_hour": 22,
            "burn_hours": 8,
        },
    )
    assert response.status_code == 200
    data = response.json()
    assert data["demo"] is False
    assert data["location"]["postcode"] == "2126"
    assert data["room"] == {"name": "Bedroom", "volume_m3": 40.0}
    assert len(data["cases"]["low"]["curve"]) == 12
    assert len(data["cases"]["high"]["curve"]) == 12
    assert "Skip the indoor coil" in data["decision"]
    assert any("Liu" in source["name"] for source in data["sources"])


def test_get_coilcost_defaults():
    response = client.get("/api/coilcost")
    assert response.status_code == 200
    data = response.json()
    assert data["location"]["postcode"] == "2126"
    assert data["room"]["name"] == "Bedroom"
    assert data["room"]["volume_m3"] == 40.0
    assert data["window"]["start_hour"] == 22
    assert data["window"]["burn_hours"] == 8
    assert data["emission"]["who_24h_target"] == 15.0


def test_get_coilcost_demo_smoke():
    response = client.get("/api/coilcost", params={"demo": "smoke"})
    assert response.status_code == 200
    data = response.json()
    assert data["demo"] is True
    assert any("DEMO DATA" in note for note in data["notes"])


def test_unknown_postcode_is_404():
    response = client.post("/api/coilcost", json={"postcode": "9999"})
    assert response.status_code == 404
    assert "not in the built-in table" in response.json()["detail"]


def test_missing_place_is_422():
    response = client.post("/api/coilcost", json={})
    assert response.status_code == 422


def test_upstream_failure_is_502(monkeypatch):
    def failing_fetch(lat, lon, force=False):
        raise sources.UpstreamError("Open-Meteo is unreachable.")

    monkeypatch.setattr(sources, "fetch", failing_fetch)
    response = client.post("/api/coilcost", json={"postcode": "2126"})
    assert response.status_code == 502
    assert "Open-Meteo is unreachable" in response.json()["detail"]


def test_empty_forecast_is_502(monkeypatch):
    def empty_fetch(lat, lon, force=False):
        return sources.Forecast(
            lat=lat,
            lon=lon,
            timezone="Australia/Sydney",
            fetched_at="2026-11-16T05:30:00+00:00",
            hours=[],
            current={},
            pollen_available=False,
        )

    monkeypatch.setattr(sources, "fetch", empty_fetch)
    response = client.get("/api/coilcost")
    assert response.status_code == 502
    assert "no hours" in response.json()["detail"]