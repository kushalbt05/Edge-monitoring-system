"""REST API endpoints for inspecting machine telemetry, alerts, and bridge health."""

from datetime import datetime, timedelta, timezone
from secrets import compare_digest
from typing import Literal
import json
from typing import List, Optional

from fastapi import APIRouter, Body, HTTPException, Query, Request

from app.config import Settings
from app.models import AlertEvent, AlertSeverity, MachineReading, MachineState, SimulateAlertRequest, TelemetryPayload
from app.rules import evaluate_thresholds

router = APIRouter()


@router.get("/health", tags=["System"])
def health(request: Request) -> dict:
    """Return service health, MQTT broker connectivity, and ingestion counters."""
    store = request.app.state.store
    bridge = request.app.state.bridge
    settings = request.app.state.settings
    return {
        "status": "ok",
        "read_only": settings.public_dashboard,
        "temperature_limits": [settings.temp_warning_c, settings.temp_critical_c],
        "sync": {**request.app.state.sync, "pending": store.pending_count()},
        "processing_ms": bridge.processing_ms,
        "mqtt": {
            "enabled": settings.mqtt_enabled,
            "connected": bridge.connected,
            "broker": f"{settings.mqtt_host}:{settings.mqtt_port}",
            "topic": settings.mqtt_topic,
        },
        "stats": {
            "machines_tracked": store.count_machines(),
            "alerts_recorded": store.count_alerts(),
            "messages_processed": bridge.messages_processed,
            "duplicates": bridge.duplicates,
            "late": bridge.late,
            "messages_rejected": bridge.messages_rejected,
        },
    }


@router.get("/ready", tags=["System"])
def ready(request: Request):
    state = request.app.state
    if state.settings.mqtt_enabled and not state.bridge.connected:
        raise HTTPException(503, "Waiting for MQTT")
    return {"machines": state.store.count_machines()}


def _reading(machine: MachineState, settings: Settings) -> MachineReading:
    payload = TelemetryPayload.model_validate(machine, from_attributes=True)
    alerts = evaluate_thresholds(payload, machine.topic, settings)
    health = "Healthy"
    if any(alert.severity == AlertSeverity.CRITICAL for alert in alerts):
        health = "Critical"
    elif alerts:
        health = "Warning"
    return MachineReading(**machine.model_dump(), health=health)


@router.get("/machines", response_model=List[MachineReading], tags=["Telemetry"])
def list_machines(request: Request) -> List[MachineReading]:
    """Return the latest recorded telemetry and operational status for every machine."""
    return [_reading(machine, request.app.state.settings) for machine in request.app.state.store.list_machines()]


@router.get("/machines/{machine_id}", response_model=MachineReading, tags=["Telemetry"])
def get_machine(machine_id: str, request: Request) -> MachineReading:
    """Return the latest state for a single machine by ID."""
    machine = request.app.state.store.get_machine(machine_id)
    if machine is None:
        raise HTTPException(status_code=404, detail=f"Machine '{machine_id}' not found.")
    return _reading(machine, request.app.state.settings)


@router.get("/alerts", response_model=List[AlertEvent], tags=["Alerts"])
def list_alerts(
    request: Request,
    limit: int = Query(default=50, ge=1, le=500),
    machine_id: Optional[str] = Query(default=None),
    severity: Optional[AlertSeverity] = Query(default=None),
) -> List[AlertEvent]:
    """Return recent threshold breach and validation alerts, newest first."""
    return request.app.state.store.list_alerts(
        limit=limit, machine_id=machine_id, severity=severity
    )


@router.post("/simulate/alert", tags=["Demo"])
def simulate_alert(body: SimulateAlertRequest, request: Request) -> dict:
    """Inject a synthetic telemetry payload through the live validation/rules pipeline.

    Useful for demos and smoke testing without waiting for a real threshold spike.
    """
    bridge = request.app.state.bridge
    topic = f"factory/line1/{body.machine_id}/telemetry"
    payload_dict = {
        "machine_id": body.machine_id,
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "temperature_c": body.temperature_c,
        "pressure_bar": body.pressure_bar,
        "status": body.status.value,
        "rpm": body.rpm,
    }
    raw = json.dumps(payload_dict).encode("utf-8")
    result = bridge.ingest_raw_payload(raw, topic)

    return {
        "ingested": result.is_valid,
        "topic": topic,
        "alerts_triggered": [alert.model_dump() for alert in result.alerts],
    }


@router.get("/history")
def history(request: Request, machine_id: Optional[str] = None,
            minutes: int = Query(5, ge=1, le=43200), limit: int = Query(1000, ge=1, le=10000)):
    since = datetime.now(timezone.utc) - timedelta(minutes=minutes)
    return request.app.state.store.history(since, machine_id, limit)


@router.post("/alerts/{alert_id}/{action}")
def track_alert(request: Request, alert_id: int, action: Literal["acknowledge", "resolve"]):
    alert = request.app.state.store.track_alert(alert_id, action)
    if alert is None:
        raise HTTPException(404, "Alert not found")
    return alert


@router.post("/sync")
def receive(request: Request, batch: list[TelemetryPayload] = Body(min_length=1, max_length=100)):
    token = request.app.state.settings.receiver_token
    if not token or not compare_digest(request.headers.get("authorization", ""), "Bearer " + token):
        raise HTTPException(403, "Receiver disabled or invalid token")
    if any("timestamp" not in item.model_fields_set for item in batch):
        raise HTTPException(422, "A stable timestamp is required for synchronization")
    request.app.state.store.replicate(batch)
    return {"accepted": len(batch)}
