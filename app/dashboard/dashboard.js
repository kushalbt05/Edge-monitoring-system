"use strict";

const el = id => document.getElementById(id);
const samples = new Map();
const localHistory = new Map();
const demo = document.documentElement.hasAttribute("data-demo");
const clock = new Intl.DateTimeFormat(undefined, {timeStyle: "medium"});
let machines = [], events = [], health;
let snapshot = 0, newestAlert = null, paused = false, busy = false, failed = false;

let notice = null;
let trials = [];
let baseMachines = [];
const limits = () => health?.temperature_limits ?? [75, 85];
const online = machine => snapshot - Date.parse(machine.updated_at) < 15000;
const detailId = () => new URLSearchParams(location.hash.slice(1)).get("machine");
const visibleMachines = () => machines.filter(m => !detailId() || m.machine_id === detailId());

function score(machine) {
  const points = samples.get(machine.machine_id) || [];
  if (!points.length || !online(machine)) return "—";
  return Math.round(100 * points.filter(p => p.healthy).length / points.length) + "%";
}

function node(tag, text, className = "") {
  const element = document.createElement(tag);
  element.textContent = text;
  element.className = className;
  return element;
}

function recordReadings(now) {
  for (const machine of machines) {
    const points = localHistory.get(machine.machine_id) || [];
    const time = Date.parse(machine.updated_at);
    if (points.at(-1)?.time !== time) points.push({...machine, time, healthy:machine.health === "Healthy"});
    localHistory.set(machine.machine_id, points.filter(point => point.time >= now - 300000));
  }
}

function drawChart(key, unit, color, now) {
  const canvas = el(key);
  const width = canvas.clientWidth, height = canvas.clientHeight;
  const ratio = window.devicePixelRatio || 1;
  canvas.width = width * ratio;
  canvas.height = height * ratio;
  const ctx = canvas.getContext("2d");
  ctx.scale(ratio, ratio);
  ctx.font = "11px system-ui";
  const duration = Number(el("range").value) * 1000;
  const start = now - duration;
  const points = (samples.get(el("machine").value) || []).filter(p => p.time >= start);
  const left = 44, right = width - 8, top = 10, bottom = height - 24;
  const values = points.map(p => p[key]);
  const pad = key === "temperature_c" ? 1 : 0.2;
  const style = getComputedStyle(document.documentElement);
  const thresholds = key === "temperature_c" ? limits() : [];
  const scale = [...values, ...thresholds];
  const low = Math.min(...scale) - pad, high = Math.max(...scale) + pad;
  for (let i = 0; i < 4; i++) {
    const y = top + (bottom - top) * i / 3;
    ctx.strokeStyle = style.getPropertyValue("--line");
    ctx.beginPath(); ctx.moveTo(left, y); ctx.lineTo(right, y); ctx.stroke();
    ctx.fillStyle = style.getPropertyValue("--muted");
    if (points.length) ctx.fillText((high - (high - low) * i / 3).toFixed(1), 0, y + 4);
  }
  ctx.fillText(clock.format(start), left, height - 3);
  ctx.textAlign = "right";
  ctx.fillText(clock.format(now), right, height - 3);
  ctx.textAlign = "left";
  if (!points.length) {
    ctx.fillText("Waiting for telemetry", left + 8, height / 2);
    return;
  }
  ctx.setLineDash([5, 4]);
  thresholds.forEach((value, index) => {
    const y = bottom - (bottom - top) * (value - low) / (high - low);
    ctx.strokeStyle = style.getPropertyValue(index ? "--red" : "--amber");
    ctx.beginPath();
    ctx.moveTo(left, y);
    ctx.lineTo(right, y);
    ctx.stroke();
  });
  ctx.setLineDash([]);
  let previous;
  ctx.strokeStyle = color; ctx.fillStyle = color; ctx.lineWidth = 2;
  for (const p of points) {
    const x = left + (right - left) * (p.time - start) / duration;
    const y = bottom - (bottom - top) * (p[key] - low) / (high - low);
    ctx.beginPath();
    if (previous && p.time - previous.time < 15000) {
      ctx.moveTo(previous.x, previous.y); ctx.lineTo(x, y); ctx.stroke();
    }
    ctx.beginPath(); ctx.arc(x, y, 2.5, 0, 2 * Math.PI); ctx.fill();
    previous = {x, y, time:p.time};
  }
  canvas.setAttribute("aria-label", key + " trend, latest " + values.at(-1) + " " + unit);
}

