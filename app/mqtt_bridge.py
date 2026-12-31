"""MQTT subscriber bridge that ingests telemetry, runs rules, and persists state/alerts."""

import json
import logging
import ssl
import uuid
from time import perf_counter
from typing import Optional

import paho.mqtt.client as mqtt

from app.config import Settings
from app.rules import EvaluationResult, process_raw_message
from app.storage import TelemetryStore

logger = logging.getLogger("telemetry.bridge")


class MQTTTelemetryBridge:
    """Connect the MQTT broker to the validation rules and configured telemetry store."""

    def __init__(self, settings: Settings, store: TelemetryStore) -> None:
        self.settings = settings
        self.store = store
        self.connected: bool = False
        self.messages_processed: int = 0
        self.messages_rejected: int = 0
        self.duplicates = 0
        self.late = 0
        self.processing_ms = None
        self._client: Optional[mqtt.Client] = None

    def start(self) -> None:
        """Start the MQTT client background network loop (non-blocking)."""
        if not self.settings.mqtt_enabled:
            logger.info("MQTT bridge disabled via configuration (MQTT_ENABLED=false).")
            return

        client = mqtt.Client(
            callback_api_version=mqtt.CallbackAPIVersion.VERSION2,
            client_id=("edge-" + uuid.uuid4().hex[:16] if self.settings.edge_cloud
                       else self.settings.mqtt_client_id),
        )
        if self.settings.edge_cloud:
            client.username_pw_set(self.settings.mqtt_username, self.settings.mqtt_password)
            client.tls_set_context(ssl.create_default_context())
        client.on_connect = self._on_connect
        client.on_disconnect = self._on_disconnect
        client.on_message = self._on_message
        client.reconnect_delay_set(min_delay=1, max_delay=30)

        self._client = client
        try:
            # connect_async allows the REST API to start even if Mosquitto is still booting.
            client.connect_async(self.settings.mqtt_host, self.settings.mqtt_port, keepalive=60)
            client.loop_start()
            logger.info(
                json.dumps(
                    {
                        "event": "mqtt_bridge_starting",
                        "host": self.settings.mqtt_host,
                        "port": self.settings.mqtt_port,
                        "topic": self.settings.mqtt_topic,
                    }
                )
            )
        except Exception as exc:
            logger.error("Failed to start MQTT bridge: %s", exc)

    def stop(self) -> None:
        """Gracefully stop the MQTT client loop and disconnect."""
        if self._client is not None:
            self._client.disconnect()
            self._client.loop_stop()
            self._client = None
            self.connected = False
            logger.info(json.dumps({"event": "mqtt_bridge_stopped"}))

    def _on_connect(self, client, userdata, flags, reason_code, properties) -> None:
        if reason_code == 0:
            self.connected = True
            client.subscribe(self.settings.mqtt_topic, qos=1)
            logger.info(
                json.dumps(
                    {
                        "event": "mqtt_connected",
                        "topic": self.settings.mqtt_topic,
                    }
                )
            )
        else:
            self.connected = False
            logger.warning(
                json.dumps(
                    {
                        "event": "mqtt_connect_failed",
                        "reason_code": str(reason_code),
                    }
                )
            )

    def _on_disconnect(self, client, userdata, disconnect_flags, reason_code, properties) -> None:
        self.connected = False
        logger.warning(
            json.dumps(
                {
                    "event": "mqtt_disconnected",
                    "reason_code": str(reason_code),
                }
            )
        )

    def _on_message(self, client, userdata, msg: mqtt.MQTTMessage) -> None:
        try:
            self.ingest_raw_payload(msg.payload, msg.topic)
        except Exception:
            # A transient PostgreSQL outage must not terminate the MQTT network thread.
            self.messages_rejected += 1
            logger.exception("Telemetry ingestion failed")

    def publish_simulation(self):
        from simulator.publisher import DEFAULT_MACHINES, generate_telemetry

        if self.connected and self._client:
            for machine in DEFAULT_MACHINES:
                topic = f"factory/{machine.line_id}/{machine.machine_id}/telemetry"
                self._client.publish(topic, json.dumps(generate_telemetry(machine)), qos=1)

    def ingest_raw_payload(self, raw_bytes: bytes, topic: str) -> EvaluationResult:
        """Core ingestion pipeline shared by live MQTT messages and demo/test endpoints."""
        start = perf_counter()
        result = process_raw_message(raw_bytes, topic, self.settings)
        outcome, result.alerts = self.store.ingest(
            result.payload, topic, result.alerts, raw_bytes, queue=bool(self.settings.cloud_sync_url)
        )
        self.processing_ms = round((perf_counter() - start) * 1000, 4)
        if outcome == "accepted":
            self.messages_processed += 1
        elif outcome == "duplicate":
            self.duplicates += 1
        elif outcome == "late":
            self.late += 1
        else:
            self.messages_rejected += 1
        logger.info("MQTT %s topic=%s alerts=%d latency_ms=%s", outcome, topic, len(result.alerts), self.processing_ms)
        return result
