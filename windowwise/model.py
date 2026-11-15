"""Indoor air model and hourly ventilation planner.

Two well-mixed single-zone balances drive every number in this module.

    CO2    dC/dt = G/V - ACH * (C - C_out)
    PM2.5  dC/dt = P * ACH * C_out - (ACH + k_dep) * C

Both are linear, so each step has a closed-form solution. No numerical
integration and no training data.

All indoor values are estimates. The caller must label them as modelled.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Iterable, Sequence

# Outdoor CO2 background. Well-mixed troposphere value for 2026.
OUTDOOR_CO2_PPM = 420.0

# Action names used by the planner and the API.
CLOSE = "close"
OPEN = "open"
PURGE = "purge"
ACTIONS: tuple[str, str, str] = (CLOSE, OPEN, PURGE)

# Cost weights. Tuned so one bad hour never buys a day of good hours.
SWITCH_COST = 60.0
COMFORT_COST = 40.0
PM_COST_WEIGHT = 2.0
CO2_COST_WEIGHT = 5.0

# Search width. 300 keeps a 24 hour plan under a few milliseconds.
BEAM_WIDTH = 300

# The plan covers one day. Extra forecast hours stay available for charts.
PLAN_HOURS = 24


@dataclass
class Assumptions:
    """Every tunable constant in one place.

    Defaults follow AS 1668.2 ventilation guidance and published indoor
    aerosol work. They are assumptions, not measurements.
    """

    closed_ach: float = 0.3
    open_ach: float = 4.0
    purge_ach: float = 12.0
    purge_minutes: int = 10
    penetration_closed: float = 0.7
    penetration_open: float = 1.0
    deposition_per_h: float = 0.2
    co2_target: float = 1000.0
    pm25_target: float = 25.0
    co2_per_person_m3h: float = 0.018
    initial_pm25: float = 8.0
    initial_co2: float = 600.0

    def clamped(self) -> "Assumptions":
        """Return a copy with values held inside safe bounds."""

        def num(value, low, high, fallback):
            try:
                value = float(value)
            except (TypeError, ValueError):
                return fallback
            if math.isnan(value) or math.isinf(value):
                return fallback
            return max(low, min(high, value))

        return Assumptions(
            closed_ach=num(self.closed_ach, 0.05, 3.0, 0.3),
            open_ach=num(self.open_ach, 0.5, 20.0, 4.0),
            purge_ach=num(self.purge_ach, 1.0, 40.0, 12.0),
            purge_minutes=int(num(self.purge_minutes, 2, 60, 10)),
            penetration_closed=num(self.penetration_closed, 0.1, 1.0, 0.7),
            penetration_open=num(self.penetration_open, 0.1, 1.0, 1.0),
            deposition_per_h=num(self.deposition_per_h, 0.0, 2.0, 0.2),
            co2_target=num(self.co2_target, 600, 3000, 1000),
            pm25_target=num(self.pm25_target, 5, 100, 25),
            co2_per_person_m3h=num(self.co2_per_person_m3h, 0.005, 0.05, 0.018),
            initial_pm25=num(self.initial_pm25, 0, 200, 8),
            initial_co2=num(self.initial_co2, 400, 3000, 600),
        )


@dataclass
class Room:
    """One room. Volume and occupancy decide the whole answer."""

    name: str = "Bedroom"
    volume_m3: float = 40.0
    people: int = 2
    occupied_from: int = 22
    occupied_to: int = 7

    def occupancy(self, hour_of_day: int) -> int:
        """Return the number of people in the room at this hour."""

        start = int(self.occupied_from) % 24
        end = int(self.occupied_to) % 24
        hour_of_day = int(hour_of_day) % 24
        if start == end:
            return max(0, int(self.people))
        if start < end:
            inside = start <= hour_of_day < end
        else:
            inside = hour_of_day >= start or hour_of_day < end
        return max(0, int(self.people)) if inside else 0


@dataclass
class HourEnv:
    """Outdoor conditions for one hour."""

    time: str
    hour_of_day: int
    pm25: float
    pm10: float = 0.0
    temperature: float = 20.0
    humidity: float = 60.0
    wind: float = 0.0
    precipitation: float = 0.0


@dataclass
class PlanHour:
    time: str
    hour_of_day: int
    action: str
    pm25_indoor: float
    co2_indoor: float
    pm25_outdoor: float
    temperature: float
    reason: str


@dataclass
class RoomPlan:
    room: str
    hours: list[PlanHour] = field(default_factory=list)
    cost: float = 0.0
    peak_pm25: float = 0.0
    peak_co2: float = 0.0
    hours_over_pm_target: int = 0
    hours_over_co2_target: int = 0
    advice: str = ""


def _step(
    pm: float,
    co2: float,
    hour: HourEnv,
    occupancy: int,
    room: Room,
    a: Assumptions,
    ach: float,
    penetration: float,
    dt_h: float,
) -> tuple[float, float]:
    """Advance both balances by dt hours with a closed-form update."""

    if dt_h <= 0:
        return pm, co2

    volume = max(1.0, float(room.volume_m3))
    ach = max(0.0, ach)

    # CO2 -------------------------------------------------------------
    generation = max(0, occupancy) * a.co2_per_person_m3h  # m3/h
    if ach <= 1e-9:
        co2_eq = OUTDOOR_CO2_PPM
        co2_next = co2 + generation * 1e6 / volume * dt_h
    else:
        co2_eq = OUTDOOR_CO2_PPM + generation * 1e6 / (ach * volume)
        co2_next = co2_eq + (co2 - co2_eq) * math.exp(-ach * dt_h)

    # PM2.5 -----------------------------------------------------------
    loss = ach + max(0.0, a.deposition_per_h)
    pm_eq = penetration * ach * max(0.0, hour.pm25) / loss if loss > 1e-9 else 0.0
    pm_next = pm_eq + (pm - pm_eq) * math.exp(-loss * dt_h)

    return max(0.0, pm_next), max(OUTDOOR_CO2_PPM, co2_next)


def apply_action(
    pm: float,
    co2: float,
    action: str,
    hour: HourEnv,
    occupancy: int,
    room: Room,
    a: Assumptions,
) -> tuple[float, float]:
    """Apply one hour of one action. Purge runs open first, then closed."""

    if action == PURGE:
        share = min(1.0, max(0.0, a.purge_minutes / 60.0))
        pm, co2 = _step(pm, co2, hour, occupancy, room, a, a.purge_ach, a.penetration_open, share)
        return _step(
            pm, co2, hour, occupancy, room, a, a.closed_ach, a.penetration_closed, 1.0 - share
        )
    if action == OPEN:
        return _step(pm, co2, hour, occupancy, room, a, a.open_ach, a.penetration_open, 1.0)
    return _step(pm, co2, hour, occupancy, room, a, a.closed_ach, a.penetration_closed, 1.0)


def hour_cost(pm: float, co2: float, action: str, prev: str | None, hour: HourEnv, a: Assumptions) -> float:
    """Penalty for one hour. Lower is better."""

    cost = 0.0
    if pm > a.pm25_target:
        cost += PM_COST_WEIGHT * (pm - a.pm25_target) ** 2
    if co2 > a.co2_target:
        cost += CO2_COST_WEIGHT * ((co2 - a.co2_target) / 100.0) ** 2
    if prev is not None and prev != action:
        cost += SWITCH_COST
    if action != CLOSE and (hour.temperature < 10.0 or hour.temperature > 32.0):
        cost += COMFORT_COST
    return cost


def _reason(action: str, pm: float, co2: float, hour: HourEnv, a: Assumptions) -> str:
    """One short reason per hour. Plain words, active voice."""

    outdoor = max(0.0, hour.pm25)
    if action == OPEN:
        if co2 > a.co2_target and outdoor <= a.pm25_target:
            return (
                f"CO2 reached {co2:.0f} ppm. Outdoor PM2.5 is {outdoor:.0f}, "
                f"so fresh air is safe."
            )
        if outdoor < pm:
            return (
                f"Indoor PM2.5 is {pm:.0f} and outdoor is {outdoor:.0f}. "
                f"Opening clears the room."
            )
        return f"Outdoor PM2.5 is {outdoor:.0f}. Cross flow keeps CO2 near target."
    if action == PURGE:
        return (
            f"Short purge for {a.purge_minutes} minutes. "
            f"CO2 falls fast and smoke intake stays low."
        )
    if outdoor > a.pm25_target:
        return (
            f"Outdoor PM2.5 is {outdoor:.0f}, above the {a.pm25_target:.0f} target. "
            f"Keep the window closed."
        )
    if hour.temperature < 10.0:
        return "Outdoor air is clean. Cold air costs more heat than it saves."
    if hour.temperature > 32.0:
        return "Outdoor air is clean. Heat gain would outweigh the air benefit."
    if co2 <= a.co2_target:
        return f"CO2 is {co2:.0f} ppm and indoor PM2.5 is {pm:.0f}. No change is needed."
    return f"Closing holds PM2.5 near {pm:.0f}. CO2 stays under {a.co2_target:.0f} ppm."


def _dedupe(nodes: list[dict], limit: int) -> list[dict]:
    """Keep the cheapest node per rounded indoor state."""

    seen: dict[tuple[int, int], dict] = {}
    for node in nodes:  # already sorted by cost
        key = (int(node["pm"] // 2), int(node["co2"] // 50))
        if key not in seen:
            seen[key] = node
            if len(seen) >= limit:
                break
    return list(seen.values())


def plan_room(room: Room, hours: Sequence[HourEnv], a: Assumptions | None = None) -> RoomPlan:
    """Find the cheapest 24 hour action sequence for one room."""

    a = (a or Assumptions()).clamped()
    if not hours:
        return RoomPlan(room=room.name, advice="No forecast hours available.")

    beam: list[dict] = [
        {
            "cost": 0.0,
            "pm": a.initial_pm25,
            "co2": a.initial_co2,
            "path": [],
            "prev": None,
        }
    ]

    for hour in hours:
        occ = room.occupancy(hour.hour_of_day)
        candidates: list[dict] = []
        for node in beam:
            for action in ACTIONS:
                pm, co2 = apply_action(node["pm"], node["co2"], action, hour, occ, room, a)
                cost = node["cost"] + hour_cost(pm, co2, action, node["prev"], hour, a)
                candidates.append(
                    {
                        "cost": cost,
                        "pm": pm,
                        "co2": co2,
                        "path": node["path"] + [action],
                        "prev": action,
                    }
                )
        candidates.sort(key=lambda n: n["cost"])
        beam = _dedupe(candidates, BEAM_WIDTH)

    best = beam[0]
    path: list[str] = best["path"]

    # Replay the winning path to record the trajectory.
    pm, co2 = a.initial_pm25, a.initial_co2
    plan = RoomPlan(room=room.name, cost=round(best["cost"], 1))
    for hour, action in zip(hours, path):
        occ = room.occupancy(hour.hour_of_day)
        pm, co2 = apply_action(pm, co2, action, hour, occ, room, a)
        plan.hours.append(
            PlanHour(
                time=hour.time,
                hour_of_day=hour.hour_of_day,
                action=action,
                pm25_indoor=round(pm, 1),
                co2_indoor=round(co2, 0),
                pm25_outdoor=round(max(0.0, hour.pm25), 1),
                temperature=round(hour.temperature, 1),
                reason=_reason(action, pm, co2, hour, a),
            )
        )

    plan.peak_pm25 = round(max((h.pm25_indoor for h in plan.hours), default=0.0), 1)
    plan.peak_co2 = round(max((h.co2_indoor for h in plan.hours), default=0.0), 0)
    plan.hours_over_pm_target = sum(1 for h in plan.hours if h.pm25_indoor > a.pm25_target)
    plan.hours_over_co2_target = sum(1 for h in plan.hours if h.co2_indoor > a.co2_target)
    plan.advice = _advice(plan, a)
    return plan


def _advice(plan: RoomPlan, a: Assumptions) -> str:
    """One sentence the user can act on today."""

    opens = [h for h in plan.hours if h.action == OPEN]
    purges = [h for h in plan.hours if h.action == PURGE]

    if not opens and purges:
        return (
            f"Keep {plan.room} closed. Purge for {a.purge_minutes} minutes "
            f"each hour from {purges[0].time[11:16]}."
        )

    if not opens:
        return (
            f"Keep {plan.room} closed for the next {len(plan.hours)} hours. "
            f"Outdoor PM2.5 peaks at {max(h.pm25_outdoor for h in plan.hours):.0f}."
        )

    first_open = opens[0]
    later_close = next(
        (h for h in plan.hours if h.time > first_open.time and h.action == CLOSE), None
    )
    if later_close:
        return (
            f"Open {plan.room} at {first_open.time[11:16]}. "
            f"Close it at {later_close.time[11:16]} when outdoor air turns."
        )
    return f"Open {plan.room} from {first_open.time[11:16]}. Outdoor air stays clean."


def summarise(plan: RoomPlan, a: Assumptions) -> str:
    """Short summary line for logs and tests."""

    return (
        f"{plan.room}: peak PM2.5 {plan.peak_pm25} (target {a.pm25_target}), "
        f"peak CO2 {plan.peak_co2} (target {a.co2_target}), "
        f"{plan.hours_over_pm_target} hours over PM target."
    )


def total_cost(plans: Iterable[RoomPlan]) -> float:
    return round(sum(p.cost for p in plans), 1)