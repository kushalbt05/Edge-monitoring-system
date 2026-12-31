"use strict";

const el = id => document.getElementById(id);
const samples = new Map();
const demo = document.documentElement.hasAttribute("data-demo");
const clock = new Intl.DateTimeFormat(undefined, {timeStyle: "medium"});
let machines = [], events = [], health;
let snapshot = 0, newestAlert = null, paused = false, busy = false, failed = false;

function node(tag, text, className = "") {
  const element = document.createElement(tag);
  element.textContent = text;
  element.className = className;
  return element;
}

function recordReadings(now) {
  for (const machine of machines) {
    const points = samples.get(machine.machine_id) || [];
    const time = Date.parse(machine.updated_at);
    if (points.at(-1)?.time !== time) points.push({...machine, time});
    samples.set(machine.machine_id, points.filter(point => point.time >= now - 300000));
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
  const low = Math.min(...values) - pad, high = Math.max(...values) + pad;
  for (let i = 0; i < 4; i++) {
    const y = top + (bottom - top) * i / 3;
    ctx.strokeStyle = "#344044";
    ctx.beginPath(); ctx.moveTo(left, y); ctx.lineTo(right, y); ctx.stroke();
    ctx.fillStyle = "#a3b0b3";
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
  drawChart("temperature_c", "°C", "#65dec2", now);
  drawChart("pressure_bar", "bar", "#f1b966", now);
}

function renderFleet() {
  const isOnline = m => snapshot - Date.parse(m.updated_at) < 15000;
  el("online").textContent = machines.filter(isOnline).length + " / " + machines.length;
  el("messages").textContent = health.stats.messages_processed.toLocaleString();
  el("rejected").textContent = health.stats.messages_rejected.toLocaleString();
  el("total-alerts").textContent = health.stats.alerts_recorded.toLocaleString();
  el("broker").textContent = demo ? "Simulated telemetry" : health.mqtt.connected ? "●  MQTT connected" :
    health.mqtt.enabled ? "○  MQTT disconnected" : "○  MQTT disabled";
  const selected = el("machine").value;
  const options = machines.map(m => new Option(m.machine_id, m.machine_id));
  el("machine").replaceChildren(...(options.length ? options : [new Option("Awaiting machine", "")]));
  if (machines.some(m => m.machine_id === selected)) el("machine").value = selected;
  const rows = machines.map(m => {
    const row = document.createElement("tr");
    const online = isOnline(m);
    row.append(node("td", m.machine_id), node("td", online ? "● Online" : "○ Offline", online ? "good" : "warn"),
      node("td", online ? m.health : "Unknown", online ? {Healthy:"good", Warning:"warn", Critical:"bad"}[m.health] : ""),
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

function renderAlerts() {
  const rows = events.map(event => {
    const row = node("div", "", "event");
    row.append(node("b", event.machine_id), node("span", event.message),
      node("time", new Date(event.created_at).toLocaleString()));
    return row;
  });
  el("alerts").replaceChildren(...(rows.length ? rows : [node("p", "No critical alerts recorded", "empty")]));
  const fresh = events.filter(event => newestAlert !== null && event.id > newestAlert);
  if (fresh.length) {
    el("notice").textContent = "Critical alert · " + fresh[0].machine_id + " · " + fresh[0].message;
    el("notice").hidden = false;
  }
  newestAlert = events[0]?.id ?? 0;
}

function syncLabel() {
  const time = snapshot ? " · " + clock.format(snapshot) : "";
  el("sync").textContent = (failed ? "API unavailable" : paused ? "Paused" : "Live") + time;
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
      for (const machine of machines) {
        samples.set(machine.machine_id, health.history.filter(p => p.machine_id === machine.machine_id));
      }
    } else {
      [health, machines, events] = await Promise.all(
        ["/health", "/machines", "/alerts?severity=CRITICAL&limit=20"].map(readJson)
      );
      snapshot = Date.now();
      recordReadings(snapshot);
    }
    failed = false;
    renderFleet(); renderAlerts();
  } catch {
    failed = true;
    el("broker").textContent = demo ? "Simulation unavailable" : "○  Broker status unknown";
  } finally {
    busy = false; el("refresh").disabled = false; syncLabel();
  }
}

el("refresh").onclick = refresh;
el("pause").onclick = () => { paused = !paused; syncLabel(); if (!paused) refresh(); };
el("range").onchange = renderCharts;
el("machine").onchange = renderCharts;
window.addEventListener("resize", renderCharts);
refresh();
setInterval(() => { if (!paused && !document.hidden) refresh(); }, demo ? 3000 : 2000);
