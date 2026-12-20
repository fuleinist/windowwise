/* windowwise front end. Vanilla JS, no build step. */

const PRESET_ROOMS = [
  { name: "Bedroom", volume_m3: 40, people: 2, occupied_from: 22, occupied_to: 7 },
  { name: "Living room", volume_m3: 60, people: 2, occupied_from: 17, occupied_to: 22 },
  { name: "Office", volume_m3: 30, people: 1, occupied_from: 9, occupied_to: 17 },
];

const ASSUMPTION_FIELDS = [
  ["closed_ach", "Closed ACH", 0.05, 3, 0.05],
  ["open_ach", "Open ACH", 0.5, 20, 0.5],
  ["purge_minutes", "Purge minutes", 2, 60, 1],
  ["deposition_per_h", "Deposition /h", 0, 2, 0.05],
  ["pm25_target", "PM2.5 target", 5, 100, 1],
  ["co2_target", "CO2 target", 600, 3000, 50],
  ["initial_pm25", "Start PM2.5", 0, 200, 1],
  ["initial_co2", "Start CO2", 400, 3000, 25],
];

const state = {
  rooms: PRESET_ROOMS.map((r) => ({ ...r })),
  assumptions: {},
  plan: null,
  roomIndex: 0,
  demo: null,
  coil: null,
  coilStart: 22,
  coilHours: 8,
};

const $ = (sel) => document.querySelector(sel);
const statusEl = () => $("#status");

