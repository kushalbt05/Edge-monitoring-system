FROM python:3.11-slim-bookworm AS bridge

WORKDIR /app

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY app ./app
COPY simulator ./simulator

EXPOSE 8000

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]

# Standalone host: the broker stays on loopback, with one persistent mount.
FROM bridge AS standalone
RUN apt-get update && apt-get install -y --no-install-recommends \
    mosquitto mosquitto-clients tini gosu && rm -rf /var/lib/apt/lists/*
COPY deploy/start.sh /app/start.sh
COPY deploy/mosquitto.conf /app/mosquitto.conf
ENV PORT=8000 MQTT_HOST=127.0.0.1 MQTT_PORT=1883 DB_PATH=/data/telemetry.db \
    PUBLIC_DASHBOARD=true
VOLUME ["/data"]
HEALTHCHECK --interval=15s --timeout=5s --start-period=30s --retries=3 \
    CMD python -c "import os,urllib.request; urllib.request.urlopen('http://127.0.0.1:'+os.environ['PORT']+'/ready',timeout=4)"
ENTRYPOINT ["/usr/bin/tini", "--", "bash", "/app/start.sh"]
CMD []
