"""Wire FastAPI and MQTT to local SQLite or hosted PostgreSQL storage."""

import asyncio
from contextlib import asynccontextmanager, suppress
import logging
from pathlib import Path
from typing import Optional

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from app.api import router
from app.config import Settings, get_settings
from app.mqtt_bridge import MQTTTelemetryBridge
from app.storage import TelemetryStore
from app.sync import sync_loop, validate_destination

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s [%(name)s] %(message)s",
)


async def cloud_simulator(bridge):
    while True:
        bridge.publish_simulation()
        await asyncio.sleep(10 if bridge.connected else 1)


def create_app(settings: Optional[Settings] = None) -> FastAPI:
    """Application factory so production and pytest can inject isolated settings."""
    app_settings = settings or get_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        if app_settings.cloud_sync_url:
            validate_destination(app_settings.cloud_sync_url, app_settings.cloud_sync_token)
        if app_settings.edge_cloud:
            if not (app_settings.public_dashboard and app_settings.mqtt_enabled
                    and app_settings.mqtt_port == 8883 and app_settings.mqtt_username
                    and app_settings.mqtt_password and app_settings.database_url
                    and app_settings.mqtt_host
                    and not app_settings.cloud_sync_url):
                raise ValueError("Cloud mode requires read-only access, EMQX TLS and Supabase credentials")
            from app.postgres import PostgresStore
            store = PostgresStore(app_settings.database_url, cloud=True)
        else:
            store = TelemetryStore(db_path=app_settings.db_path)
        bridge = MQTTTelemetryBridge(settings=app_settings, store=store)
        app.state.settings = app_settings
        app.state.store = store
        app.state.bridge = bridge

        app.state.sync = {"state": "Disabled"}
        worker = None
        if app_settings.edge_cloud:
            app.state.sync["state"] = "Supabase"
            worker = asyncio.create_task(cloud_simulator(bridge))
        elif app_settings.cloud_sync_url:
            app.state.sync["state"] = "Starting"
            worker = asyncio.create_task(sync_loop(store, app_settings, app.state.sync))
        bridge.start()
        try:
            yield
        finally:
            bridge.stop()
            if worker:
                worker.cancel()
                with suppress(asyncio.CancelledError):
                    await worker
            store.close()

    app = FastAPI(
        title="Industrial Telemetry Event Bridge",
        description=(
            "The bridge validates MQTT telemetry and records readings and threshold alerts. "
            "The cloud deployment uses EMQX and Supabase PostgreSQL. "
            "Local Docker Compose uses Mosquitto and SQLite.\n\n"
            f"**Storage for this instance:** {'Supabase PostgreSQL' if app_settings.edge_cloud else 'SQLite'}."
        ),
        version="1.0.0",
        lifespan=lifespan,
    )
    if app_settings.edge_cloud:
        from api.snapshot import benchmark
        app.post("/api/benchmark")(benchmark)
    if app_settings.public_dashboard:
        # Keep the portfolio service read-only, including future API additions.
        for route in router.routes:
            if route.methods == {"GET"}:
                app.router.routes.append(route)
    else:
        app.include_router(router)
    app.mount("/", StaticFiles(directory=Path(__file__).with_name("dashboard"), html=True), name="dashboard")
    return app


app = create_app()
