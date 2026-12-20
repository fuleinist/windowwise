"""FastAPI surface for windowwise.

Run locally:
    python run.py
    uvicorn windowwise.api:app --reload
"""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import __version__, locations, sources
from .coilcost import build_coilcost
from .model import PLAN_HOURS, Assumptions, Room, plan_room, total_cost

ROOT = Path(__file__).resolve().parent.parent
STATIC_DIR = ROOT / "static"

app = FastAPI(
    title="windowwise",
    version=__version__,
    description="Home ventilation advisor. Open or close each window, hour by hour.",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


class RoomIn(BaseModel):
    name: str = Field(default="Bedroom", max_length=40)
    volume_m3: float = Field(default=40.0, ge=5, le=500)
    people: int = Field(default=2, ge=0, le=20)
    occupied_from: int = Field(default=22, ge=0, le=23)
    occupied_to: int = Field(default=7, ge=0, le=23)

    def to_room(self) -> Room:
        return Room(
            name=self.name.strip() or "Room",
            volume_m3=float(self.volume_m3),
            people=int(self.people),
            occupied_from=int(self.occupied_from),
            occupied_to=int(self.occupied_to),
        )


class AssumptionsIn(BaseModel):
    closed_ach: float | None = None
    open_ach: float | None = None
    purge_ach: float | None = None
    purge_minutes: int | None = None
    penetration_closed: float | None = None
    penetration_open: float | None = None
    deposition_per_h: float | None = None
    co2_target: float | None = None
    pm25_target: float | None = None
    co2_per_person_m3h: float | None = None
    initial_pm25: float | None = None
    initial_co2: float | None = None

    def to_model(self) -> Assumptions:
        base = Assumptions()
        for field_name, value in self.model_dump(exclude_none=True).items():
            setattr(base, field_name, value)
        return base.clamped()


class PlanRequest(BaseModel):
    postcode: str | None = None
    lat: float | None = Field(default=None, ge=-90, le=90)
    lon: float | None = Field(default=None, ge=-180, le=180)
    rooms: list[RoomIn] | None = None
    assumptions: AssumptionsIn | None = None
    force: bool = False
    demo: str | None = None


class CoilCostRequest(BaseModel):
    postcode: str | None = None
    lat: float | None = Field(default=None, ge=-90, le=90)
    lon: float | None = Field(default=None, ge=-180, le=180)
    room: RoomIn | None = None
    start_hour: int = Field(default=22, ge=0, le=23)
    burn_hours: int = Field(default=8, ge=4, le=12)
    closed_ach: float = Field(default=0.3, ge=0.05, le=3.0)
    initial_pm25: float = Field(default=8.0, ge=0, le=200)
    force: bool = False
    demo: str | None = None


PRESET_HOME = [
    RoomIn(name="Bedroom", volume_m3=40, people=2, occupied_from=22, occupied_to=7),
    RoomIn(name="Living room", volume_m3=60, people=2, occupied_from=17, occupied_to=22),
    RoomIn(name="Office", volume_m3=30, people=1, occupied_from=9, occupied_to=17),
]


def _resolve(postcode: str | None, lat: float | None, lon: float | None) -> locations.Location:
    if postcode:
        try:
            return locations.lookup(postcode)
        except locations.UnknownPostcode as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
    if lat is not None and lon is not None:
        return locations.Location(
            postcode="----", suburb="Custom point", state="--", lat=lat, lon=lon
        )
    raise HTTPException(
        status_code=422, detail="Give a postcode, or give both lat and lon."
    )


def _best_window(plans: list) -> str:
    """Name the longest run of open or purge hours across all rooms."""

    if not plans:
        return ""
    hours = plans[0].hours
    flags = [
        any(plan.hours[index].action != "close" for plan in plans)
        for index in range(len(hours))
    ]
    if not any(flags):
        return ""
    if all(flags):
        return "All day"

    best_start = best_len = 0
    run_start = run_len = 0
    for index, flag in enumerate(flags):
        if flag:
            if run_len == 0:
                run_start = index
            run_len += 1
            if run_len > best_len:
                best_len, best_start = run_len, run_start
        else:
            run_len = 0

    if best_len >= 18:
        return "Most of the day"

    start_hour = hours[best_start].hour_of_day
    end_hour = (hours[min(best_start + best_len, len(hours) - 1)].hour_of_day + 1) % 24
    return f"{start_hour:02d}:00 to {end_hour:02d}:00"


def _build(
    place: locations.Location,
    rooms: list[Room],
    a: Assumptions,
    force: bool,
    demo: str | None = None,
) -> dict[str, Any]:
    if demo:
        forecast = sources.demo_forecast(place.lat, place.lon, demo)
    else:
        try:
            forecast = sources.fetch(place.lat, place.lon, force=force)
        except sources.UpstreamError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc

    if not forecast.hours:
        raise HTTPException(status_code=502, detail="Forecast returned no hours.")

    plan_hours = forecast.hours[:PLAN_HOURS]
    plans = [plan_room(room, plan_hours, a) for room in rooms]

    notes = [
        "Indoor values are modelled, not measured. Volume and air change rate dominate the result.",
        "Pollen data covers Europe only. A blank pollen value for Australia is expected.",
        "This tool gives no medical advice. Follow official health alerts on smoke days.",
    ]
    if demo:
        notes.insert(
            0,
            f"DEMO DATA. This plan uses a synthetic smoke episode, not live air quality.",
        )
    if not forecast.pollen_available:
        notes.append("Grass pollen is not published for this location.")

    return {
        "version": __version__,
        "location": {
            "postcode": place.postcode,
            "suburb": place.suburb,
            "state": place.state,
            "label": place.label,
            "lat": place.lat,
            "lon": place.lon,
        },
        "generated_at": datetime.now(tz=timezone.utc).isoformat(),
        "fetched_at": forecast.fetched_at,
        "timezone": forecast.timezone,
        "outdoor": forecast.current,
        "hours_outdoor": [
            {
                "time": h.time,
                "pm25": h.pm25,
                "temperature": h.temperature,
                "wind": h.wind,
                "humidity": h.humidity,
            }
            for h in plan_hours
        ],
        "assumptions": {
            "closed_ach": a.closed_ach,
            "open_ach": a.open_ach,
            "purge_ach": a.purge_ach,
            "purge_minutes": a.purge_minutes,
            "penetration_closed": a.penetration_closed,
            "penetration_open": a.penetration_open,
            "deposition_per_h": a.deposition_per_h,
            "co2_target": a.co2_target,
            "pm25_target": a.pm25_target,
            "co2_per_person_m3h": a.co2_per_person_m3h,
            "initial_pm25": a.initial_pm25,
            "initial_co2": a.initial_co2,
        },
        "best_window": _best_window(plans),
        "cost": total_cost(plans),
        "pollen_available": forecast.pollen_available,
        "demo": bool(demo),
        "notes": notes,
        "rooms": [
            {
                "name": plan.room,
                "advice": plan.advice,
                "peak_pm25": plan.peak_pm25,
                "peak_co2": plan.peak_co2,
                "hours_over_pm_target": plan.hours_over_pm_target,
                "hours_over_co2_target": plan.hours_over_co2_target,
                "cost": plan.cost,
                "hours": [
                    {
                        "time": hour.time,
                        "hour_of_day": hour.hour_of_day,
                        "action": hour.action,
                        "pm25_indoor": hour.pm25_indoor,
                        "co2_indoor": hour.co2_indoor,
                        "pm25_outdoor": hour.pm25_outdoor,
                        "temperature": hour.temperature,
                        "reason": hour.reason,
                    }
                    for hour in plan.hours
                ],
            }
            for plan in plans
        ],
    }


@app.get("/api/health")
def health() -> dict[str, Any]:
    return {"ok": True, "version": __version__, "service": "windowwise"}


@app.get("/api/locations")
def list_locations(q: str = Query(default="", max_length=40)) -> dict[str, Any]:
    rows = locations.search(q) if q else locations.all_locations()[:12]
    return {
        "count": len(rows),
        "locations": [
            {
                "postcode": r.postcode,
                "suburb": r.suburb,
                "state": r.state,
                "lat": r.lat,
                "lon": r.lon,
                "label": r.label,
            }
            for r in rows
        ],
    }


@app.get("/api/outdoor")
def outdoor(postcode: str = Query(default="2126"), force: bool = False) -> dict[str, Any]:
    place = _resolve(postcode, None, None)
    try:
        forecast = sources.fetch(place.lat, place.lon, force=force)
    except sources.UpstreamError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    return {
        "location": {"label": place.label, "lat": place.lat, "lon": place.lon},
        "fetched_at": forecast.fetched_at,
        "timezone": forecast.timezone,
        "current": forecast.current,
        "pollen_available": forecast.pollen_available,
        "hours": [
            {"time": h.time, "pm25": h.pm25, "temperature": h.temperature} for h in forecast.hours
        ],
    }


@app.post("/api/plan")
def plan(request: PlanRequest) -> dict[str, Any]:
    place = _resolve(request.postcode, request.lat, request.lon)
    rooms = [r.to_room() for r in (request.rooms or PRESET_HOME)]
    if not rooms:
        raise HTTPException(status_code=422, detail="Give at least one room.")
    assumptions = request.assumptions.to_model() if request.assumptions else Assumptions().clamped()
    return _build(place, rooms, assumptions, request.force, request.demo)


@app.get("/api/plan")
def plan_get(
    postcode: str = Query(default="2126"),
    preset: str = Query(default="home"),
    force: bool = False,
    demo: str | None = Query(default=None),
) -> dict[str, Any]:
    """Convenience route so a browser or curl can fetch a plan with one URL."""

    place = _resolve(postcode, None, None)
    rooms = [r.to_room() for r in PRESET_HOME] if preset == "home" else [PRESET_HOME[0].to_room()]
    return _build(place, rooms, Assumptions().clamped(), force, demo)


def _coil_report(
    place: locations.Location,
    room: Room,
    a: Assumptions,
    start_hour: int,
    burn_hours: int,
    force: bool,
    demo: str | None,
) -> dict[str, Any]:
    if demo:
        forecast = sources.demo_forecast(place.lat, place.lon, kind=demo)
        is_demo = True
    else:
        try:
            forecast = sources.fetch(place.lat, place.lon, force=force)
        except sources.UpstreamError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc
        is_demo = False

    if not forecast.hours:
        raise HTTPException(status_code=502, detail="Forecast returned no hours.")

    report = build_coilcost(room, forecast.hours, a=a, start_hour=start_hour, burn_hours=burn_hours)
    report = {
        "version": __version__,
        "location": {
            "postcode": place.postcode,
            "suburb": place.suburb,
            "state": place.state,
            "label": place.label,
            "lat": place.lat,
            "lon": place.lon,
        },
        "fetched_at": forecast.fetched_at,
        "timezone": forecast.timezone,
        "demo": is_demo,
        **report,
    }
    if is_demo:
        report["notes"].insert(
            0, "DEMO DATA. This coil report uses a synthetic smoke episode, not live air quality."
        )
    return report


@app.post("/api/coilcost")
def coilcost(request: CoilCostRequest) -> dict[str, Any]:
    """Coil smoke trade-off for one room and one overnight window."""

    place = _resolve(request.postcode, request.lat, request.lon)
    room = (request.room or PRESET_HOME[0]).to_room()
    a = Assumptions(closed_ach=request.closed_ach, initial_pm25=request.initial_pm25).clamped()
    return _coil_report(
        place, room, a, request.start_hour, request.burn_hours, request.force, request.demo
    )


@app.get("/api/coilcost")
def coilcost_get(
    postcode: str = Query(default="2126"),
    volume_m3: float = Query(default=40.0, ge=5, le=500),
    name: str | None = Query(default=None, max_length=40),
    start_hour: int = Query(default=22, ge=0, le=23),
    burn_hours: int = Query(default=8, ge=4, le=12),
    closed_ach: float = Query(default=0.3, ge=0.05, le=3.0),
    initial_pm25: float = Query(default=8.0, ge=0, le=200),
    force: bool = False,
    demo: str | None = Query(default=None),
) -> dict[str, Any]:
    """Convenience route so a browser or curl can fetch a coil report with one URL."""

    place = _resolve(postcode, None, None)
    room = Room(name=(name.strip() if name else "") or "Bedroom", volume_m3=float(volume_m3))
    a = Assumptions(closed_ach=closed_ach, initial_pm25=initial_pm25).clamped()
    return _coil_report(place, room, a, start_hour, burn_hours, force, demo)


if STATIC_DIR.is_dir():
    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


@app.get("/")
def index() -> FileResponse:
    index_file = STATIC_DIR / "index.html"
    if not index_file.is_file():
        raise HTTPException(status_code=500, detail="static/index.html is missing.")
    return FileResponse(index_file)