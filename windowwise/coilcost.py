"""Coil smoke trade-off calculator.

A mosquito coil adds a constant PM2.5 source term to the closed-room mass
balance that windowwise already uses for ventilation planning:

    dC/dt   = P * ACH * C_out + E / V - (ACH + k_dep) * C
    C_eq    = (P * ACH * C_out + E / V) / (ACH + k_dep)
    C(t+1)  = C_eq + (C(t) - C_eq) * exp(-(ACH + k_dep))

Emission rates come from Liu et al. (2003), Environmental Health
Perspectives 111(12):1454-1460 (doi:10.1289/ehp.6286): a conventional
coil releases 51 to 117 mg of PM2.5 per hour, which is roughly 75 to 137
cigarettes of smoke per coil. The WHO 24-hour PM2.5 guideline of
15 ug/m3 (WHO global air quality guidelines, 2021) is the reference
line. This module is pure Python: no network, no FastAPI.
"""

from __future__ import annotations

import math

from .model import Assumptions, HourEnv, Room

# Liu et al. (2003) conventional coil PM2.5 emission rates, mg per hour.
COIL_LOW_MG_H = 51.0
COIL_HIGH_MG_H = 117.0

# Cigarettes of smoke equivalent per coil (Liu et al. 2003).
CIGARETTES_LOW = 75
CIGARETTES_HIGH = 137

# WHO 24-hour PM2.5 guideline, ug/m3.
WHO_24H_PM25 = 15.0

DEFAULT_START_HOUR = 22
DEFAULT_BURN_HOURS = 8
DECAY_HOURS = 4

BASE_NOTES = [
    "Indoor values are modelled, not measured.",
    "Emission rates vary by brand. The range shows low and high cases.",
    "The bite index is relative only. It is not a disease risk forecast.",
    "This tool gives no medical advice.",
]

SOURCES = [
    {
        "name": "Liu et al. (2003), Environmental Health Perspectives 111(12):1454-1460",
        "url": "https://doi.org/10.1289/ehp.6286",
        "use": "Coil PM2.5 emission rates of 51 to 117 mg/h and 75 to 137 cigarettes per coil.",
    },
    {
        "name": "WHO global air quality guidelines (2021)",
        "url": "https://www.who.int/publications/i/item/9789240034228",
        "use": "24-hour PM2.5 guideline value of 15 ug/m3.",
    },
    {
        "name": "healthdirect mosquito bites",
        "url": "https://healthdirect.gov.au/mosquito-bites",
        "use": "Bite protection options and prevention advice.",
    },
]


def _clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))


def _assumptions(a: Assumptions | None) -> Assumptions:
    return (a if a is not None else Assumptions()).clamped()


def select_window(
    hours: list[HourEnv],
    start_hour: int = DEFAULT_START_HOUR,
    burn_hours: int = DEFAULT_BURN_HOURS,
) -> tuple[list[HourEnv], list[HourEnv]]:
    """Return (burn hours, decay hours) for the overnight window.

    Finds the first forecast hour whose hour_of_day matches start_hour and
    takes it plus the next burn_hours hours. If no hour matches, the first
    burn_hours hours are used. If the forecast is shorter, only the hours
    that exist are returned. Decay hours follow the burn when present.
    """

    hours = list(hours or [])
    if not hours:
        return [], []
    burn_hours = max(1, int(burn_hours))
    want = int(start_hour) % 24
    start_index = None
    for index, hour in enumerate(hours):
        if hour.hour_of_day % 24 == want:
            start_index = index
            break
    if start_index is None:
        start_index = 0
    burn = hours[start_index : start_index + burn_hours]
    decay = hours[start_index + burn_hours : start_index + burn_hours + DECAY_HOURS]
    return burn, decay


