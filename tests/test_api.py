"""API tests. The upstream fetch is monkeypatched, so no network is used."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from windowwise import sources
from windowwise.api import app
from windowwise.model import HourEnv

client = TestClient(app)


def hours(pm25: float = 14.0, count: int = 30) -> list[HourEnv]:
    return [
        HourEnv(
            time=f"2026-11-16T{(index % 24):02d}:00",
            hour_of_day=index % 24,
            pm25=pm25,
            pm10=pm25 * 1.6,
            temperature=22.0,
            humidity=58.0,
            wind=9.0,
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
            hours=hours(14.0),
            current={
                "time": "2026-11-16T06:00",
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
                "radiation": 120.0,
            },
            pollen_available=False,
        )

    monkeypatch.setattr(sources, "fetch", fake_fetch)


def test_health():
    res = client.get("/api/health")
    assert res.status_code == 200
    assert res.json()["ok"] is True


def test_locations_search():
    res = client.get("/api/locations", params={"q": "cherry"})
    assert res.status_code == 200
    assert res.json()["locations"][0]["suburb"] == "Cherrybrook"


def test_plan_get_returns_three_rooms():
    res = client.get("/api/plan", params={"postcode": "2126"})
    assert res.status_code == 200
    data = res.json()
    assert data["location"]["suburb"] == "Cherrybrook"
    assert len(data["rooms"]) == 3
    for room in data["rooms"]:
        assert len(room["hours"]) == 24
        assert all(hour["reason"] for hour in room["hours"])
        assert room["advice"]


def test_plan_post_custom_room():
    res = client.post(
        "/api/plan",
        json={
            "postcode": "3000",
            "rooms": [
                {
                    "name": "Studio",
                    "volume_m3": 28,
                    "people": 1,
                    "occupied_from": 18,
                    "occupied_to": 8,
                }
            ],
        },
    )
    assert res.status_code == 200
    data = res.json()
    assert data["location"]["suburb"] == "Melbourne"
    assert len(data["rooms"]) == 1
    assert data["rooms"][0]["name"] == "Studio"


def test_unknown_postcode_is_404():
    res = client.get("/api/plan", params={"postcode": "9999"})
    assert res.status_code == 404
    assert "not in the built-in table" in res.json()["detail"]


def test_custom_point():
    res = client.post("/api/plan", json={"lat": -33.9, "lon": 151.1})
    assert res.status_code == 200
    assert res.json()["location"]["suburb"] == "Custom point"


def test_outdoor_endpoint():
    res = client.get("/api/outdoor", params={"postcode": "4000"})
    assert res.status_code == 200
    body = res.json()
    assert body["current"]["pm25"] == 14.0
    assert body["pollen_available"] is False


def test_index_page_served():
    res = client.get("/")
    assert res.status_code == 200
    assert "windowwise" in res.text


def test_demo_smoke_plan_closes_windows():
    """On the demo smoke afternoon, the planner must close the windows."""

    res = client.get("/api/plan", params={"postcode": "2126", "demo": "smoke"})
    assert res.status_code == 200
    data = res.json()
    assert data["demo"] is True
    assert any("DEMO DATA" in note for note in data["notes"])

    bedroom = data["rooms"][0]
    dirty = [h for h in bedroom["hours"] if h["pm25_outdoor"] > 90]
    assert dirty, "demo episode should contain dirty hours"
    assert all(h["action"] == "close" for h in dirty)
    assert bedroom["peak_pm25"] < 60


def test_demo_plan_airs_when_clean():
    res = client.get("/api/plan", params={"postcode": "2126", "demo": "clean"})
    data = res.json()
    assert data["best_window"] in ("All day", "Most of the day")
    assert data["rooms"][0]["peak_co2"] < 1200