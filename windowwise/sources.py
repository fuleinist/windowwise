"""Open-Meteo client. Two free APIs, no key, one merged forecast.

Air quality API  : PM2.5, PM10, NO2, O3, AQI and grass pollen.
Weather API      : temperature, humidity, wind, rain and radiation.

Both endpoints answer with an hourly array on the same local clock.
The client merges them on the timestamp string and slices from "now".
"""

from __future__ import annotations

import json
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any

from . import db
from .model import HourEnv

AIR_URL = "https://air-quality-api.open-meteo.com/v1/air-quality"
WEATHER_URL = "https://api.open-meteo.com/v1/forecast"

AIR_FIELDS = "pm2_5,pm10,nitrogen_dioxide,ozone,european_aqi,us_aqi,grass_pollen"
WEATHER_FIELDS = (
    "temperature_2m,relative_humidity_2m,wind_speed_10m,"
    "precipitation,shortwave_radiation"
)

TIMEOUT = 15
HOURS_AHEAD = 30
CACHE_KEY_TTL = 1800

# A synthetic smoke episode. Used by --demo and by the tests.
# Morning is clean, smoke arrives after lunch, then clears overnight.
DEMO_PM25 = [
    6, 7, 7, 8, 9, 11,          # 00-05 overnight, clean
    8, 7, 6, 6, 7, 9,           # 06-11 morning, clean
    18, 35, 120, 145, 160, 150,  # 12-17 smoke front
    130, 95, 55, 30, 18, 12,     # 18-23 smoke clears
]
DEMO_TEMP = [
    15, 15, 14, 14, 13, 13,
    14, 16, 19, 22, 24, 26,
    27, 28, 28, 27, 25, 23,
    21, 19, 18, 17, 16, 16,
]


class UpstreamError(RuntimeError):
    """Raised when an upstream API cannot be reached or parsed."""


@dataclass
class Forecast:
    lat: float
    lon: float
    timezone: str
    fetched_at: str
    hours: list[HourEnv] = field(default_factory=list)
    current: dict[str, Any] = field(default_factory=dict)
    pollen_available: bool = False
    sources: list[str] = field(default_factory=lambda: [AIR_URL, WEATHER_URL])


def _get_json(url: str, params: dict[str, Any]) -> dict[str, Any]:
    query = urllib.parse.urlencode(params)
    request = urllib.request.Request(
        f"{url}?{query}",
        headers={"User-Agent": "windowwise/0.1 (+https://github.com/fuleinist/windowwise)"},
    )
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT) as response:
            return json.loads(response.read().decode("utf-8"))
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
        raise UpstreamError(f"Open-Meteo request failed: {exc}") from exc


def _num(value: Any, fallback: float = 0.0) -> float:
    try:
        if value is None:
            return fallback
        return float(value)
    except (TypeError, ValueError):
        return fallback


def demo_forecast(lat: float = -33.7333, lon: float = 151.05, kind: str = "smoke") -> Forecast:
    """Build a synthetic forecast. No network. Clearly labelled as demo data.

    Times are Sydney local, like the live API returns with timezone=auto.
    """

    now_local = datetime.now(tz=timezone.utc) + timedelta(hours=11)
    now_local = now_local.replace(minute=0, second=0, microsecond=0)
    hours: list[HourEnv] = []
    for index in range(HOURS_AHEAD):
        hour_of_day = (now_local.hour + index) % 24
        day = now_local + timedelta(hours=index)
        pm = float(DEMO_PM25[hour_of_day])
        if kind == "clean":
            pm = 6.0
        hours.append(
            HourEnv(
                time=f"{day.strftime('%Y-%m-%d')}T{hour_of_day:02d}:00",
                hour_of_day=hour_of_day,
                pm25=pm,
                pm10=round(pm * 1.7, 1),
                temperature=float(DEMO_TEMP[hour_of_day]),
                humidity=62.0,
                wind=11.0,
                precipitation=0.0,
            )
        )

    first = hours[0]
    return Forecast(
        lat=lat,
        lon=lon,
        timezone="Australia/Sydney",
        fetched_at=now_local.isoformat(),
        hours=hours,
        current={
            "time": first.time,
            "pm25": first.pm25,
            "pm10": first.pm10,
            "no2": 14.0,
            "ozone": 52.0,
            "europeanAqi": 31,
            "usAqi": 68,
            "grassPollen": None,
            "temperature": first.temperature,
            "humidity": first.humidity,
            "wind": first.wind,
            "precipitation": 0.0,
            "radiation": 0.0,
        },
        pollen_available=False,
    )