def bite_index(hour: HourEnv) -> int:
    """Relative mosquito bite activity for one forecast hour, 0 to 100.

    Uses temperature, humidity, wind and time of day. The index is relative
    only; it is not a disease risk forecast.
    """

    temp = hour.temperature
    if temp <= 12.0:
        temp_factor = 0.0
    elif temp < 24.0:
        temp_factor = (temp - 12.0) / 12.0
    elif temp <= 30.0:
        temp_factor = 1.0
    elif temp < 38.0:
        temp_factor = 1.0 - 0.7 * (temp - 30.0) / 8.0
    else:
        temp_factor = 0.3

    humidity_factor = 0.55 + 0.45 * _clamp((hour.humidity - 35.0) / 30.0, 0.0, 1.0)
    wind_factor = 1.0 - 0.75 * _clamp((hour.wind - 5.0) / 20.0, 0.0, 1.0)

    hour_of_day = hour.hour_of_day % 24
    time_factor = 1.0 if hour_of_day >= 18 or hour_of_day <= 5 else 0.55

    index = round(100.0 * temp_factor * humidity_factor * wind_factor * time_factor)
    return int(_clamp(index, 0.0, 100.0))


def bite_band(value: int) -> str:
    """Text label for a bite index value. Low 0-24, moderate 25-49, high 50-74, very high 75-100."""

    if value <= 24:
        return "Low"
    if value <= 49:
        return "Moderate"
    if value <= 74:
        return "High"
    return "Very high"


def apply_coil_hour(
    pm: float,
    hour: HourEnv,
    room: Room,
    a: Assumptions,
    emission_mg_h: float = 0.0,
) -> float:
    """Advance the closed-room PM2.5 balance by one hour with a coil source.

    pm is the current indoor PM2.5 in ug/m3. emission_mg_h is the coil
    emission rate in mg/h (0 once the coil has stopped burning).
    """

    a = _assumptions(a)
    loss = a.closed_ach + max(0.0, a.deposition_per_h)
    source = max(0.0, emission_mg_h) * 1000.0 / max(1.0, room.volume_m3)
    outdoor = max(0.0, hour.pm25)
    if loss > 1e-12:
        pm_eq = (a.penetration_closed * a.closed_ach * outdoor + source) / loss
    else:
        pm_eq = 0.0
    pm_next = pm_eq + (pm - pm_eq) * math.exp(-loss)
    return max(0.0, pm_next)


def coil_curve(
    room: Room,
    hours: list[HourEnv],
    burn_hours: int = DEFAULT_BURN_HOURS,
    decay_hours: int = DECAY_HOURS,
    a: Assumptions | None = None,
    emission_mg_h: float = 0.0,
    start_hour: int = DEFAULT_START_HOUR,
) -> list[dict]:
    """Modelled indoor PM2.5 curve for one emission case.

    Returns one point per hour: {"time", "pm25", "burning"}. The first
    burn_hours points are the burn window, then up to decay_hours decay
    points follow. Starts from Assumptions.initial_pm25.
    """

    a = _assumptions(a)
    burn_list, decay_list = select_window(hours, start_hour, burn_hours)
    curve: list[dict] = []
    pm = a.initial_pm25
    for hour in burn_list:
        pm = apply_coil_hour(pm, hour, room, a, emission_mg_h)
        curve.append({"time": hour.time, "pm25": round(pm, 1), "burning": True})
    for hour in decay_list[: max(0, int(decay_hours))]:
        pm = apply_coil_hour(pm, hour, room, a, 0.0)
        curve.append({"time": hour.time, "pm25": round(pm, 1), "burning": False})
    return curve


def _case_summary(curve: list[dict], initial_pm25: float) -> dict:
    burn_values = [point["pm25"] for point in curve if point["burning"]]
    all_values = [point["pm25"] for point in curve]
    return {
        "peak_pm25": round(max(all_values), 1) if all_values else initial_pm25,
        "mean_pm25_burn": round(sum(burn_values) / len(burn_values), 1) if burn_values else 0.0,
        "hours_over_who": sum(1 for value in all_values if value > WHO_24H_PM25),
        "end_pm25": curve[-1]["pm25"] if curve else initial_pm25,
        "curve": curve,
    }


