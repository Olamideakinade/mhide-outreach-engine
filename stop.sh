#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")"

if [ -f "data/server.pid" ]; then
  PID="$(cat data/server.pid)"
  if kill -0 "${PID}" 2>/dev/null; then
    kill "${PID}" 2>/dev/null || true
    echo "Stopped Mhide Outreach Engine (PID ${PID})."
  fi
  rm -f data/server.pid
fi

pkill -f "uvicorn app.main:app" 2>/dev/null || true
echo "Mhide Outreach Engine is stopped."
