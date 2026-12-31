# Edge Monitoring System

Monitor three simulated factory machines in real time. Track temperature, pressure, and speed, then use the alert history to see which machine crossed a threshold and whether it recovered.

**[Open the live dashboard](https://edge-monitor-kushalbt05-6zs9.onrender.com/)** · [API health](https://edge-monitor-kushalbt05-6zs9.onrender.com/health) · [Cloud architecture](#architecture-overview) · [Run locally](#running-the-project)

**Waiting for Render?** [Open the backup simulation on Vercel](https://edge-monitor-kushalbt05.vercel.app/) while the live service wakes up. It generates sample data on demand. For a presentation, open the live dashboard a minute early and check for **MQTT connected** and **3 / 3** machines online.

[![Fleet overview with all three machines online and five minutes of PRESS-02 temperature and pressure readings](docs/dashboard.png)](https://edge-monitor-kushalbt05-6zs9.onrender.com/)

## Cloud and Local Docker

[Open System architecture](https://edge-monitor-kushalbt05-6zs9.onrender.com/#architecture) and switch between **Cloud** and **Local Docker** to follow a reading from the simulator to the browser. Switching views leaves the live data source unchanged.

**Cloud** · Render runs the simulator and FastAPI. EMQX routes MQTT messages, and Supabase PostgreSQL stores readings and alerts.

![Cloud architecture. Render runs the simulator and FastAPI. EMQX routes MQTT messages, and Supabase PostgreSQL stores readings and alerts.](docs/architecture-cloud.png)

**Local Docker** · Docker Compose runs the simulator, Mosquitto and the Python bridge. SQLite stores readings and alerts in a persistent volume.

![Local Docker architecture. Docker Compose runs the simulator, Mosquitto and the Python bridge. SQLite stores readings and alerts in a persistent volume.](docs/architecture-docker.png)

## Dashboard features

| Feature | What you can do |
| --- | --- |
| Machine detail pages | Select a machine ID to view its readings, trends, and alerts together. Machines appear offline after 15 seconds without telemetry. |
| Machine health | Check the current state alongside the percentage of healthy readings observed over the last five minutes. |
| Temperature thresholds | Compare readings with the dashed warning and critical lines, set by default to 75 °C and 85 °C. |
| Incident simulation | Trigger overheating or a machine failure for 12 seconds in your browser tab. |
| Alert timestamps and recovery | See when an incident occurred in local time and distinguish active alerts from recovered ones. |
| Alert filters | Narrow the history by machine and severity to investigate a particular incident. |
| CSV reports | Download the latest readings and health indicators for the fleet or a single machine. |
| Light and dark modes | Switch themes and keep your preference across visits. |
| System architecture | Switch between [Cloud](https://edge-monitor-kushalbt05-6zs9.onrender.com/#architecture) (Render, EMQX and Supabase) and Local Docker (Mosquitto, Python and SQLite). |
| GitHub button | Open the source repository directly from the dashboard header. |

**Try it yourself.** In the [live dashboard](https://edge-monitor-kushalbt05-6zs9.onrender.com/), select **PRESS-02**, choose **Overheating**, and click **Simulate for 12s**. Filter the alert history to **PRESS-02** and **Critical**. Watch the timestamped alert as the simulation ends and the next readings arrive.

The Render dashboard reads shared telemetry. Incident simulations and alert acknowledgements stay in your browser tab. Run Docker Compose locally to persist operator actions in SQLite.

## Edge reliability and performance

- **Latency and delivery.** The local dashboard reports processing time from parsing through the SQLite commit, plus counts of duplicates and late arrivals. `GET /history?minutes=5&machine_id=PRESS-02` returns persisted readings in event order. The API supports up to 10,000 samples per query and a 30-day query window. History accumulates on disk until an operator archives it.
- **Connection simulation.** Select **Simulate MQTT disconnect** to freeze the current tab’s feed. Watch machines go offline after 15 seconds, then select **Reconnect MQTT** to reload readings. Other subscribers keep running. CI also stops and restarts the real Mosquitto container and checks that ingestion resumes.
- **Alert workflow.** Acknowledge an alert, then select **Resolve** to close the operator’s case. The dashboard still shows **Sensor · Alarm ongoing** if the reading exceeds its threshold. A fresh reading confirms recovery. Local SQLite stores operator actions for real readings. Hosted dashboards and browser simulations keep those actions in the current tab.
- **Benchmark.** Select **Run benchmark** to count readings at or above 85 °C in the same 1,000 generated values in browser JavaScript and remote Python. The browser averages repeated passes within each trial for clock precision. The dashboard reports five-trial medians, cloud compute time, round-trip time, the difference in elapsed time, and JSON request bytes per batch. Only generated values go to the benchmark endpoint. Network conditions and the two runtimes affect results. This measures a threshold check, not the full MQTT pipeline.

### Optional cloud synchronization

Run a second bridge with a persistent SQLite volume behind HTTPS. Set `RECEIVER_TOKEN` there. On the sending bridge, set `CLOUD_SYNC_URL` to the receiver’s full HTTPS URL ending in `/sync` and set `CLOUD_SYNC_TOKEN` to the matching secret. Pass these through the environment before starting Compose. Leave them unset for local-only operation.

Each new valid reading enters the durable outbox in the same transaction as its history entry. The worker sends up to 100 readings at a time and retries failures with backoff up to 60 seconds. The receiver commits to its SQLite `replica` table before acknowledging a batch. Replays use the machine and UTC timestamp as the unique key. Use `/health` to inspect the queue. This optional SQLite replication path is separate from the hosted dashboard. Both public demos reject sync writes.

## Attribution

This project builds on [Industrial Telemetry Event Bridge by 1stmikhail](https://github.com/1stmikhail/industrial-telemetry-event-bridge), distributed under the [MIT license](LICENSE). The original project supplied the MQTT bridge, simulator, validation rules, SQLite state and alert storage, FastAPI endpoints, Docker Compose setup and baseline tests.

Kushal B T’s version adds the interactive dashboard, Render deployment, EMQX integration, Supabase storage, hosted simulation, benchmark, alert workflow, persistent sensor history, delivery safeguards, sync queue, and GitHub Actions checks.

## Architecture Overview

### Live cloud deployment

```mermaid
flowchart TD
    subgraph Render["Render Free · one Python web service"]
        S["Factory simulator"]
        B["MQTT subscriber and alert rules"]
        A["FastAPI and dashboard"]
    end
    S -->|"MQTT over TLS · QoS 1"| M["EMQX Serverless"]
    M -->|"factory/+/+/telemetry"| B
    B -->|"Validated samples and alerts"| P[("Supabase PostgreSQL")]
    P -->|"Current state and history"| A
    A -->|"HTTPS"| U["Browser"]
```

1. **Publish.** While the [Render service](render.yaml) is awake, the [simulator](app/main.py) publishes temperature, pressure, speed and operating state for CNC-01, PRESS-02 and PACK-03 every ten seconds.
2. **Route.** EMQX Serverless authenticates the MQTT client on TLS port 8883 and routes messages by factory line and machine ID.
3. **Evaluate.** The [Python subscriber](app/mqtt_bridge.py) validates readings and applies [alarm rules](app/rules.py). Duplicate deliveries do not generate duplicate alerts. Late readings enter history without replacing newer state.
4. **Persist.** The [PostgreSQL store](app/postgres.py) connects through the Supabase session pooler on port 5432 with full TLS verification. It stores samples and alerts in the private `edge_monitor` schema and periodically removes records older than 48 hours during ingestion.
5. **Display.** FastAPI serves the dashboard and read-only telemetry over HTTPS. Inspect [machines](https://edge-monitor-kushalbt05-6zs9.onrender.com/machines), [history](https://edge-monitor-kushalbt05-6zs9.onrender.com/history) and [alerts](https://edge-monitor-kushalbt05-6zs9.onrender.com/alerts). The browser never needs broker or database credentials.

**Free-tier limits.** Render can sleep after 15 minutes without inbound traffic. Publishing and ingestion pause until the service wakes. EMQX is configured to suspend at its free quota with a $0 spending limit. The separate Vercel demo uses the simulator and rules on demand and has no persistent telemetry feed.

### Local Docker Compose

```text
+-----------------------+        MQTT (QoS 1)         +--------------------+
|  Simulated Machines   |  factory/<line>/<id>/...    | Eclipse Mosquitto  |
|  CNC-01, PRESS-02,    +---------------------------->+   MQTT Broker      |
|  PACK-03 (publisher)  |                             |   (port 1883)      |
+-----------------------+                             +---------+----------+
                                                                |
                                                     Subscribe: | factory/+/+/telemetry
                                                                v
                                              +-----------------+-----------------+
                                              |    Telemetry Event Bridge (App)   |
                                              |  1. mqtt_bridge.py  (subscriber)  |
                                              |  2. rules.py (validate + alarms)  |
                                              |  3. storage.py (SQLite state/log) |
                                              |  4. api.py (FastAPI REST :8000)   |
                                              +-----------------+-----------------+
                                                                |
                                                                v
                                                HTTP Clients / Dashboards / cURL
                                                GET /health, /machines, /alerts
                                                POST /simulate/alert
```

## Project Structure

```text
Edge-monitoring-system/
├── api/snapshot.py        # Public demo with five minutes of simulated readings
├── app/
│   ├── dashboard/         # Browser dashboard, charts, and simulation controls
│   ├── config.py          # Environment variables & alarm thresholds
│   ├── models.py          # Pydantic schemas (TelemetryPayload, MachineState, AlertEvent)
│   ├── rules.py           # JSON parsing, physical sensor range checks & threshold rules
│   ├── postgres.py        # Hosted telemetry and alerts in Supabase
│   ├── storage.py         # Thread-safe SQLite repository (latest state + alert history)
│   ├── mqtt_bridge.py     # paho-mqtt subscriber connecting broker -> rules -> storage
│   ├── api.py             # FastAPI REST endpoints
│   ├── main.py            # App factory & lifespan startup/shutdown wiring
│   └── sync.py            # Durable outbox delivery and retries
├── simulator/
│   └── publisher.py       # Simulated factory line publishing periodic MQTT telemetry
├── mosquitto/
│   └── config/mosquitto.conf
├── tests/
│   ├── test_rules.py      # Unit tests for validation, malformed JSON & threshold breaches
│   ├── test_storage.py    # Unit tests for SQLite upserts & alert filtering
│   ├── test_api.py        # REST endpoints and deployment-specific Swagger descriptions
│   ├── test_cloud.py      # TLS MQTT, PostgreSQL and service restart checks
│   ├── test_edge.py       # Duplicates, late arrivals, alert tracking, retries and benchmarks
│   └── mobile.cjs         # Responsive layout, MQTT controls and alert workflow in Chrome
├── .github/workflows/compose.yml  # CI for local, standalone and cloud deployments
├── render.yaml            # Free web service configuration
├── deploy/                # Cloud dependencies, TLS certificate and deployment scripts
├── Dockerfile
├── docker-compose.yml
├── requirements.txt
└── .env.example
```

## MQTT Topics & Payload Format

**Topic hierarchy:** `factory/<line_id>/<machine_id>/telemetry`

Examples:
- `factory/line1/CNC-01/telemetry`
- `factory/line1/PRESS-02/telemetry`
- `factory/line2/PACK-03/telemetry`

**JSON Payload Example:**

```json
{
  "machine_id": "CNC-01",
  "timestamp": "2026-12-17T10:15:30.123456+00:00",
  "temperature_c": 68.4,
  "pressure_bar": 6.1,
  "status": "RUNNING",
  "rpm": 2785.0
}
```

### Validation & Default Alarm Rules

- **Malformed JSON / missing fields** -> logged & recorded as `MALFORMED_JSON` or `SCHEMA_VALIDATION_ERROR` (`WARNING`) without crashing the bridge.
- **Physical sensor sanity bounds** (e.g., `temperature_c` outside `[-40, 200]`, `pressure_bar` outside `[0, 25]`, `rpm` outside `[0, 10000]`) -> rejected & recorded as `SENSOR_OUT_OF_RANGE` (`CRITICAL`).
- **Operational thresholds** (configurable via environment variables):
  - Temperature: `>= 75.0 C` (`WARNING`), `>= 85.0 C` (`CRITICAL`)
  - Pressure: `>= 7.5 bar` (`WARNING`), `>= 8.5 bar` (`CRITICAL`)
  - Speed: `>= 4500 RPM` (`CRITICAL`)
  - Machine status `FAULT` -> `MACHINE_FAULT_STATUS` (`CRITICAL`)

## REST API Endpoints

Interactive Swagger UI is available at `http://localhost:8000/docs`.

| Method | Endpoint | Description |
| --- | --- | --- |
| `GET` | `/health` | Service health, MQTT connection status, and message counters |
| `GET` | `/ready` | Readiness and machine count. Returns 503 while an enabled MQTT client is disconnected. |
| `GET` | `/history` | Stored samples with optional machine, time window and result limit filters |
| `GET` | `/machines` | Latest telemetry and operational status for all tracked machines |
| `GET` | `/machines/{machine_id}` | Latest telemetry for a specific machine |
| `GET` | `/alerts` | Recent alerts (newest first). Supports `?limit=50`, `?machine_id=CNC-01`, `?severity=CRITICAL` |
| `POST` | `/simulate/alert` | Inject test telemetry into the local validation and rules pipeline |
| `POST` | `/alerts/{alert_id}/{action}` | Acknowledge or resolve a local alert |
| `POST` | `/sync` | Receive authenticated batches when a local receiver is configured |
| `POST` | `/api/benchmark` | Run the threshold benchmark on Render or Vercel |

The Render dashboard exposes read-only telemetry and the benchmark. Its incident controls simulate events in the browser. [Open the hosted API documentation](https://edge-monitor-kushalbt05-6zs9.onrender.com/docs) to see the deployed routes.

**Quick demo with `curl`:**

```bash
curl http://localhost:8000/health
curl http://localhost:8000/machines
curl "http://localhost:8000/alerts?limit=10"

# Trigger a synthetic overheat + overpressure alert
curl -X POST http://localhost:8000/simulate/alert \
  -H "Content-Type: application/json" \
  -d '{"machine_id":"CNC-01","temperature_c":92.5,"pressure_bar":9.1,"status":"RUNNING","rpm":3100}'
```

## Running the Project

### Option 1: Docker Compose (Recommended)

Starts Mosquitto, the FastAPI + MQTT bridge, and the factory simulator together:

```bash
docker compose up --build
```

Then open:
- Live monitoring dashboard: `http://localhost:8000/`. It polls every two seconds and charts the latest persisted readings. A machine appears offline after 15 seconds without a new reading.
- API docs: `http://localhost:8000/docs`
- Health check: `http://localhost:8000/health`

Stop everything with `Ctrl+C` or `docker compose down`.

Compose keeps SQLite in the named volume `telemetry_data` and Mosquitto state in `broker_data`. Both survive `docker compose down` and subsequent rebuilds. Adding `--volumes` deletes the saved data. Ports 1883 and 8000 bind to the Docker host's loopback interface.

### Standalone Docker deployment

The default [Dockerfile](Dockerfile) packages Mosquitto, the simulator, the Python subscriber, and FastAPI in one container. Use this option on a Docker host with persistent storage. These commands use port 8080 so an existing local dashboard can keep using 8000.

```bash
docker build -t edge-monitor .
docker volume create edge-monitor-data
docker run -d --name edge-monitor --restart unless-stopped -p 127.0.0.1:8080:8000 -v edge-monitor-data:/data edge-monitor
curl -fsS http://127.0.0.1:8080/ready
curl -fsS http://127.0.0.1:8080/health
```

Open [the dashboard](http://127.0.0.1:8080/) after startup. Check that `mqtt.connected` is true and `stats.messages_processed` increases. The standalone API exposes read-only routes. Alert actions and incident simulations stay in the browser tab.

For a managed host, mount a persistent disk at `/data`, run one instance, and route HTTPS to the container's `PORT` (default 8000). Use `/ready` for readiness. Mosquitto listens on container loopback. Its retained messages and persistent sessions live in `/data/broker/`. SQLite stores readings, machine state, and alert history in `/data/telemetry.db`. Monitor disk usage as history grows.

To replace the container, run `docker stop -t 30 edge-monitor` and `docker rm edge-monitor`, then repeat the build and run commands with the same volume. The GitHub Actions standalone job tests this replacement using a retained MQTT message, a sensor reading, and an alert.

### Option 2: Run Locally (Without Docker)

1. Create a virtual environment and install dependencies:

   ```bash
   python -m venv .venv
   # Windows PowerShell: .\.venv\Scripts\Activate.ps1
   # Linux/macOS: source .venv/bin/activate
   pip install -r requirements.txt
   ```

2. Start a local Mosquitto broker on `localhost:1883` (or run only Mosquitto via Docker: `docker run -p 1883:1883 -v "$PWD/mosquitto/config/mosquitto.conf:/mosquitto/config/mosquitto.conf" eclipse-mosquitto:2.0`).

   *(You can also run the API without a broker for testing by setting `MQTT_ENABLED=false` and using `POST /simulate/alert`.)*

3. Start the bridge API:

   ```bash
   uvicorn app.main:app --reload --port 8000
   ```

4. In a second terminal, start the simulated factory line:

   ```bash
   python -m simulator.publisher --host localhost --port 1883 --interval 3
   ```

## Running Tests

The default Python suite runs offline and skips the integration test that needs a disposable PostgreSQL database and TLS broker. GitHub Actions runs that test separately, checks broker recovery in Compose, verifies standalone container persistence and exercises Chrome at 320, 390 and 768 pixels on pushes and pull requests.

```bash
pytest -v
```

## Key Engineering Trade-Offs

- **SQLite vs. Time-Series DB (TimescaleDB / InfluxDB):** SQLite keeps the POC zero-setup and easy to inspect, storing machine state, readings and alerts locally. In production with high-frequency sensors (100+ Hz across hundreds of assets), you would write raw telemetry to a time-series database and keep hot state in Redis.
- **In-Process MQTT Subscriber vs. Separate Worker Service:** Running `paho-mqtt`'s background thread inside the FastAPI process keeps deployment simple (one container). In production, separating the ingestion worker from the REST API lets you scale API replicas without duplicating MQTT subscriptions (or requires MQTT v5 shared subscriptions `$share/<group>/<topic>`).
- **MQTT delivery and storage.** QoS 1 allows redelivery, so the bridge deduplicates readings by machine ID and UTC timestamp. The first reading wins. Older readings enter history without replacing current state or generating stale alarms. Identical invalid or timestamp-free payloads on the same topic are suppressed for two seconds. Naive timestamps are treated as UTC.
- **Failure limits.** MQTT delivery and database commits are separate. The bridge logs ingestion failures and counts them as rejected. [Paho can automatically acknowledge a message](https://eclipse.dev/paho/files/paho.mqtt.python/html/client.html) when the callback returns, even after a caught database error. A storage outage can therefore lose readings. The optional SQLite outbox retries replication only after a successful local commit.
- **Local Security:** Mosquitto is configured with `allow_anonymous true` over plain TCP (`1883`) for local onboarding. Production deployments should enforce TLS (`8883`), client certificates or username/password ACLs, and topic-level authorization per machine.

## License

MIT License — see [LICENSE](LICENSE).