def _alternatives(low_peak: float, high_peak: float) -> list[dict]:
    return [
        {
            "rank": 1,
            "id": "screens-fan",
            "name": "Window screens and a fan",
            "protection": "High",
            "added_peak_pm25": 0.0,
            "note": "Mesh screens keep mosquitoes out. A fan adds airflow without smoke.",
        },
        {
            "rank": 2,
            "id": "repellent",
            "name": "TGA-registered repellent",
            "protection": "High",
            "added_peak_pm25": 0.0,
            "note": "Use a TGA-registered product with DEET, picaridin or oil of lemon eucalyptus on exposed skin.",
        },
        {
            "rank": 3,
            "id": "outdoor-coil",
            "name": "Coil burned outdoors",
            "protection": "Medium",
            "added_peak_pm25": 0.0,
            "note": "Burn the coil outdoors and upwind. Smoke that drifts inside still adds PM2.5.",
        },
        {
            "rank": 4,
            "id": "indoor-coil",
            "name": "Coil burned indoors",
            "protection": "High",
            "added_peak_pm25": round(high_peak, 1),
            "added_peak_pm25_low": round(low_peak, 1),
            "note": "Highest bite protection here. It also gives the highest indoor PM2.5.",
        },
    ]


def _decision(room_name: str, low_peak: float, high_peak: float, has_curve: bool) -> str:
    if not has_curve:
        return (
            "No forecast hours for this window, so no coil cost is modelled. "
            "Screens and a fan protect bites with no coil smoke."
        )
    return (
        f"Skip the indoor coil. It would push {room_name} to about "
        f"{low_peak:,.0f} to {high_peak:,.0f} ug/m3. "
        "Screens and a fan protect bites with no coil smoke."
    )


def build_coilcost(
    room: Room,
    hours: list[HourEnv],
    a: Assumptions | None = None,
    start_hour: int = DEFAULT_START_HOUR,
    burn_hours: int = DEFAULT_BURN_HOURS,
) -> dict:
    """Full coil cost report for one room and one overnight window."""

    a = _assumptions(a)
    hours = list(hours or [])
    burn_list, decay_list = select_window(hours, start_hour, burn_hours)
    window_hours = burn_list + decay_list

    notes = list(BASE_NOTES)
    if not window_hours:
        notes.insert(0, "The forecast has no hours for this window, so no coil cost is modelled.")

    window = {
        "start_time": burn_list[0].time if burn_list else None,
        "start_hour": int(start_hour) % 24,
        "burn_hours": len(burn_list),
        "end_time": window_hours[-1].time if window_hours else None,
    }

    emission = {
        "low_mg_h": COIL_LOW_MG_H,
        "high_mg_h": COIL_HIGH_MG_H,
        "total_low_mg": round(COIL_LOW_MG_H * len(burn_list), 1),
        "total_high_mg": round(COIL_HIGH_MG_H * len(burn_list), 1),
        "cigarettes_low": CIGARETTES_LOW,
        "cigarettes_high": CIGARETTES_HIGH,
        "who_24h_target": WHO_24H_PM25,
    }

    low_curve = coil_curve(room, hours, burn_hours, DECAY_HOURS, a, COIL_LOW_MG_H, start_hour)
    high_curve = coil_curve(room, hours, burn_hours, DECAY_HOURS, a, COIL_HIGH_MG_H, start_hour)
    low_case = _case_summary(low_curve, a.initial_pm25)
    high_case = _case_summary(high_curve, a.initial_pm25)

    bite_rows = [
        {"time": hour.time, "index": bite_index(hour), "band": bite_band(bite_index(hour))}
        for hour in burn_list
    ]
    bite_values = [row["index"] for row in bite_rows]
    bite_index_block = {
        "mean": round(sum(bite_values) / len(bite_values), 1) if bite_values else 0.0,
        "max": max(bite_values) if bite_values else 0,
        "hourly": bite_rows,
    }

    return {
        "room": {"name": room.name, "volume_m3": room.volume_m3},
        "window": window,
        "emission": emission,
        "cases": {"low": low_case, "high": high_case},
        "bite_index": bite_index_block,
        "alternatives": _alternatives(low_case["peak_pm25"], high_case["peak_pm25"]),
        "decision": _decision(
            room.name, low_case["peak_pm25"], high_case["peak_pm25"], bool(low_curve or high_curve)
        ),
        "sources": [dict(source) for source in SOURCES],
        "notes": notes,
    }