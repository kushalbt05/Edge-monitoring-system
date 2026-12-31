#!/bin/bash
set -eu
if [ "$(id -u)" = 0 ]; then
    install -d -m 0750 -o mosquitto -g mosquitto /data /data/broker
    exec gosu mosquitto bash "$0"
fi

children=()
shutdown() {
    trap - TERM INT EXIT
    kill -TERM "${children[@]}" 2>/dev/null || true
    wait || true
}
trap shutdown EXIT
trap 'exit 0' TERM INT

mosquitto -c /app/mosquitto.conf &
children+=("$!")
python -m uvicorn app.main:app --host 0.0.0.0 --port "$PORT" --no-access-log &
children+=("$!")
python -m simulator.publisher &
children+=("$!")

# Let the host restart the whole service if any process exits unexpectedly.
wait -n || true
exit 1
