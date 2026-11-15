# windowwise — SPEC

## Problem

Most people guess when to air a room. On a smoke day the guess is wrong, and the house fills with PM2.5. Sealed rooms also build up CO2 overnight. No free tool joins outdoor pollution with an indoor model to answer one question: open or close, and when.

## Scope of this build

A local-first web app. One postcode and a room list go in. A 24-hour open-or-close plan comes out, with a reason for each change.

### In scope

1. Postcode lookup for Australian suburbs from a curated table. Latitude and longitude also accepted.
2. Outdoor forecast for 48 hours from two free Open-Meteo APIs. No API key.
   - Air quality: PM2.5, PM10, NO2, O3, European AQI, grass pollen.
   - Weather: temperature, humidity, wind, precipitation, shortwave radiation.
3. Indoor model for each room.
   - CO2 mass balance with occupancy and air change rate.
   - PM2.5 mass balance with penetration, deposition and air change rate.
4. Plan optimiser. It picks one action per hour for 24 hours: `open`, `close` or `purge`. The objective is to hold indoor PM2.5 at or below 25 µg/m³ and indoor CO2 at or below 1000 ppm, at the lowest total penalty.
5. Reason text per hour. Each reason states the driver in plain words.
6. Assumption controls. The user can change air change rate, penetration, deposition and both targets.
7. Response cache in SQLite with a visible fetch time. TTL is 30 minutes.
8. Tests with pytest.

### Out of scope

- Accounts, alerts and push notifications.
- Measured indoor sensors. All indoor values are model estimates.
- Southern-hemisphere pollen. The free pollen fields cover Europe only. The app says so.
- Medical advice.

## Acceptance criteria

| # | Criterion | How it is checked |
|---|-----------|-------------------|
| 1 | `GET /api/health` returns `{"ok": true}` | test |
| 2 | Postcode 2126 resolves to Cherrybrook, NSW | test |
| 3 | Unknown postcode returns 404 with a clear message | test |
| 4 | A smoke hour (outdoor PM2.5 = 120) plus closed windows keeps modelled indoor PM2.5 under 120 | test |
| 5 | A clean hour (outdoor PM2.5 = 3) and high CO2 returns `open` for that hour | test |
| 6 | Every hour of a plan has an action, an indoor PM2.5, an indoor CO2 and a non-empty reason | test |
| 7 | `open` never appears when indoor PM2.5 is under target and outdoor PM2.5 is above 60 | test |
| 8 | Planner runs 24 hours in under 2 seconds on one CPU core | test with a timer |
| 9 | The page renders outdoor values, the 24-hour strip, two charts and a reasons table | screenshot |
| 10 | `python -m pytest` passes | CI-less local run |

## Model definitions

Well-mixed single zone. One hour step, closed-form solution of a linear ODE.

CO2:

```
C(t+1) = C_eq + (C(t) - C_eq) * exp(-ACH)
C_eq   = C_out + G * 1e6 / (ACH * V)
```

- `G` is CO2 generation in m³/h. 0.018 m³/h per sedentary person.
- `V` is room volume in m³.
- `C_out` is outdoor CO2. Fixed at 420 ppm.

PM2.5:

```
C(t+1) = C_eq + (C(t) - C_eq) * exp(-(ACH + k_dep))
C_eq   = P * ACH * C_out / (ACH + k_dep)
```

- `P` is the penetration factor. 0.7 when closed, 1.0 when open.
- `k_dep` is the deposition rate. 0.2 per hour.

Action presets:

| Action | ACH | Penetration | Notes |
|--------|-----|-------------|-------|
| close | 0.3 | 0.7 | Typical closed-room infiltration |
| open | 4.0 | 1.0 | One window open |
| purge | 12.0 for 10 min, then closed | 1.0 | Short burst, then close |

Values follow AS 1668.2 ventilation guidance and published indoor aerosol work. Each value is an assumption, not a measurement. The UI states this.

## Planner

Beam search over hourly actions. Beam width 300. Cost per hour:

```
pm_cost  = 2.0  * max(0, pm  - 25)^2
co2_cost = 5.0  * (max(0, co2 - 1000) / 100)^2
switch   = 60 when the action changes
comfort  = 40 when open or purge and outdoor temp is below 10 C or above 32 C
```

The search keeps 300 partial plans. It prunes duplicates by rounded indoor state. It returns the cheapest full path. Total cost is reported so the user can compare settings.

## Data sources

- Open-Meteo Air Quality API — <https://open-meteo.com/en/docs/air-quality-api>
- Open-Meteo Weather API — <https://open-meteo.com/en/docs>
- Postcode table — curated, in `data/postcodes.csv`.

Both APIs are free for non-commercial use and need no key.

## Risks and limits

- Indoor values are estimates. The app labels every indoor number as modelled.
- Room volume and air change rate dominate the result. The UI lets the user set both.
- GloFAS-style coarse data is not used. Nothing here replaces a official health alert.
- Pollen returns null outside Europe. The UI shows "not covered".

## Done when

The app starts with `python run.py`. A user enters 2126, sees outdoor conditions, a 24-hour plan strip, two charts and one reason per hour. Tests pass. The README shows a real screenshot.