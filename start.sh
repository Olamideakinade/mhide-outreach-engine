#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")"
mkdir -p data

# Keep a durable local mirror; cloud snapshots sync into this SQLite database.
export DATABASE_URL="${DATABASE_URL:-sqlite:///./data/outreach.db}"

PORT="${PORT:-8000}"
URL="http://127.0.0.1:${PORT}"
LAN_IP="$(ipconfig getifaddr en0 2>/dev/null || ipconfig getifaddr en1 2>/dev/null || true)"

if curl -sf "${URL}/healthz" >/dev/null 2>&1; then
  echo "Mhide Outreach is already running:"
  echo "  Mac:   ${URL}"
  if [ -n "${LAN_IP}" ]; then
    echo "  Phone: http://${LAN_IP}:${PORT}  (same Wi-Fi)"
  fi
  open "${URL}" 2>/dev/null || true
  exit 0
fi

if [ ! -x ".venv/bin/uvicorn" ]; then
  echo "Error: .venv/bin/uvicorn not found. Run: python3 -m venv .venv && .venv/bin/pip install -r requirements.txt"
  exit 1
fi

echo "Starting Mhide Outreach Engine on ${URL} (LAN enabled for phone access)..."
nohup .venv/bin/uvicorn app.main:app --host 0.0.0.0 --port "${PORT}" > data/server.log 2>&1 &
PID=$!
echo "${PID}" > data/server.pid

for _ in $(seq 1 120); do
  if curl -sf "${URL}/healthz" >/dev/null 2>&1; then
    echo "Started cleanly (PID ${PID})."
    echo "  Mac:   ${URL}"
    if [ -n "${LAN_IP}" ]; then
      echo "  Phone: http://${LAN_IP}:${PORT}  (open this on your phone on the same Wi-Fi)"
    fi
    open "${URL}" 2>/dev/null || true
    exit 0
  fi
  if ! kill -0 "${PID}" 2>/dev/null; then
    echo "Error: server exited before becoming ready. Recent log:" >&2
    tail -n 40 data/server.log >&2
    rm -f data/server.pid
    exit 1
  fi
  sleep 0.5
done

echo "Error: server did not become ready within 60 seconds. Recent log:" >&2
tail -n 40 data/server.log >&2
exit 1
