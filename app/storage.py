"""SQLite storage layer for latest machine states and alert history."""

from datetime import datetime, timezone
import sqlite3
from hashlib import sha256
import time
import threading
from typing import List, Optional

from app.models import AlertEvent, AlertSeverity, MachineState, TelemetryPayload


class TelemetryStore:
    """Thread-safe SQLite repository used by both the MQTT worker and FastAPI routes."""

    def __init__(self, db_path: str = "telemetry.db") -> None:
        self.db_path = db_path
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(db_path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._init_schema()

    def _init_schema(self) -> None:
        with self._lock, self._conn:
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS machine_state (
                    machine_id TEXT PRIMARY KEY,
                    topic TEXT NOT NULL,
                    timestamp TEXT NOT NULL,
                    temperature_c REAL NOT NULL,
                    pressure_bar REAL NOT NULL,
                    status TEXT NOT NULL,
                    rpm REAL NOT NULL,
                    updated_at TEXT NOT NULL
                )
                """
            )
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS alerts (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    machine_id TEXT NOT NULL,
                    topic TEXT NOT NULL,
                    rule TEXT NOT NULL,
                    severity TEXT NOT NULL,
                    message TEXT NOT NULL,
                    value REAL,
                    threshold REAL,
                    created_at TEXT NOT NULL
                )
                """
            )
            self._conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_alerts_created_at ON alerts (id DESC)"
            )

            columns = {row[1] for row in self._conn.execute("PRAGMA table_info(alerts)")}
            for column in ("acknowledged_at", "resolved_at"):
                if column not in columns:
                    self._conn.execute(f"ALTER TABLE alerts ADD COLUMN {column} TEXT")
            self._conn.executescript("""
                CREATE TABLE IF NOT EXISTS readings (
                    id INTEGER PRIMARY KEY, machine_id TEXT, timestamp TEXT, topic TEXT,
                    payload TEXT, healthy INTEGER, pending INTEGER, UNIQUE(machine_id, timestamp)
                );
                CREATE INDEX IF NOT EXISTS readings_pending ON readings(id) WHERE pending=1;
                CREATE INDEX IF NOT EXISTS readings_time ON readings(timestamp);
                CREATE TABLE IF NOT EXISTS recent_messages (digest TEXT PRIMARY KEY, seen REAL);
                CREATE TABLE IF NOT EXISTS replica (
                    machine_id TEXT, timestamp TEXT, payload TEXT, PRIMARY KEY(machine_id, timestamp)
                );
            """)

    @staticmethod
    def utc(value: datetime) -> str:
        if value.tzinfo is None:
            value = value.replace(tzinfo=timezone.utc)
        return value.astimezone(timezone.utc).isoformat(timespec="microseconds")

    def ingest(self, payload, topic, alerts, raw, queue=False):
        """Commit history, latest state, alerts and the outbox flag together."""
        with self._lock, self._conn:
            self._conn.execute("BEGIN IMMEDIATE")
            if payload is None or "timestamp" not in payload.model_fields_set:
                # Invalid and legacy messages have no reliable event identity.
                digest = sha256(topic.encode() + b"\x00" + raw).hexdigest()
                now = time.time()
                self._conn.execute("DELETE FROM recent_messages WHERE seen < ?", (now - 2,))
                if not self._conn.execute("INSERT OR IGNORE INTO recent_messages VALUES (?,?)",
                                          (digest, now)).rowcount:
                    return "duplicate", []
            if payload is None:
                return "rejected", self._insert_alerts(alerts)
            stamp = self.utc(payload.timestamp)
            machine = payload.machine_id
            latest = self._conn.execute("SELECT timestamp FROM machine_state WHERE machine_id=?",
                                        (machine,)).fetchone()
            previous = self.utc(datetime.fromisoformat(latest[0])) if latest else None
            inserted = self._conn.execute(
                """INSERT OR IGNORE INTO readings(machine_id,timestamp,topic,payload,healthy,pending)
                   VALUES (?,?,?,?,?,?)""",
                (machine, stamp, topic, payload.model_dump_json(), not alerts, queue and previous != stamp),
            )
            if not inserted.rowcount or previous == stamp:
                return "duplicate", []
            if previous and stamp < previous:
                return "late", []
            self._conn.execute(
                """INSERT OR REPLACE INTO machine_state
                   (machine_id,topic,timestamp,temperature_c,pressure_bar,status,rpm,updated_at)
                   VALUES (?,?,?,?,?,?,?,?)""",
                (machine, topic, stamp, payload.temperature_c, payload.pressure_bar,
                 payload.status.value, payload.rpm, datetime.now(timezone.utc).isoformat()),
            )
            return "accepted", self._insert_alerts(alerts)

    def upsert_machine_state(self, payload: TelemetryPayload, topic: str) -> MachineState:
        self.ingest(payload, topic, [], payload.model_dump_json().encode())
        return self.get_machine(payload.machine_id)

    def history(self, since, machine_id=None, limit=1000):
        query = "SELECT payload, healthy, timestamp FROM readings WHERE timestamp >= ?"
        params = [self.utc(since)]
        if machine_id:
            query += " AND machine_id=?"
            params.append(machine_id)
        with self._lock:
            rows = self._conn.execute(query + " ORDER BY timestamp DESC LIMIT ?", (*params, limit)).fetchall()
        return [dict(TelemetryPayload.model_validate_json(row[0]).model_dump(mode="json"),
                     healthy=bool(row[1]), time=int(datetime.fromisoformat(row[2]).timestamp()*1000))
                for row in reversed(rows)]

    def track_alert(self, alert_id, action):
        now = datetime.now(timezone.utc).isoformat()
        with self._lock, self._conn:
            self._conn.execute("UPDATE alerts SET acknowledged_at=COALESCE(acknowledged_at,?) WHERE id=?",
                               (now, alert_id))
            if action == "resolve":
                self._conn.execute("UPDATE alerts SET resolved_at=COALESCE(resolved_at,?) WHERE id=?",
                                   (now, alert_id))
            row = self._conn.execute("SELECT * FROM alerts WHERE id=?", (alert_id,)).fetchone()
            return AlertEvent(**dict(row)) if row else None

    def pending(self):
        with self._lock:
            return self._conn.execute("SELECT id,payload FROM readings WHERE pending=1 ORDER BY id LIMIT 100").fetchall()

    def mark_sent(self, rows):
        with self._lock, self._conn:
            self._conn.executemany("UPDATE readings SET pending=0 WHERE id=?", [(row[0],) for row in rows])

    def pending_count(self):
        with self._lock:
            return self._conn.execute("SELECT COUNT(*) FROM readings WHERE pending=1").fetchone()[0]

    def replicate(self, batch):
        with self._lock, self._conn:
            self._conn.executemany("INSERT OR IGNORE INTO replica VALUES (?,?,?)",
                                   [(m.machine_id, self.utc(m.timestamp), m.model_dump_json()) for m in batch])

    def add_alerts(self, alerts: List[AlertEvent]) -> List[AlertEvent]:
        with self._lock, self._conn:
            return self._insert_alerts(alerts)

    def _insert_alerts(self, alerts):
        stored = []
        for alert in alerts:
            cursor = self._conn.execute(
                """
                INSERT INTO alerts (
                    machine_id, topic, rule, severity, message, value, threshold, created_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    alert.machine_id,
                    alert.topic,
                    alert.rule,
                    alert.severity.value,
                    alert.message,
                    alert.value,
                    alert.threshold,
                    alert.created_at,
                ),
            )
            stored.append(alert.model_copy(update={"id": cursor.lastrowid}))
        return stored

    def list_machines(self) -> List[MachineState]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM machine_state ORDER BY machine_id ASC"
            ).fetchall()
        return [MachineState(**dict(row)) for row in rows]

    def get_machine(self, machine_id: str) -> Optional[MachineState]:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM machine_state WHERE machine_id = ?", (machine_id,)
            ).fetchone()
        return MachineState(**dict(row)) if row else None

    def list_alerts(
        self,
        limit: int = 50,
        machine_id: Optional[str] = None,
        severity: Optional[AlertSeverity] = None,
    ) -> List[AlertEvent]:
        query = "SELECT * FROM alerts WHERE 1=1"
        params: list = []

        if machine_id:
            query += " AND machine_id = ?"
            params.append(machine_id)
        if severity:
            query += " AND severity = ?"
            params.append(severity.value)

        query += " ORDER BY id DESC LIMIT ?"
        params.append(limit)

        with self._lock:
            rows = self._conn.execute(query, params).fetchall()

        return [AlertEvent(**dict(row)) for row in rows]

    def count_machines(self) -> int:
        with self._lock:
            row = self._conn.execute("SELECT COUNT(*) AS cnt FROM machine_state").fetchone()
        return int(row["cnt"])

    def count_alerts(self) -> int:
        with self._lock:
            row = self._conn.execute("SELECT COUNT(*) AS cnt FROM alerts").fetchone()
        return int(row["cnt"])

    def close(self) -> None:
        with self._lock:
            self._conn.close()
