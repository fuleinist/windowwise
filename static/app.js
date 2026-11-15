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
  charts: { pm: null, co2: null },
};

const $ = (sel) => document.querySelector(sel);
const statusEl = () => $("#status");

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

function renderCharts(data) {
  const room = data.rooms[state.roomIndex] || data.rooms[0];
  if (typeof Chart === "undefined") {
    document.querySelectorAll(".chart-wrap").forEach((el) => {
      el.innerHTML = '<p class="hint">Chart.js could not load from the CDN. The table below holds the same numbers.</p>';
    });
    return;
  }

  const labels = room.hours.map((h) => hhmm(h.time));
  const target = data.assumptions.pm25_target;
  const grid = { color: "rgba(36,52,61,0.7)" };
  const ticks = { color: "#93a7b1", font: { size: 11 } };

  const pmConfig = {
    type: "line",
    data: {
      labels,
      datasets: [
        {
          label: "Indoor PM2.5",
          data: room.hours.map((h) => h.pm25_indoor),
          borderColor: "#35d6a4",
          backgroundColor: "rgba(53,214,164,0.14)",
          fill: true,
          tension: 0.3,
          pointRadius: 0,
          borderWidth: 2,
        },
        {
          label: "Outdoor PM2.5",
          data: room.hours.map((h) => h.pm25_outdoor),
          borderColor: "#93a7b1",
          borderDash: [5, 4],
          tension: 0.3,
          pointRadius: 0,
          borderWidth: 1.5,
        },
        {
          label: "Target",
          data: room.hours.map(() => target),
          borderColor: "rgba(239,106,91,0.85)",
          borderDash: [2, 3],
          pointRadius: 0,
          borderWidth: 1.2,
        },
      ],
    },
    options: {
      responsive: true,
      maintainAspectRatio: false,
      animation: false,
      interaction: { mode: "index", intersect: false },
      plugins: {
        legend: { labels: { color: "#93a7b1", boxWidth: 10, boxHeight: 10, font: { size: 11 } } },
        tooltip: { callbacks: { label: (ctx) => `${ctx.dataset.label}: ${ctx.parsed.y} µg/m³` } },
      },
      scales: {
        x: { grid, ticks: { ...ticks, maxTicksLimit: 12 } },
        y: { grid, ticks, beginAtZero: true, title: { display: true, text: "µg/m³", color: "#93a7b1" } },
      },
    },
  };

  const co2Config = {
    type: "line",
    data: {
      labels,
      datasets: [
        {
          label: "Indoor CO2",
          data: room.hours.map((h) => h.co2_indoor),
          borderColor: "#6fd3ff",
          backgroundColor: "rgba(111,211,255,0.12)",
          fill: true,
          tension: 0.3,
          pointRadius: 0,
          borderWidth: 2,
        },
        {
          label: "Target",
          data: room.hours.map(() => data.assumptions.co2_target),
          borderColor: "rgba(239,106,91,0.85)",
          borderDash: [2, 3],
          pointRadius: 0,
          borderWidth: 1.2,
        },
      ],
    },
    options: {
      responsive: true,
      maintainAspectRatio: false,
      animation: false,
      interaction: { mode: "index", intersect: false },
      plugins: {
        legend: { labels: { color: "#93a7b1", boxWidth: 10, boxHeight: 10, font: { size: 11 } } },
        tooltip: { callbacks: { label: (ctx) => `${ctx.dataset.label}: ${ctx.parsed.y} ppm` } },
      },
      scales: {
        x: { grid, ticks: { ...ticks, maxTicksLimit: 12 } },
        y: { grid, ticks, title: { display: true, text: "ppm", color: "#93a7b1" } },
      },
    },
  };

  if (state.charts.pm) state.charts.pm.destroy();
  if (state.charts.co2) state.charts.co2.destroy();
  state.charts.pm = new Chart($("#pm-chart"), pmConfig);
  state.charts.co2 = new Chart($("#co2-chart"), co2Config);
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
  if (window.Chart) Chart.defaults.color = "#93a7b1";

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

  buildPlan(false);
});