def fetch(lat: float, lon: float, force: bool = False) -> Forecast:
    """Fetch both APIs, merge the hourly rows and slice from now."""

    key = f"forecast:{lat:.3f}:{lon:.3f}"
    cached = None if force else db.get(key, CACHE_KEY_TTL)
    if cached:
        payload, stamp = cached
        stamp_iso = datetime.fromtimestamp(stamp, tz=timezone.utc).isoformat()
    else:
        air = _get_json(
            AIR_URL,
            {
                "latitude": f"{lat}",
                "longitude": f"{lon}",
                "hourly": AIR_FIELDS,
                "forecast_days": 3,
                "timezone": "auto",
            },
        )
        weather = _get_json(
            WEATHER_URL,
            {
                "latitude": f"{lat}",
                "longitude": f"{lon}",
                "hourly": WEATHER_FIELDS,
                "forecast_days": 3,
                "timezone": "auto",
            },
        )
        payload = {"air": air, "weather": weather}
        stamp = db.put(key, payload)
        stamp_iso = datetime.fromtimestamp(stamp, tz=timezone.utc).isoformat()

    air = payload.get("air") or {}
    weather = payload.get("weather") or {}

    if "hourly" not in air and "hourly" not in weather:
        raise UpstreamError("Open-Meteo returned no hourly data.")

    offset = int(_num(air.get("utc_offset_seconds", weather.get("utc_offset_seconds")), 0))
    timezone_name = air.get("timezone") or weather.get("timezone") or "UTC"

    air_hourly = air.get("hourly") or {}
    weather_hourly = weather.get("hourly") or {}

    times: list[str] = list(air_hourly.get("time") or weather_hourly.get("time") or [])
    if not times:
        raise UpstreamError("Open-Meteo hourly series is empty.")

    def series(hourly: dict[str, Any], name: str) -> list[Any]:
        values = hourly.get(name) or []
        return list(values) + [None] * (len(times) - len(values))

    pm25 = series(air_hourly, "pm2_5")
    pm10 = series(air_hourly, "pm10")
    no2 = series(air_hourly, "nitrogen_dioxide")
    ozone = series(air_hourly, "ozone")
    eu_aqi = series(air_hourly, "european_aqi")
    us_aqi = series(air_hourly, "us_aqi")
    pollen = series(air_hourly, "grass_pollen")

    temp = series(weather_hourly, "temperature_2m")
    humidity = series(weather_hourly, "relative_humidity_2m")
    wind = series(weather_hourly, "wind_speed_10m")
    rain = series(weather_hourly, "precipitation")
    radiation = series(weather_hourly, "shortwave_radiation")

    now_local = datetime.now(tz=timezone.utc) + timedelta(seconds=offset)
    now_local = now_local.replace(minute=0, second=0, microsecond=0)
    stamp_str = now_local.strftime("%Y-%m-%dT%H:00")

    start = 0
    for index, value in enumerate(times):
        if str(value) >= stamp_str:
            start = index
            break
    else:
        start = max(0, len(times) - HOURS_AHEAD)

    hours: list[HourEnv] = []
    for index in range(start, min(len(times), start + HOURS_AHEAD)):
        row_time = str(times[index])
        hour_of_day = int(row_time[11:13]) if len(row_time) >= 13 else 0
        pm_value = _num(pm25[index], -1.0)
        if pm_value < 0:
            pm_value = _num(pm10[index], 0.0) / 2.0
        hours.append(
            HourEnv(
                time=row_time,
                hour_of_day=hour_of_day,
                pm25=round(pm_value, 1),
                pm10=round(_num(pm10[index]), 1),
                temperature=round(_num(temp[index], 18.0), 1),
                humidity=round(_num(humidity[index], 60.0), 1),
                wind=round(_num(wind[index], 0.0), 1),
                precipitation=round(_num(rain[index], 0.0), 2),
            )
        )

    first = start
    current = {
        "time": str(times[first]),
        "pm25": round(_num(pm25[first]), 1),
        "pm10": round(_num(pm10[first]), 1),
        "no2": round(_num(no2[first]), 1),
        "ozone": round(_num(ozone[first]), 1),
        "europeanAqi": round(_num(eu_aqi[first]), 0),
        "usAqi": round(_num(us_aqi[first]), 0),
        "grassPollen": None if pollen[first] is None else round(_num(pollen[first]), 1),
        "temperature": round(_num(temp[first], 18.0), 1),
        "humidity": round(_num(humidity[first], 60.0), 1),
        "wind": round(_num(wind[first], 0.0), 1),
        "precipitation": round(_num(rain[first], 0.0), 2),
        "radiation": round(_num(radiation[first], 0.0), 0),
    }

    pollen_available = any(value is not None for value in pollen)

    return Forecast(
        lat=lat,
        lon=lon,
        timezone=timezone_name,
        fetched_at=stamp_iso,
        hours=hours,
        current=current,
        pollen_available=pollen_available,
    )