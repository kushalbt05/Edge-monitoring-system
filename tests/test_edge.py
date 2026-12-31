"""Regression coverage for durable edge state and the public demo."""

import asyncio
import json
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

import httpx
import pytest
from fastapi.testclient import TestClient

from api.snapshot import app as demo
from app.config import Settings
from app.main import create_app
from app.models import TelemetryPayload
from app.mqtt_bridge import MQTTTelemetryBridge
from app.storage import TelemetryStore
from app.sync import deliver, validate_destination

TOPIC = "factory/line/test/telemetry"


def message(stamp, temperature=92):
    return json.dumps(dict(machine_id="test", timestamp=stamp.isoformat(), temperature_c=temperature,
                           pressure_bar=6, status="RUNNING", rpm=1500)).encode()


def test_parallel_replay_late_and_restart(tmp_path):
    path = str(tmp_path / "edge.db")
    now = datetime.now(timezone.utc)
    store = TelemetryStore(path)
    bridge = MQTTTelemetryBridge(Settings(), store)
    with ThreadPoolExecutor(4) as pool:
        list(pool.map(lambda _: bridge.ingest_raw_payload(message(now), TOPIC), range(8)))
    assert store.count_alerts() == 1
    store.close()
    store = TelemetryStore(path)
    bridge = MQTTTelemetryBridge(Settings(), store)
    bridge.ingest_raw_payload(message(now.astimezone(timezone(timedelta(hours=5)))), TOPIC)
    bridge.ingest_raw_payload(message(now - timedelta(seconds=1), 98), TOPIC)
    assert (bridge.duplicates, bridge.late) == (1, 1)
    assert store.get_machine("test").temperature_c == 92
    assert store.count_alerts() == 1
    assert len(store.history(now - timedelta(minutes=1))) == 2
    assert bridge.processing_ms >= 0
    store.close()


def test_alert_tracking_and_history(tmp_path):
    settings = Settings(db_path=str(tmp_path / "state.db"), mqtt_enabled=False)
    with TestClient(create_app(settings)) as client:
        client.post("/simulate/alert", json={}).raise_for_status()
        assert client.get("/history?machine_id=CNC-01").json()[0]["healthy"] is False
        first = client.post("/alerts/1/acknowledge").json()
        assert first["acknowledged_at"] and not first["resolved_at"]
        resolved = client.post("/alerts/1/resolve").json()
        assert resolved["acknowledged_at"] == first["acknowledged_at"]
        assert resolved["resolved_at"]
        assert client.post("/alerts/999/resolve").status_code == 404
    with TestClient(create_app(settings)) as client:
        assert client.post("/alerts/1/resolve").json() == resolved


def test_sync_retries_after_restart(tmp_path):
    settings = Settings(cloud_sync_url="https://receiver.test/sync", cloud_sync_token="test")
    path = str(tmp_path / "queue.db")
    store = TelemetryStore(path)
    MQTTTelemetryBridge(settings, store).ingest_raw_payload(message(datetime.now(timezone.utc)), TOPIC)
    store.close()
    store = TelemetryStore(path)
    remote = create_app(Settings(mqtt_enabled=False, db_path=":memory:", receiver_token="test",
                                 cloud_sync_url=""))

    async def exercise():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=remote)) as client:
            assert (await client.post(settings.cloud_sync_url, json=[json.loads(store.pending()[0][1])])).status_code == 403
            # Simulate losing the response after the server writes the first batch.
            remote.state.store.replicate([remote_payload])
            assert await deliver(store, client, settings)
            assert not await deliver(store, client, settings)
            assert remote.state.store._conn.execute("SELECT count(*) FROM replica").fetchone()[0] == 1

    remote_payload = TelemetryPayload.model_validate_json(store.pending()[0][1])
    with TestClient(remote):
        asyncio.run(exercise())
    assert store.pending_count() == 0
    store.close()
    with pytest.raises(ValueError):
        validate_destination("http://receiver.test/sync", "test")


def test_benchmark_and_public_limits():
    with TestClient(demo) as client:
        result = client.post("/api/benchmark", json=[84.9, 85, 92]).json()
        assert result["count"] == 2 and result["compute_ms"] >= 0
        assert client.post("/api/benchmark", json=[70] * 1001).status_code == 422
        assert client.get("/api/snapshot").json()["processing_ms"] > 0
