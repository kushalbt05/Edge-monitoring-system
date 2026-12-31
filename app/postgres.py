"""Postgres storage for the read-only hosted dashboard."""

from datetime import datetime, timezone
from hashlib import sha256
from pathlib import Path
import threading
from time import monotonic

import psycopg
from psycopg.types.json import Jsonb

from app.models import AlertEvent, MachineState
from app.storage import TelemetryStore


class PostgresStore:
    def __init__(self, url, cloud=False):
        self.url = url
        self.options = {}
        if cloud:
            host = psycopg.conninfo.conninfo_to_dict(url).get("host", "")
            root = "system"
            if host.endswith(".pooler.supabase.com"):
                # https://supabase-downloads.s3-ap-southeast-1.amazonaws.com/prod/ssl/prod-ca-2021.crt
                root = str(Path(__file__).resolve().parents[1] / "deploy" / "supabase-root.crt")
            self.options = {"sslmode": "verify-full", "sslrootcert": root}
        self.lock = threading.Lock()
        self.connection = None
        self.cleanup_at = 0
        self.cache = {}
        with self.db().transaction():
            self.db().execute("""
                CREATE SCHEMA IF NOT EXISTS edge_monitor;
                REVOKE ALL ON SCHEMA edge_monitor FROM PUBLIC;
                CREATE TABLE IF NOT EXISTS edge_monitor.samples (
                    machine text NOT NULL, stamp timestamptz NOT NULL,
                    reading jsonb NOT NULL, healthy boolean NOT NULL,
                    received timestamptz NOT NULL DEFAULT now(),
                    PRIMARY KEY(machine,stamp)
                );
                CREATE INDEX IF NOT EXISTS sample_time ON edge_monitor.samples(stamp);
                CREATE TABLE IF NOT EXISTS edge_monitor.events (
                    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
                    event jsonb NOT NULL, received timestamptz NOT NULL DEFAULT now()
                );
                CREATE TABLE IF NOT EXISTS edge_monitor.recent (
                    digest text PRIMARY KEY, received timestamptz NOT NULL DEFAULT now()
                );
            """)

    def db(self):
        if self.connection is None or self.connection.closed:
            self.connection = psycopg.connect(self.url, autocommit=True, connect_timeout=8,
                                              prepare_threshold=None, **self.options)
        return self.connection

    def close(self):
        with self.lock:
            self.connection.close()

    def ingest(self, payload, topic, alerts, raw, queue=False):
        with self.lock:
            db = self.db()
            with db.transaction():
                if monotonic() >= self.cleanup_at:
                    db.execute("DELETE FROM edge_monitor.samples WHERE received < now() - interval '48 hours'")
                    db.execute("DELETE FROM edge_monitor.events WHERE received < now() - interval '48 hours'")
                    db.execute("DELETE FROM edge_monitor.recent WHERE received < now() - interval '2 seconds'")
                    self.cleanup_at = monotonic() + 600
                if payload is None or "timestamp" not in payload.model_fields_set:
                    digest = sha256(topic.encode() + b"\x00" + raw).hexdigest()
                    inserted = db.execute("""
                        INSERT INTO edge_monitor.recent VALUES (%s, now())
                        ON CONFLICT(digest) DO UPDATE SET received=now()
                        WHERE recent.received < now() - interval '2 seconds'
                    """, (digest,))
                    if not inserted.rowcount:
                        return "duplicate", []
                if payload is not None:
                    result = self._record(db, payload, topic, not alerts)
                    if result != "accepted":
                        return result, []
                stored = []
                for alert in alerts:
                    row = db.execute("INSERT INTO edge_monitor.events(event) VALUES (%s) RETURNING id",
                                     (Jsonb(alert.model_dump(mode="json")),)).fetchone()
                    stored.append(alert.model_copy(update={"id": row[0]}))
            self.cache.clear()
            return ("accepted" if payload is not None else "rejected"), stored

    def _record(self, db, payload, topic, healthy):
        machine = payload.machine_id
        stamp = TelemetryStore.utc(payload.timestamp)
        reading = payload.model_dump(mode="json")
        reading.update(topic=topic, timestamp=stamp, updated_at=datetime.now(timezone.utc).isoformat())
        db.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", (machine,))
        inserted = db.execute("""
            INSERT INTO edge_monitor.samples(machine,stamp,reading,healthy) VALUES (%s,%s,%s,%s)
            ON CONFLICT DO NOTHING
        """, (machine, stamp, Jsonb(reading), healthy))
        if not inserted.rowcount:
            return "duplicate"
        latest = db.execute("SELECT max(stamp) FROM edge_monitor.samples WHERE machine=%s",
                            (machine,)).fetchone()[0]
        return "late" if latest > datetime.fromisoformat(stamp) else "accepted"

    def _read(self, sql, params=()):
        # Bound repeated dashboard requests between incoming MQTT messages.
        with self.lock:
            key = (sql, params)
            cached = self.cache.get(key)
            if cached and cached[0] > monotonic():
                return cached[1]
            rows = self.db().execute(sql, params).fetchall()
            if len(self.cache) >= 12:
                self.cache.clear()
            self.cache[key] = (monotonic() + 8, rows)
            return rows

    def list_machines(self):
        rows = self._read("SELECT DISTINCT ON (machine) reading FROM edge_monitor.samples ORDER BY machine, stamp DESC")
        return [MachineState(**row[0]) for row in rows]

    def get_machine(self, machine_id):
        return next((m for m in self.list_machines() if m.machine_id == machine_id), None)

    def count_machines(self):
        return len(self.list_machines())

    def count_alerts(self):
        return self._read("SELECT count(*) FROM edge_monitor.events")[0][0]

    def pending_count(self):
        return 0

    def history(self, since, machine_id=None, limit=1000):
        sql = "SELECT reading, healthy, stamp FROM edge_monitor.samples WHERE stamp >= to_timestamp(%s)"
        params = [int(since.timestamp()) // 10 * 10]
        if machine_id:
            sql += " AND machine=%s"
            params.append(machine_id)
        rows = self._read(sql + " ORDER BY stamp DESC LIMIT %s", (*params, limit))
        return [dict(reading, healthy=healthy, time=int(stamp.timestamp() * 1000))
                for reading, healthy, stamp in reversed(rows) if stamp >= since]

    def list_alerts(self, limit=50, machine_id=None, severity=None):
        sql = "SELECT id,event FROM edge_monitor.events WHERE true"
        params = []
        if machine_id:
            sql += " AND event->>'machine_id'=%s"
            params.append(machine_id)
        if severity:
            sql += " AND event->>'severity'=%s"
            params.append(severity.value)
        rows = self._read(sql + " ORDER BY id DESC LIMIT %s", (*params, limit))
        return [AlertEvent(**dict(event, id=key)) for key, event in rows]