function esc(value) {
  return String(value ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

function setStatus(text, isError = false) {
  const el = statusEl();
  el.textContent = text;
  el.className = "status" + (isError ? " error" : "");
}

function hhmm(iso) {
  return (iso || "").slice(11, 16);
}

function aqiBand(pm) {
  if (pm <= 12) return ["good", "Good"];
  if (pm <= 25) return ["good", "Fair"];
  if (pm <= 50) return ["mid", "Moderate"];
  if (pm <= 100) return ["bad", "Poor"];
  return ["bad", "Very poor"];
}

async function loadLocations() {
  try {
    const res = await fetch("/api/locations");
    const data = await res.json();
    const list = $("#pc-list");
    list.innerHTML = "";
    for (const row of data.locations) {
      const opt = document.createElement("option");
      opt.value = row.postcode;
      opt.label = `${row.suburb}, ${row.state}`;
      list.appendChild(opt);
    }
  } catch (err) {
    /* The datalist is a convenience only. */
  }
}

function collectRooms() {
  return state.rooms.map((room) => ({
    name: room.name || "Room",
    volume_m3: Number(room.volume_m3) || 40,
    people: Number(room.people) || 0,
    occupied_from: Number(room.occupied_from) || 0,
    occupied_to: Number(room.occupied_to) || 0,
  }));
}

async function buildPlan(force = false) {
  const button = $("#plan-btn");
  button.disabled = true;
  setStatus(force ? "Refreshing data…" : "Calling Open-Meteo…");

  const body = {
    postcode: $("#postcode").value.trim() || "2126",
    rooms: collectRooms(),
    force,
  };
  if (state.demo) body.demo = state.demo;
  if (Object.keys(state.assumptions).length) body.assumptions = state.assumptions;

  try {
    const res = await fetch("/api/plan", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail || `HTTP ${res.status}`);

    state.plan = data;
    state.roomIndex = Math.min(state.roomIndex, data.rooms.length - 1);
    render(data);
    loadCoilCost();
    const source = data.demo ? "demo data" : `source fetched ${new Date(data.fetched_at).toLocaleTimeString()}`;
    setStatus(`Plan built for ${data.location.label} (${source}).`);
  } catch (err) {
    setStatus(`Could not build the plan. ${err.message}`, true);
  } finally {
    button.disabled = false;
  }
}

function render(data) {
  renderSummary(data);
  renderRoomSelect(data);
  renderStrip(data);
  renderCharts(data);
  renderReasons(data);
  renderRooms();
  renderAssumptions(data.assumptions);
  renderNotes(data);
}

function renderSummary(data) {
  const out = data.outdoor;
  const [band, bandLabel] = aqiBand(out.pm25);
  const room = data.rooms[state.roomIndex] || data.rooms[0];

  const cards = [
    `<article class="card">
      <h3>Outdoor PM2.5 now</h3>
      <div class="big">${out.pm25.toFixed(0)}<span class="unit">µg/m³</span></div>
      <div class="sub"><span class="pill ${band}">${bandLabel}</span> AQI ${out.europeanAqi || "—"}</div>
    </article>`,
    `<article class="card">
      <h3>Outdoor conditions</h3>
      <div class="big">${out.temperature.toFixed(0)}<span class="unit">°C</span></div>
      <div class="sub">Wind ${out.wind.toFixed(0)} km/h · RH ${out.humidity.toFixed(0)}%</div>
    </article>`,
    `<article class="card">
      <h3>Modelled indoor peak</h3>
      <div class="big">${room.peak_pm25.toFixed(0)}<span class="unit">µg/m³</span></div>
      <div class="sub">${room.hours_over_pm_target} h over target · CO2 peak ${room.peak_co2.toFixed(0)} ppm</div>
    </article>`,
    `<article class="card">
      <h3>Best window to air</h3>
      <div class="big">${data.best_window ? data.best_window.replace(" to ", "–") : "—"}</div>
      <div class="sub">${data.rooms.length} rooms · ${data.hours_outdoor.length} h forecast</div>
    </article>`,
  ];
  $("#summary").innerHTML = cards.join("");
}

function renderRoomSelect(data) {
  const select = $("#room-select");
  select.innerHTML = "";
  data.rooms.forEach((room, index) => {
    const opt = document.createElement("option");
    opt.value = String(index);
    opt.textContent = room.name;
    select.appendChild(opt);
  });
  select.value = String(state.roomIndex);
  select.onchange = () => {
    state.roomIndex = Number(select.value);
    renderSummary(data);
    renderStrip(data);
    renderCharts(data);
    renderReasons(data);
    loadCoilCost();
  };
}

function renderStrip(data) {
  const room = data.rooms[state.roomIndex] || data.rooms[0];
  const marks = { open: "▢", purge: "≈", close: "▣" };
  $("#strip").innerHTML = room.hours
    .map((hour) => {
      const title = `${hhmm(hour.time)} ${hour.action}. Indoor ${hour.pm25_indoor} µg/m³, outdoor ${hour.pm25_outdoor} µg/m³, CO2 ${hour.co2_indoor} ppm.`;
      return `<div class="slot ${hour.action}" title="${title}">
        <div class="hour">${hhmm(hour.time)}</div>
        <div class="mark">${marks[hour.action] || "•"}</div>
        <div class="pm">${hour.pm25_indoor.toFixed(0)}</div>
      </div>`;
    })
    .join("");
  $("#advice").textContent = room.advice;
}

/* Inline SVG line chart. No chart library, no CDN. */
function svgLineChart(el, opts) {
  const labels = opts.labels || [];
  const series = opts.series || [];
  const n = labels.length;
  if (!el || n === 0 || series.length === 0) {
    if (el) el.innerHTML = '<p class="hint">No chart data for this window.</p>';
    return;
  }

  const W = 720;
  const H = 260;
  const padL = 58;
  const padR = 14;
  const padT = 16;
  const padB = 44;
  const plotW = W - padL - padR;
  const plotH = H - padT - padB;

  let maxV = 0;
  for (const s of series) {
    for (const v of s.values) maxV = Math.max(maxV, Number(v) || 0);
  }
  if (opts.target != null) maxV = Math.max(maxV, Number(opts.target));
  const top = Math.max(5, Math.ceil(maxV / 5) * 5);

  const xAt = (i) => (n === 1 ? padL + plotW / 2 : padL + (i / (n - 1)) * plotW);
  const yAt = (v) => padT + plotH - (Math.max(0, Math.min(Number(v) || 0, top)) / top) * plotH;

  const parts = [];
  for (const frac of [0, 0.5, 1]) {
    const v = top * frac;
    const y = yAt(v);
    parts.push(`<line x1="${padL}" y1="${y.toFixed(1)}" x2="${W - padR}" y2="${y.toFixed(1)}" stroke="rgba(36,52,61,0.7)" stroke-width="1"/>`);
    parts.push(`<text x="${padL - 8}" y="${(y + 4).toFixed(1)}" text-anchor="end" fill="#93a7b1" font-size="11">${Math.round(v)}</text>`);
  }
  parts.push(`<text x="${padL}" y="${padT - 4}" fill="#93a7b1" font-size="11">${esc(opts.yLabel || "")}</text>`);

  if (opts.bandCount > 1 && n > 1) {
    const step = plotW / (n - 1);
    const x0 = Math.max(padL, xAt(0) - step / 2);
    const x1 = Math.min(W - padR, xAt(opts.bandCount - 1) + step / 2);
    parts.push(`<rect x="${x0.toFixed(1)}" y="${padT}" width="${(x1 - x0).toFixed(1)}" height="${plotH}" fill="rgba(242,177,52,0.10)"/>`);
    parts.push(`<text x="${((x0 + x1) / 2).toFixed(1)}" y="${padT + 14}" text-anchor="middle" fill="#f2b134" font-size="11">burning</text>`);
  }

  if (opts.target != null && Number(opts.target) > 0) {
    const y = yAt(opts.target);
    parts.push(`<line x1="${padL}" y1="${y.toFixed(1)}" x2="${W - padR}" y2="${y.toFixed(1)}" stroke="#f2b134" stroke-width="1.4" stroke-dasharray="6 4"/>`);
    if (opts.targetLabel) {
      parts.push(`<text x="${W - padR}" y="${(y - 6).toFixed(1)}" text-anchor="end" fill="#f2b134" font-size="11">${esc(opts.targetLabel)}</text>`);
    }
  }

  for (const s of series) {
    const pts = s.values.map((v, i) => `${xAt(i).toFixed(1)},${yAt(v).toFixed(1)}`).join(" ");
    parts.push(`<polyline points="${pts}" fill="none" stroke="${s.color}" stroke-width="2"${s.dash ? ` stroke-dasharray="${s.dash}"` : ""}/>`);
  }

  const stride = Math.max(1, Math.ceil(n / 6));
  for (let i = 0; i < n; i += stride) {
    parts.push(`<text x="${xAt(i).toFixed(1)}" y="${padT + plotH + 18}" text-anchor="middle" fill="#93a7b1" font-size="11">${esc(labels[i])}</text>`);
  }

  let lx = padL;
  const ly = H - 10;
  for (const s of series) {
    parts.push(`<line x1="${lx}" y1="${ly - 4}" x2="${lx + 18}" y2="${ly - 4}" stroke="${s.color}" stroke-width="2"${s.dash ? ` stroke-dasharray="${s.dash}"` : ""}/>`);
    parts.push(`<text x="${lx + 24}" y="${ly}" fill="#93a7b1" font-size="11">${esc(s.name)}</text>`);
    lx += 24 + s.name.length * 6.4 + 20;
  }

  el.innerHTML = `<svg viewBox="0 0 ${W} ${H}" xmlns="http://www.w3.org/2000/svg" role="img" aria-label="${esc(opts.ariaLabel || "Line chart")}">${parts.join("")}</svg>`;
}

function renderCharts(data) {
  const room = data.rooms[state.roomIndex] || data.rooms[0];
  const labels = room.hours.map((h) => hhmm(h.time));

  svgLineChart($("#pm-chart"), {
    labels,
    yLabel: "µg/m³",
    ariaLabel: "Modelled indoor and outdoor PM2.5 over the plan hours",
    target: data.assumptions.pm25_target,
    targetLabel: `Target ${data.assumptions.pm25_target} µg/m³`,
    series: [
      { name: "Indoor PM2.5", color: "#35d6a4", values: room.hours.map((h) => h.pm25_indoor) },
      { name: "Outdoor PM2.5", color: "#93a7b1", dash: "6 4", values: room.hours.map((h) => h.pm25_outdoor) },
    ],
  });

  svgLineChart($("#co2-chart"), {
    labels,
    yLabel: "ppm",
    ariaLabel: "Modelled indoor CO2 over the plan hours",
    target: data.assumptions.co2_target,
    targetLabel: `Target ${data.assumptions.co2_target} ppm`,
    series: [
      { name: "Indoor CO2", color: "#6fd3ff", values: room.hours.map((h) => h.co2_indoor) },
    ],
  });
}

function bitePillClass(band) {
  if (band === "Low") return "good";
  if (band === "Moderate") return "mid";
  return "bad";
}

function protectionPillClass(protection) {
  if (protection === "High") return "good";
  if (protection === "Medium") return "mid";
  return "bad";
}

async function loadCoilCost() {
  const rooms = collectRooms();
  const room = rooms[state.roomIndex] || rooms[0] || { name: "Bedroom", volume_m3: 40 };
  const body = {
    postcode: $("#postcode").value.trim() || "2126",
    room: { name: room.name || "Bedroom", volume_m3: Number(room.volume_m3) || 40 },
    start_hour: state.coilStart,
    burn_hours: state.coilHours,
    force: false,
  };
  const ach = Number(state.assumptions.closed_ach);
  if (Number.isFinite(ach) && ach >= 0.05) body.closed_ach = ach;
  const startPm = Number(state.assumptions.initial_pm25);
  if (Number.isFinite(startPm) && startPm >= 0) body.initial_pm25 = startPm;
  if (state.demo) body.demo = state.demo;

  try {
    const res = await fetch("/api/coilcost", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail || `HTTP ${res.status}`);
    state.coil = data;
    renderCoil(data);
  } catch (err) {
    if (!state.coil) {
      $("#coil-decision").textContent = "Coil cost is unavailable right now.";
      $("#coil-stats").innerHTML = "";
      $("#coil-chart").innerHTML = "";
      $("#coil-table tbody").innerHTML = "";
      $("#coil-alternatives").innerHTML = "";
      $("#coil-note").innerHTML = `<ul><li>${esc(err.message)}</li></ul>`;
    }
  }
}

function renderCoil(data) {
  $("#coil-decision").textContent = data.decision || "";

  const low = data.cases.low;
  const high = data.cases.high;
  const emission = data.emission;
  const bite = data.bite_index;
  const stats = [
    {
      label: "Peak, low emission case",
      value: `${Math.round(low.peak_pm25).toLocaleString()} µg/m³`,
      sub: `${emission.low_mg_h} mg/h`,
    },
    {
      label: "Peak, high emission case",
      value: `${Math.round(high.peak_pm25).toLocaleString()} µg/m³`,
      sub: `${emission.high_mg_h} mg/h`,
    },
    {
      label: "Hours over WHO 15 µg/m³",
      value: String(high.hours_over_who),
      sub: "high case, burn plus decay",
    },
    {
      label: "One coil equals",
      value: `${emission.cigarettes_low}–${emission.cigarettes_high} cigarettes`,
      sub: `${Math.round(emission.total_low_mg)}–${Math.round(emission.total_high_mg)} mg burned indoors`,
    },
    {
      label: "Bite index tonight",
      value: `${Math.round(bite.mean)} mean · ${Math.round(bite.max)} max`,
      sub: "0–100 scale, higher is worse",
    },
  ];
  $("#coil-stats").innerHTML = stats
    .map(
      (stat) => `<article class="coil-stat">
        <h3>${esc(stat.label)}</h3>
        <div class="big">${esc(stat.value)}</div>
        <div class="sub">${esc(stat.sub)}</div>
      </article>`
    )
    .join("");

  const burnPoints = high.curve.filter((point) => point.burning).length;
  svgLineChart($("#coil-chart"), {
    labels: high.curve.map((point) => hhmm(point.time)),
    yLabel: "µg/m³",
    ariaLabel: "Modelled indoor PM2.5 with a mosquito coil burning, low and high emission cases",
    target: emission.who_24h_target,
    targetLabel: `WHO 24 h guideline ${emission.who_24h_target} µg/m³`,
    bandCount: burnPoints,
    series: [
      { name: "Low case", color: "#6fd3ff", values: low.curve.map((point) => point.pm25) },
      { name: "High case", color: "#ef6a5b", values: high.curve.map((point) => point.pm25) },
    ],
  });

  const biteByTime = new Map((bite.hourly || []).map((row) => [row.time, row]));
  $("#coil-table tbody").innerHTML = high.curve
    .map((point, index) => {
      const lowPoint = low.curve[index];
      const row = biteByTime.get(point.time);
      const biteCell = row
        ? `${row.index} <span class="pill ${bitePillClass(row.band)}">${esc(row.band)}</span><span class="bite-bar"><i style="width:${row.index}%"></i></span>`
        : "—";
      return `<tr>
        <td>${hhmm(point.time)}</td>
        <td>${point.burning ? "Yes" : "No"}</td>
        <td>${lowPoint ? lowPoint.pm25.toFixed(1) : "—"} µg/m³</td>
        <td>${point.pm25.toFixed(1)} µg/m³</td>
        <td>${biteCell}</td>
      </tr>`;
    })
    .join("");

  $("#coil-alternatives").innerHTML = `<table>
    <thead>
      <tr><th>Rank</th><th>Option</th><th>Bite protection</th><th>Added indoor PM2.5 peak</th><th>Note</th></tr>
    </thead>
    <tbody>
      ${(data.alternatives || [])
        .map((option) => {
          const added =
            option.added_peak_pm25 > 0
              ? `+${Math.round(option.added_peak_pm25_low ?? option.added_peak_pm25)} to +${Math.round(option.added_peak_pm25)} µg/m³`
              : "0 µg/m³";
          return `<tr>
            <td>${option.rank}</td>
            <td>${esc(option.name)}</td>
            <td><span class="pill ${protectionPillClass(option.protection)}">${esc(option.protection)}</span></td>
            <td>${added}</td>
            <td class="reason">${esc(option.note)}</td>
          </tr>`;
        })
        .join("")}
    </tbody>
  </table>`;

  const notes = (data.notes || []).map((note) => `<li>${esc(note)}</li>`).join("");
  const sources = (data.sources || [])
    .map((source) => `<li><a href="${esc(source.url)}" rel="noopener">${esc(source.name)}</a> — ${esc(source.use)}</li>`)
    .join("");
  const fetched = data.demo
    ? "Demo data. This report uses a synthetic smoke episode, not live air quality."
    : `Forecast fetched ${new Date(data.fetched_at).toLocaleString()}`;
  $("#coil-note").innerHTML = `<ul>${notes}${sources}<li>${esc(fetched)}</li></ul>`;
}

function renderReasons(data) {
  const room = data.rooms[state.roomIndex] || data.rooms[0];
  const body = $("#reasons tbody");
  body.innerHTML = room.hours
    .map(
      (hour) => `<tr>
        <td>${hhmm(hour.time)}</td>
        <td><span class="tag ${hour.action}">${hour.action}</span></td>
        <td>${hour.pm25_indoor.toFixed(0)}</td>
        <td>${hour.pm25_outdoor.toFixed(0)}</td>
        <td>${hour.co2_indoor.toFixed(0)}</td>
        <td class="reason">${hour.reason}</td>
      </tr>`
    )
    .join("");
}

function renderRooms() {
  const wrap = $("#rooms");
  wrap.innerHTML = state.rooms
    .map(
      (room, index) => `<div class="room">
        <div class="row">
          <label>Name<input data-idx="${index}" data-key="name" value="${room.name}" /></label>
        </div>
        <div class="row">
          <label>Volume m³<input data-idx="${index}" data-key="volume_m3" type="number" min="5" max="500" value="${room.volume_m3}" /></label>
          <label>People<input data-idx="${index}" data-key="people" type="number" min="0" max="20" value="${room.people}" /></label>
        </div>
        <div class="row">
          <label>From h<input data-idx="${index}" data-key="occupied_from" type="number" min="0" max="23" value="${room.occupied_from}" /></label>
          <label>To h<input data-idx="${index}" data-key="occupied_to" type="number" min="0" max="23" value="${room.occupied_to}" /></label>
        </div>
      </div>`
    )
    .join("");

  wrap.querySelectorAll("input").forEach((input) => {
    input.addEventListener("change", () => {
      const index = Number(input.dataset.idx);
      const key = input.dataset.key;
      state.rooms[index][key] = key === "name" ? input.value : Number(input.value);
    });
  });
}

function renderAssumptions(values) {
  const wrap = $("#assumptions");
  if (!wrap.dataset.built) {
    wrap.innerHTML = ASSUMPTION_FIELDS.map(
      ([key, label, min, max, step]) => `<label>${label}
        <input data-key="${key}" type="number" min="${min}" max="${max}" step="${step}" />
      </label>`
    ).join("");
    wrap.querySelectorAll("input").forEach((input) => {
      input.addEventListener("change", () => {
        state.assumptions[input.dataset.key] = Number(input.value);
      });
    });
    wrap.dataset.built = "1";
  }
  if (!values) return;
  wrap.querySelectorAll("input").forEach((input) => {
    const value = values[input.dataset.key];
    input.value = value === undefined || value === null ? "" : value;
    state.assumptions[input.dataset.key] = Number(input.value);
  });
}

function renderNotes(data) {
  const items = (data.notes || []).map((note) => `<li>${note}</li>`).join("");
  const sources = `<li>Air quality: <a href="https://open-meteo.com/en/docs/air-quality-api" rel="noopener">Open-Meteo CAMS</a> · Weather: <a href="https://open-meteo.com/en/docs" rel="noopener">Open-Meteo</a> · Fetched ${new Date(data.fetched_at).toLocaleString()}</li>`;
  $("#notes").innerHTML = `<ul>${items}${sources}</ul>`;
  const flag = $("#demo-flag");
  if (flag) flag.hidden = !data.demo;
  document.body.classList.toggle("is-demo", Boolean(data.demo));
}

document.addEventListener("DOMContentLoaded", () => {
  loadLocations();
  renderRooms();

  $("#plan-btn").addEventListener("click", () => buildPlan(false));
  $("#refresh-btn").addEventListener("click", () => buildPlan(true));
  $("#postcode").addEventListener("keydown", (event) => {
    if (event.key === "Enter") buildPlan(false);
  });
  $("#add-room").addEventListener("click", () => {
    state.rooms.push({ name: "New room", volume_m3: 35, people: 1, occupied_from: 18, occupied_to: 22 });
    renderRooms();
  });
  $("#demo-btn").addEventListener("click", () => {
    state.demo = state.demo ? null : "smoke";
    buildPlan(false);
  });
  $("#coil-start").addEventListener("change", (event) => {
    state.coilStart = Number(event.target.value) || 22;
    loadCoilCost();
  });
  $("#coil-hours").addEventListener("change", (event) => {
    state.coilHours = Number(event.target.value) || 8;
    loadCoilCost();
  });

  buildPlan(false);
});