#!/bin/bash
# ═══════════════════════════════════════════════════════════════════════════════
# start_service.sh — start ONE service on this machine (VPS mode)
#
# Usage:
#   bash start_service.sh <role> [ENV_FILE]
#
# Roles:
#   registry    — runs registry + dashboard + ML (on registry VPS)
#   guard       — runs the guard relay (on guard VPS)
#   middle      — runs the middle relay (on middle VPS)
#   exit        — runs the exit relay (on exit VPS)
#
# Example:
#   bash start_service.sh guard vps.env
#   bash start_service.sh registry vps.env
# ═══════════════════════════════════════════════════════════════════════════════

set -euo pipefail

ROLE="${1:-}"
ENV_FILE="${2:-vps.env}"

if [ -z "$ROLE" ]; then
  echo "Usage: bash start_service.sh <registry|guard|middle|exit> [ENV_FILE]"
  exit 1
fi

if [ ! -f "$ENV_FILE" ]; then
  echo "ERROR: '$ENV_FILE' not found."
  echo "  Copy vps.env.template to vps.env and fill in your IPs first."
  exit 1
fi

# Load env vars
set -a
source <(grep -v '^\s*#' "$ENV_FILE" | grep -v '^\s*$')
set +a

PYTHON="${PYTHON:-.venv/bin/python}"

if [ ! -f "$PYTHON" ]; then
  echo "Virtualenv not found. Creating..."
  python3 -m venv .venv
  .venv/bin/pip install --quiet cryptography flask requests scikit-learn pandas numpy \
    fastapi "uvicorn[standard]" pydantic slowapi apscheduler httpx pytest pytest-asyncio
  PYTHON=.venv/bin/python
fi

case "$ROLE" in

  registry)
    echo "Starting registry on :${REGISTRY_PORT}, dashboard on :${DASHBOARD_PORT}, ML..."

    GUARD_ADDR="$GUARD_ADDR" GUARD_PORT="$GUARD_PORT" \
    MIDDLE_ADDR="$MIDDLE_ADDR" MIDDLE_PORT="$MIDDLE_PORT" \
    EXIT_ADDR="$EXIT_ADDR"   EXIT_PORT="$EXIT_PORT" \
      "$PYTHON" registry/registry.py &

    GUARD_STATS_URL="$GUARD_STATS_URL" MIDDLE_STATS_URL="$MIDDLE_STATS_URL" \
    EXIT_STATS_URL="$EXIT_STATS_URL"   REGISTRY_URL="$REGISTRY_URL" \
      "$PYTHON" dashboard/app.py &

    _UVICORN="$(pwd)/${PYTHON%python}uvicorn"
    (cd ml && API_SECRET_KEY=dev "$_UVICORN" app:app --port 8001 --log-level warning) &

    echo "Registry: http://0.0.0.0:${REGISTRY_PORT}"
    echo "Dashboard: http://0.0.0.0:${DASHBOARD_PORT}"
    echo "ML:       http://0.0.0.0:8001/health"
    ;;

  guard)
    echo "Starting guard relay on :${GUARD_PORT} (stats :${GUARD_STATS_PORT})..."
    NEXT_HOP="$GUARD_NEXT_HOP" NODE_TYPE=guard \
    LISTEN_PORT="$GUARD_PORT" STATS_PORT="$GUARD_STATS_PORT" \
      "$PYTHON" relay/relay.py
    ;;

  middle)
    echo "Starting middle relay on :${MIDDLE_PORT} (stats :${MIDDLE_STATS_PORT})..."
    NEXT_HOP="$MIDDLE_NEXT_HOP" NODE_TYPE=middle \
    LISTEN_PORT="$MIDDLE_PORT" STATS_PORT="$MIDDLE_STATS_PORT" \
      "$PYTHON" relay/relay.py
    ;;

  exit)
    echo "Starting exit relay on :${EXIT_PORT} (stats :${EXIT_STATS_PORT})..."
    NEXT_HOP="$EXIT_NEXT_HOP" NODE_TYPE=exit \
    LISTEN_PORT="$EXIT_PORT" STATS_PORT="$EXIT_STATS_PORT" \
      "$PYTHON" relay/relay.py
    ;;

  *)
    echo "Unknown role: $ROLE"
    echo "Valid roles: registry | guard | middle | exit"
    exit 1
    ;;
esac

wait