function renderCharts() {
  const machine = machines.find(m => m.machine_id === el("machine").value);
  el("temp").textContent = machine ? machine.temperature_c.toFixed(1) + " °C" : "—";
  el("press").textContent = machine ? machine.pressure_bar.toFixed(2) + " bar" : "—";
  const now = snapshot || Date.now();
  const style = getComputedStyle(document.documentElement);
  el("limits").replaceChildren(node("span", "Warning " + limits()[0] + " °C", "warn"),
    " · ", node("span", "Critical " + limits()[1] + " °C", "bad"));
  drawChart("temperature_c", "°C", style.getPropertyValue("--teal"), now);
  drawChart("pressure_bar", "bar", style.getPropertyValue("--amber"), now);
}

function renderFleet() {
  el("online").textContent = machines.filter(online).length + " / " + machines.length;
  el("messages").textContent = health.stats.messages_processed.toLocaleString();
  el("rejected").textContent = health.stats.messages_rejected.toLocaleString();
  el("total-alerts").textContent = health.stats.alerts_recorded.toLocaleString();
  el("broker").textContent = demo ? "Simulated telemetry" : health.mqtt.connected ? "●  MQTT connected" :
    health.mqtt.enabled ? "○  MQTT disconnected" : "○  MQTT disabled";
  const id = detailId();
  const fleet = visibleMachines();
  const selected = id || el("machine").value;
  document.querySelector("h1").textContent = id || "Fleet overview";
  document.title = document.querySelector("h1").textContent + " · Edge Monitor";
  el("back").hidden = !id;
  el("detail").hidden = !id;
  document.querySelector(".metrics").hidden = Boolean(id);
  el("machine").hidden = Boolean(id);
  el("filter").hidden = Boolean(id);
  el("csv").disabled = !fleet.length;
  el("simulate").disabled = !fleet.length || paused || Boolean(activeTrial());
  if (id) {
    const m = fleet[0];
    el("detail").textContent = m ? [
      online(m) ? m.health : "Offline", score(m) + " healthy samples",
      "Last reading " + new Date(m.updated_at).toLocaleString(),
      m.topic || "Simulated machine"
    ].join("  ·  ") : "Machine unavailable";
  }
  const options = fleet.map(m => new Option(m.machine_id, m.machine_id));
  el("machine").replaceChildren(...(options.length ? options : [new Option("Awaiting machine", "")]));
  if (fleet.some(m => m.machine_id === selected)) el("machine").value = selected;
  const previousFilter = el("filter").value;
  const ids = new Set([...machines, ...events].map(item => item.machine_id));
  el("filter").replaceChildren(new Option("All machines", ""), ...Array.from(ids, key => new Option(key, key)));
  if (ids.has(previousFilter)) el("filter").value = previousFilter;
  const rows = fleet.map(m => {
    const row = document.createElement("tr");
    const link = node("a", m.machine_id);
    link.href = "#machine=" + encodeURIComponent(m.machine_id);
    const name = document.createElement("td");
    name.append(link);
    row.append(name, node("td", online(m) ? "● Online" : "○ Offline", online(m) ? "good" : "warn"),
      node("td", online(m) ? m.health + " · " + score(m) : "Unknown",
        online(m) ? {Healthy:"good", Warning:"warn", Critical:"bad"}[m.health] : ""),
      node("td", m.status, m.status === "FAULT" ? "bad" : ""), node("td", m.temperature_c.toFixed(1) + " °C"),
      node("td", m.pressure_bar.toFixed(2) + " bar"), node("td", m.rpm.toLocaleString() + " rpm"),
      node("td", clock.format(Date.parse(m.updated_at))));
    return row;
  });
  if (!rows.length) {
    const cell = node("td", "Waiting for the first machine reading", "empty");
    cell.colSpan = 8;
    const row = document.createElement("tr"); row.append(cell); rows.push(row);
  }
  el("machines").replaceChildren(...rows);
  renderCharts();
}

function activeTrial() {
  return trials.find(trial => trial.end > snapshot);
}

