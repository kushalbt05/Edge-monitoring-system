"""Integration check using only the disposable Postgres and TLS broker in CI."""

from datetime import datetime, timedelta, timezone
import json
import os
import time

from fastapi.testclient import TestClient
import pytest

from app.config import Settings
from app.main import create_app


def test_cloud_refuses_missing_credentials():
    with pytest.raises(ValueError, match="Cloud mode"):
        with TestClient(create_app(Settings(edge_cloud=True, public_dashboard=True, mqtt_password=""))):
            pass


@pytest.mark.skipif(not os.getenv("EDGE_TEST_POSTGRES"), reason="Requires isolated CI services")
def test_mqtt_postgres_restart(monkeypatch):
    from app import postgres

    # The disposable loopback database has no TLS. Production always verifies TLS.
    store = postgres.PostgresStore
    monkeypatch.setattr(postgres, "PostgresStore", lambda url, cloud: store(url))
    settings = Settings(
        public_dashboard=True, edge_cloud=True, database_url=os.environ["EDGE_TEST_POSTGRES"],
        mqtt_host="localhost", mqtt_port=8883, mqtt_username="simulator", mqtt_password="ci-only",
    )
    with TestClient(create_app(settings)) as client:
        for _ in range(60):
            if client.get("/health").json()["stats"]["machines_tracked"] == 3:
                break
            time.sleep(0.25)
        assert len(client.get("/machines").json()) == 3
        assert client.get("/ready").status_code == 200
        bridge = client.app.state.bridge
        now = datetime.now(timezone.utc)
        for stamp in (now, now, now - timedelta(seconds=2)):
            data = dict(machine_id="test", temperature_c=92, pressure_bar=5, rpm=3000,
                        timestamp=stamp.isoformat(), status="RUNNING")
            bridge.ingest_raw_payload(json.dumps(data).encode(), "factory/test/test/telemetry")
        assert bridge.duplicates == bridge.late == 1
        assert client.post("/simulate/alert", json={}).status_code == 405
        assert client.post("/api/benchmark", json=[84, 85]).json()["count"] == 1
    with TestClient(create_app(settings)) as client:
        assert len(client.get("/alerts?machine_id=test&severity=CRITICAL").json()) == 1
        assert len(client.get("/history?machine_id=test").json()) == 2
        assert client.get("/machines/test").json()["health"] == "Critical"
