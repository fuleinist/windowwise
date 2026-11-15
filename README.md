# windowwise

<img src="docs/logo.png" alt="windowwise logo" width="180" />

**An hourly open-or-close plan for every window in the house.**

[![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE)
[![Tests](https://img.shields.io/badge/tests-25%20passed-brightgreen.svg)]()
[![Python](https://img.shields.io/badge/python-3.11%2B-blue.svg)]()

Most people guess when to air a room. On a smoke day the guess is wrong, and the house fills with PM2.5. Sealed rooms also build up CO2 overnight. windowwise joins a free outdoor forecast with an indoor model. It answers one question for one room: open or close, and when.

## Features

- **Hourly plan for 24 hours.** Each hour gets one action: open, close or purge. Each action has a short reason.
- **Two indoor balances.** CO2 follows occupancy and air change. PM2.5 follows penetration, deposition and air change.
- **Optimised, not guessed.** A beam search over hourly actions picks the cheapest path. Cost comes from PM2.5 and CO2 above target, plus a penalty for flapping.
- **Your building, your numbers.** Room volume, occupancy hours, air change rate, penetration and targets are all editable.
- **Live or demo.** Live mode calls Open-Meteo. Demo mode replays a synthetic smoke episode, so the tool works on a clean-air day and in tests.
- **Local first.** No account, no key, no tracking. Responses cache in SQLite for 30 minutes.

## Quick start

```bash
git clone https://github.com/fuleinist/windowwise.git
cd windowwise

python -m venv .venv
# Windows
.venv\Scripts\activate
# macOS and Linux
source .venv/bin/activate

pip install -r requirements.txt
python run.py
```

Open <http://127.0.0.1:8060>. Enter a postcode. Press **Build plan**.

Run the tests:

```bash
pip install -r requirements-dev.txt
python -m pytest -q
```

## Screenshots

Smoke demo: a dirty afternoon and a clean night. The bedroom stays closed all day and opens at 22:00.

![Desktop view](docs/screenshots/plan-desktop.png)

The 24 hour strip. Colour is the action, the small number is modelled indoor PM2.5.

![Hourly strip](docs/screenshots/plan-strip.png)

The reason table. Every hour states its driver in plain words.

![Reason table](docs/screenshots/plan-reasons.png)

Live mode on a clean night, when every hour can be open:

![Live view](docs/screenshots/plan-live.png)

To reproduce the images:

```bash
python run.py                      # in one terminal
NODE_PATH=<folder with playwright> node scripts/capture-screens.cjs
```

## How it decides

Two well-mixed single-zone balances. Both are linear, so each hour has a closed-form update. No training data and no model file.

```
CO2    C(t+1) = C_eq + (C(t) - C_eq) * exp(-ACH)
       C_eq   = 420 ppm + G * 1e6 / (ACH * V)

PM2.5  C(t+1) = C_eq + (C(t) - C_eq) * exp(-(ACH + k_dep))
       C_eq   = P * ACH * C_out / (ACH + k_dep)
```

| Action | ACH | Penetration |
|--------|-----|-------------|
| close | 0.3 | 0.7 |
| open | 4.0 | 1.0 |
| purge | 12.0 for 10 minutes, then close | 1.0 |

The planner scores each hour against two targets. Indoor PM2.5 above 25 µg/m³ costs `2 * (excess)^2`. Indoor CO2 above 1000 ppm costs `5 * (excess/100)^2`. A change of action adds 60. A cold or hot hour with the window open adds 40. A beam search of width 300 finds the cheapest 24 hour path.

Assumptions come from AS 1668.2 ventilation guidance and published indoor aerosol work. They are assumptions, not measurements. The app says so on every screen.

## Data sources

- [Open-Meteo Air Quality API](https://open-meteo.com/en/docs/air-quality-api): PM2.5, PM10, NO2, O3, European AQI and grass pollen. Free, no key.
- [Open-Meteo Weather API](https://open-meteo.com/en/docs): temperature, humidity, wind, rain and shortwave radiation. Free, no key.
- Postcode table: curated, 58 Australian suburbs, in `data/postcodes.csv`.

## Limits

- Indoor values are modelled, not measured. Volume and air change rate dominate the answer.
- The free pollen fields cover Europe only. Australia returns null, and the app says "not covered".
- The postcode table is small. Use latitude and longitude for any other place.
- This tool gives no medical advice. Follow official health alerts on smoke days.

## License

MIT. See [LICENSE](LICENSE).