function eventState(event) {
  if (event.end) {
    if (event.end > snapshot) return "Active";
    const current = baseMachines.find(m => m.machine_id === event.machine_id);
    if (!current || !online(current)) return "Simulation ended";
    return current.health === "Healthy" ? "Recovered" : "Simulation ended";
  }
  const machine = baseMachines.find(m => m.machine_id === event.machine_id);
  if (!machine || !online(machine)) return "Unknown";
  if (Date.parse(machine.updated_at) < Date.parse(event.created_at) - 100) return "Awaiting reading";
  const latest = events.find(item => item.machine_id === event.machine_id && item.rule === event.rule);
  const conditions = {
    HIGH_TEMPERATURE: machine.temperature_c >= event.threshold,
    HIGH_PRESSURE: machine.pressure_bar >= event.threshold,
    OVERSPEED_RPM: machine.rpm >= event.threshold,
    MACHINE_FAULT_STATUS: machine.status === "FAULT"
  };
  if (!(event.rule in conditions)) return "Recorded";
  if (conditions[event.rule] && latest && latest.id !== event.id) return "Historical";
  return conditions[event.rule] ? "Active" : "Recovered";
}

function filteredEvents() {
  const id = detailId() || el("filter").value;
  const severity = el("severity").value;
  return [...trials, ...events].filter(event =>
    (!id || event.machine_id === id) && (!severity || event.severity === severity)
  ).sort((a,b) => Date.parse(b.created_at) - Date.parse(a.created_at));
}

function renderAlerts() {
  const list = filteredEvents();
  const rows = list.map(event => {
    const row = node("div", "", "event");
    const state = eventState(event);
    const level = event.severity === "WARNING" ? "Warning" : "Critical";
    row.append(node("b", level + " · " + event.machine_id, level === "Warning" ? "warn" : "bad"),
      node("span", event.message), node("span", state, state === "Recovered" ? "good" : ""),
      node("time", new Date(event.created_at).toLocaleString()));
    return row;
  });
  el("summary").textContent = list.length + " matching events · " +
    (demo ? "Last 5 minutes" : "Latest 500 alerts") + " · Local time";
  const scroll = el("alerts").scrollTop;
  el("alerts").replaceChildren(...(rows.length ? rows : [node("p", "No matching alerts", "empty")]));
  el("alerts").scrollTop = scroll;
  const banner = activeTrial() || notice;
  el("notice").hidden = !banner || Boolean(detailId() && detailId() !== banner.machine_id);
  if (banner) {
    const state = eventState(banner);
    el("notice").classList.toggle("recovered", state === "Recovered");
    el("notice").textContent = [state, banner.machine_id, banner.message,
      new Date(banner.created_at).toLocaleString()].join(" · ");
  }
}

function present() {
  trials = trials.filter(t => snapshot - Date.parse(t.created_at) < 300000);
  const trial = activeTrial();
  if (notice && Date.parse(notice.created_at) < snapshot - 300000) notice = null;
  machines = baseMachines.map(machine => {
    if (machine.machine_id !== trial?.machine_id) return machine;
    return {...machine, ...trial.changes, health:"Critical", updated_at:new Date(snapshot).toISOString()};
  });
  for (const machine of machines) {
    const id = machine.machine_id;
    const points = demo ? health.history.filter(p => p.machine_id === id) : localHistory.get(id) || [];
    const simulated = trials.filter(t => t.machine_id === id);
    const original = points.filter(p => !simulated.some(t =>
      p.time >= Date.parse(t.created_at) && p.time < t.end));
    for (const t of simulated) {
      const start = Date.parse(t.created_at);
      for (let time = start; time <= snapshot && time < t.end; time += 3000) {
        original.push({...t.reading, time, simulated:true, healthy:false});
      }
    }
    samples.set(id, original.sort((a,b) => a.time - b.time));
  }
  el("simulation").textContent = trial ? "Simulating " + trial.machine_id + " · " +
    Math.ceil((trial.end - snapshot) / 1000) + "s remaining in this tab" :
    "Simulation affects the selected machine in this tab only.";
  renderFleet();
  renderAlerts();
}

