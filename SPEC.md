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

## Coil cost enhancement (2026-W52, idea coilcost)

`uiTier: B`
`heroObject: null`
`primaryDecision: Should I burn a mosquito coil in this room tonight, and which safer option gives the same bite protection?`

### Problem

An indoor mosquito coil adds fine smoke to a room. windowwise already models indoor PM2.5 and ventilation. It cannot show the PM2.5 cost of one coil next to the bite risk it reduces.

### Scope

1. New pure module `windowwise/coilcost.py`. It adds a constant PM2.5 source term to the existing closed-room mass balance.
2. One room, one start hour and one burn time. Defaults are 22:00 and 8 hours. Add 4 decay hours after the coil stops.
3. Two emission cases. Low is 51 mg/h. High is 117 mg/h. These are the Liu et al. (2003) conventional coil PM2.5 emission rates.
4. A relative bite activity index from 0 to 100. It uses forecast temperature, humidity, wind and time of day.
5. A ranked list of four night options: screens and fan, TGA-registered repellent, coil outdoors, coil indoors last.
6. `POST /api/coilcost` and `GET /api/coilcost`. Both use the existing Open-Meteo cache and demo data.
7. A Tier B panel on the main page. It shows the decision, both cases, an inline SVG curve, a table fallback and the ranked options.
8. Replace the Chart.js CDN script with inline SVG charts for PM2.5 and CO2. Keep the reasons table as the text fallback.
9. Tests for the model, API, bite index and window selection.

### Model

The coil adds an emission term to the existing closed-room PM2.5 balance.

```
dC/dt = P * ACH * C_out + E / V - (ACH + k_dep) * C
C_eq  = (P * ACH * C_out + E / V) / (ACH + k_dep)
C(t+1) = C_eq + (C(t) - C_eq) * exp(-(ACH + k_dep))
```

- `E` is the coil emission rate in ug/h. Convert mg/h to ug/h with a factor of 1000.
- `V` is room volume in m3.
- `ACH` is `closed_ach` from `Assumptions`. `P` is `penetration_closed`.
- `k_dep` is `deposition_per_h`.
- Start from `Assumptions.initial_pm25`.
- After the burn stops, set `E = 0` for 4 decay hours.
- Outdoor PM2.5 comes from the forecast hour at each step.

### Bite activity index

The index is relative only. It is not a disease risk forecast.

```
temp_factor     = 0 at <= 12 C, linear to 1 at 24 C, 1 to 30 C, then down to 0.3 at 38 C
humidity_factor = 0.55 + 0.45 * clamp((humidity - 35) / 30, 0, 1)
wind_factor     = 1 - 0.75 * clamp((wind - 5) / 20, 0, 1)
time_factor     = 1.0 from 18:00 to 05:59, else 0.55
index           = round(100 * temp_factor * humidity_factor * wind_factor * time_factor)
```

Bands: low 0 to 24, moderate 25 to 49, high 50 to 74, very high 75 to 100. The API returns the band text with the number.

### Overnight window

Find the first forecast hour with `hour_of_day == start_hour`. Use it and the next `burn_hours` hours. If no hour matches, use the first `burn_hours` hours. If the forecast is shorter, use the hours that exist. Add 4 decay hours after the burn if the forecast has them.

### API

`POST /api/coilcost` accepts:

```json
{
  "postcode": "2126",
  "room": {"name": "Bedroom", "volume_m3": 40},
  "start_hour": 22,
  "burn_hours": 8,
  "closed_ach": 0.3,
  "initial_pm25": 8,
  "demo": "smoke",
  "force": false
}
```

`GET /api/coilcost` accepts `postcode`, `volume_m3`, `start_hour`, `burn_hours`, `closed_ach`, `initial_pm25`, `demo` and `force` as query parameters.

The response holds:

- `room` with name and volume.
- `window` with start time, burn hours and end time.
- `emission` with low and high mg/h, total mass in mg, 75 to 137 cigarettes, and the 15 ug/m3 WHO guideline value.
- `cases.low` and `cases.high`. Each has peak PM2.5, mean PM2.5 during the burn, hours above 15 ug/m3, end PM2.5, and a 12 point curve with time, pm25 and burning flag.
- `bite_index` with mean, max, and hourly rows. Each row has time, index and band.
- `alternatives` with rank, id, name, protection label, added peak PM2.5 and note.
- `decision`, `sources` and `notes`.

Reject an unknown postcode with 404. Reject a missing place with 422. Return 502 when the forecast fails.

### UI data mapping

| Data field | Visual property | Range | Meaning |
|---|---|---|---|
| `cases.low.curve[].pm25` | line y position | 0 to chart max | low emission indoor PM2.5 |
| `cases.high.curve[].pm25` | line y position | 0 to chart max | high emission indoor PM2.5 |
| `curve[].burning` | shaded band on x axis | first 8 hours | coil is burning |
| `emission.who_24h_target` | dashed line y position | 15 ug/m3 | WHO 24-hour guideline |
| `bite_index.hourly[].index` | bar height and text | 0 to 100 | relative bite activity |

The curve has a text table with the same hourly values. Every colour state has a text label.

### Acceptance criteria

| # | Criterion | How it is checked |
|---|---|---|
| 1 | `POST /api/coilcost` returns low and high cases for a 8 hour burn in a 40 m3 room. Each case has 12 points: 8 burn hours and 4 decay hours. | test |
| 2 | The high peak is greater than the low peak. The low peak is greater than the initial PM2.5. | test |
| 3 | The response reports 51 and 117 mg/h and 75 to 137 cigarettes per coil. | test |
| 4 | Each case reports peak, burn mean, hours above 15 ug/m3 and total emitted mass. | test |
| 5 | The overnight window uses the first matching start hour. It falls back to the first 8 hours when no hour matches. | test |
| 6 | The bite index stays between 0 and 100. Wind reduces it. Cold temperature reduces it. | test |
| 7 | The alternatives list has 4 items with rank, name, protection label and note. The indoor coil is last. | test |
| 8 | The page shows the coil decision, both cases, the curve, the hourly table and the alternatives. No runtime CDN request occurs. | API test, screenshot, audit |
| 9 | The PM2.5 and CO2 charts are inline SVG. Chart.js is not loaded. | browser audit |
| 10 | `python -m pytest` passes. | local run |
| 11 | The visual gate passes at Tier B with real desktop and mobile screenshots. | `gui-audit.mjs` |

### Data sources

- Liu et al. (2003), Environmental Health Perspectives 111(12):1454-1460. https://doi.org/10.1289/ehp.6286
- WHO global air quality guidelines (2021). https://www.who.int/publications/i/item/9789240034228
- healthdirect mosquito bites. https://healthdirect.gov.au/mosquito-bites
- Open-Meteo air quality and weather APIs. These are already used by windowwise.

### Limits

- Emission rates vary by brand. The tool shows a range and makes no brand claim.
- The bite index is relative. It is not a disease risk forecast.
- Indoor PM2.5 is modelled, not measured.
- The tool gives no medical advice.

### Done when

A user opens the page, sees the coil cost panel for the selected room, and compares the low and high PM2.5 cases with the ranked safer options. Tests pass. No CDN script loads. The visual gate passes. The README shows the new panel and sources.
