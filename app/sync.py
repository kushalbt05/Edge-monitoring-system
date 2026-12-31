"""Retry a durable SQLite outbox without blocking MQTT callbacks."""

import asyncio
from urllib.parse import urlsplit

import httpx


def validate_destination(url, token):
    target = urlsplit(url)
    local = target.hostname in {"127.0.0.1", "localhost", "::1"}
    if not token or not target.hostname or not (target.scheme == "https" or (local and target.scheme == "http")):
        raise ValueError("Cloud sync requires a token and HTTPS (HTTP allowed on loopback)")


async def deliver(store, client, settings):
    rows = store.pending()
    if not rows:
        return False
    response = await client.post(
        settings.cloud_sync_url,
        content="[" + ",".join(row[1] for row in rows) + "]",
        headers={"Authorization": "Bearer " + settings.cloud_sync_token, "Content-Type": "application/json"},
    )
    response.raise_for_status()
    if response.json() != {"accepted": len(rows)}:
        raise ValueError("Incomplete sync acknowledgement")
    store.mark_sent(rows)
    return True


async def sync_loop(store, settings, status):
    delay = 1
    async with httpx.AsyncClient(timeout=8) as client:
        while True:
            try:
                sent = await deliver(store, client, settings)
                status["state"] = "Connected" if sent else "Idle"
                delay = 1
            except (httpx.HTTPError, ValueError):
                status["state"] = "Retrying"
                delay = min(delay * 2, 60)
            await asyncio.sleep(delay)
