"use strict";

const benchmarkButton = document.getElementById("benchmark");
const output = id => document.getElementById(id);
const median = values => values.slice().sort((a, b) => a - b)[Math.floor(values.length / 2)];

function measureEdge(values) {
  // Repeat short workloads to exceed the browser clock's resolution.
  let count = 0;
  let repeats = 0;
  const start = performance.now();
  do {
    count = 0;
    for (const temperature of values) {
      if (temperature >= 85) count++;
    }
    repeats++;
  } while (performance.now() - start < 8);
  return {count, ms: (performance.now() - start) / repeats};
}

function displayTime(id, time, maximum) {
  const bar = document.createElement("progress");
  bar.max = maximum;
  bar.value = time;
  bar.setAttribute("aria-label", id);
  output(id).replaceChildren(time.toFixed(4) + " ms", bar);
}

benchmarkButton.onclick = async () => {
  benchmarkButton.disabled = true;
  const values = Array.from({length:1000}, () => Math.floor(Math.random() * 500 + 550) / 10);
  const body = JSON.stringify(values);
  const trials = Array.from({length:5}, () => measureEdge(values));
  const edge = median(trials.map(t => t.ms));
  output("edge-time").textContent = output("edge-cpu").textContent = edge.toFixed(4) + " ms";
  for (const id of ["cloud-time", "cloud-cpu", "cloud-bytes"]) output(id).textContent = "—";
  const elapsed = [], compute = [];
  try {
    for (let i = 0; i < trials.length; i++) {
      output("result").textContent = "Measuring cloud round trip " + (i + 1) + " of 5…";
      const start = performance.now();
      const endpoint = location.hostname.endsWith(".onrender.com") ? "/api/benchmark" :
        "https://edge-monitor-kushalbt05.vercel.app/api/benchmark";
      const response = await fetch(endpoint, {
        method:"POST", headers:{"Content-Type":"application/json"}, body, signal:AbortSignal.timeout(8000)
      });
      if (!response.ok) throw new Error("Cloud returned HTTP " + response.status);
      const result = await response.json();
      elapsed.push(performance.now() - start);
      if (result.count !== trials[i].count || !Number.isFinite(result.compute_ms)) {
        throw new Error("Cloud result failed validation");
      }
      compute.push(result.compute_ms);
    }
    const cloud = median(elapsed);
    const maximum = Math.max(edge, cloud);
    displayTime("edge-time", edge, maximum);
    displayTime("cloud-time", cloud, maximum);
    output("cloud-cpu").textContent = median(compute).toFixed(4) + " ms";
    output("cloud-bytes").textContent = new TextEncoder().encode(body).length + " B";
    output("result").textContent = "Both counted " + trials[0].count + " hot readings. Edge elapsed time was " +
      Math.abs(cloud - edge).toFixed(3) + " ms " + (cloud >= edge ? "lower" : "higher") +
      " per batch. Five-trial medians include network time for cloud requests. Bytes exclude headers.";
  } catch (error) {
    output("result").textContent = "Only the browser result is available. " + error.message;
  } finally {
    benchmarkButton.disabled = false;
  }
};
