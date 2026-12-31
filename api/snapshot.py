"""Read-only portfolio simulation with a reproducible five-minute window."""

from datetime import datetime, timezone
from pathlib import Path
from random import Random
from time import perf_counter, time

from fastapi import Body, FastAPI, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles

from app.config import Settings
from app.models import TelemetryPayload
from app.rules import evaluate_thresholds
from simulator.publisher import DEFAULT_MACHINES, generate_telemetry

app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
app.add_middleware(
    CORSMiddleware, allow_origins=["http://127.0.0.1:8000", "http://localhost:8000"],
    allow_methods=["POST"], allow_headers=["Content-Type"],
)
settings = Settings(mqtt_enabled=False)
dashboard = Path(__file__).resolve().parents[1] / "app" / "dashboard"


@app.get("/", response_class=HTMLResponse)
def home():
    html = (dashboard / "index.html").read_text(encoding="utf-8")
    return (html.replace("<html lang=", "<html data-demo lang=")
            .replace("Operations / Telemetry", "Portfolio demo · Last 5 minutes")
            .replace("Checking broker…", "Simulated telemetry"))


@app.get("/api/snapshot")
def snapshot(response: Response):
    response.headers["Cache-Control"] = "public, max-age=0, s-maxage=2"
    start = perf_counter()
    now = int(time())
    tick = now // 3
    machines, events, history = [], [], []
    # A stable seed lets separate requests and visitors see the same factory.
    for step in range(tick - 99, tick + 1):
        timestamp = datetime.fromtimestamp(step * 3, timezone.utc).isoformat()
        for index, machine in enumerate(DEFAULT_MACHINES):
            key = step * len(DEFAULT_MACHINES) + index
            reading = generate_telemetry(machine, rng=Random(key))
            reading["timestamp"] = timestamp
            topic = f"factory/{machine.line_id}/{machine.machine_id}/telemetry"
            alerts = evaluate_thresholds(TelemetryPayload(**reading), topic, settings)
            history.append({
                "machine_id": machine.machine_id,
                "time": step * 3000,
                "healthy": not alerts,
                "temperature_c": reading["temperature_c"],
                "pressure_bar": reading["pressure_bar"],
            })
            for offset, alert in enumerate(alerts):
                events.append({**alert.model_dump(), "id": key * 10 + offset, "created_at": timestamp})
            if step == tick:
                status = "Healthy"
                if alerts:
                    status = "Critical" if any(a.severity.value == "CRITICAL" for a in alerts) else "Warning"
                machines.append({**reading, "updated_at": timestamp, "health": status})

    events.reverse()
    return {
        "processing_ms": round((perf_counter() - start) * 1000, 4),
        "now": now * 1000,
        "machines": machines,
        "events": events,
        "temperature_limits": [settings.temp_warning_c, settings.temp_critical_c],
        "history": history,
        "stats": {"messages_processed": len(history), "messages_rejected": 0, "alerts_recorded": len(events)},
    }


@app.post("/api/benchmark")
def benchmark(values: list[float] = Body(min_length=1, max_length=1000)):
    """Count the same 85-degree threshold crossings as the browser."""
    start = perf_counter()
    count = sum(value >= 85 for value in values)
    return {"count": count, "compute_ms": (perf_counter() - start) * 1000}


app.mount("/", StaticFiles(directory=dashboard))