function simulate() {
  const machine = baseMachines.find(m => m.machine_id === el("machine").value);
  if (!machine || activeTrial() || paused) return;
  const heat = el("scenario").value === "heat";
  const temperature = limits()[1] + 7;
  const changes = heat ? {temperature_c:temperature} : {status:"FAULT", rpm:0};
  const trial = {
    machine_id: machine.machine_id, changes, reading:{...machine, ...changes},
    severity:"CRITICAL", created_at:new Date(snapshot).toISOString(), end:snapshot + 12000,
    message:heat ? "Simulated overheating at " + temperature + " °C" : "Simulated machine failure"
  };
  trials.unshift(trial);
  notice = trial;
  present();
}

function syncLabel() {
  const time = snapshot ? " · " + clock.format(snapshot) : "";
  el("sync").textContent = (failed ? "API unavailable" : paused ? "Paused" : "Live") + time;
  el("simulate").disabled = paused || failed || !visibleMachines().length || Boolean(activeTrial());
  el("pause").textContent = paused ? "Resume live" : "Pause live";
  el("pause").setAttribute("aria-pressed", String(paused));
}

async function readJson(path) {
  const response = await fetch(path, {cache:"no-store", signal:AbortSignal.timeout(10000)});
  if (!response.ok) throw new Error(String(response.status));
  return response.json();
}

async function refresh() {
  if (busy) return;
  busy = true;
  el("refresh").disabled = true;
  try {
    if (demo) {
      health = await readJson("/api/snapshot");
      ({machines, events, now: snapshot} = health);

    } else {
      [health, machines, events] = await Promise.all(
        ["/health", "/machines", "/alerts?limit=500"].map(readJson)
      );
      snapshot = Date.now();
      recordReadings(snapshot);
    }
    failed = false;
    baseMachines = machines;
    const fresh = events.find(e => e.severity === "CRITICAL" && newestAlert !== null && e.id > newestAlert);
    if (fresh && !activeTrial()) notice = fresh;
    newestAlert = events[0]?.id ?? 0;
    present();
  } catch {
    failed = true;
    el("broker").textContent = demo ? "Simulation unavailable" : "○  Broker status unknown";
  } finally {
    busy = false; el("refresh").disabled = false; syncLabel();
  }
}

function downloadReport() {
  const rows = [["Machine", "Last reading (UTC)", "Connection", "Health", "Healthy samples",
    "Status", "Temperature C", "Pressure bar", "RPM", "Simulation"]];
  for (const m of visibleMachines()) {
    rows.push([m.machine_id, m.updated_at, online(m) ? "Online" : "Offline",
      online(m) ? m.health : "Unknown", score(m), m.status, m.temperature_c, m.pressure_bar, m.rpm,
      activeTrial()?.machine_id === m.machine_id ? "Scenario" : demo ? "Demo" : "Telemetry"]);
  }
  function quote(value) {
    let text = String(value);
    if (typeof value === "string" && /^\s*[=+@-]/.test(text)) text = "'" + text;
    return '"' + text.replaceAll('"', '""') + '"';
  }
  const csv = rows.map(row => row.map(quote).join(",")).join("\r\n");
  const link = document.createElement("a");
  link.download = "machine-report-" + snapshot + ".csv";
  link.href = URL.createObjectURL(new Blob([csv], {type:"text/csv;charset=utf-8"}));
  link.click();
  setTimeout(() => URL.revokeObjectURL(link.href), 1000);
}

function applyTheme(light) {
  document.documentElement.classList.toggle("light", light);
  el("theme").textContent = light ? "Dark mode" : "Light mode";
  renderCharts();
}

el("theme").onclick = () => {
  const light = !document.documentElement.classList.contains("light");
  applyTheme(light);
  localStorage.setItem("theme", light ? "light" : "dark");
};
el("csv").onclick = downloadReport;
el("simulate").onclick = simulate;
function changeFilter() {
  el("alerts").scrollTop = 0;
  renderAlerts();
}
el("filter").onchange = changeFilter;
el("severity").onchange = changeFilter;
window.addEventListener("hashchange", () => {
  if (health) present();
  window.scrollTo(0, 0);
});
el("refresh").onclick = refresh;
el("pause").onclick = () => { paused = !paused; syncLabel(); if (!paused) refresh(); };
el("range").onchange = renderCharts;
el("machine").onchange = renderCharts;
window.addEventListener("resize", renderCharts);
applyTheme(localStorage.getItem("theme") === "light");
refresh();
setInterval(() => { if (!paused && !document.hidden) refresh(); }, demo ? 3000 : 2000);
