#!/bin/bash
# ═══════════════════════════════════════════════════════════════════════════════
# start.sh — start the full network stack on ONE machine (local mode)
#
# Usage:
#   bash start.sh [ENV_FILE]       default: local.env
#
# This script is for LOCAL mode only (all nodes on same machine).
# For VPS mode, each machine runs a single service — see GUIDE.md.
# ═══════════════════════════════════════════════════════════════════════════════

set -euo pipefail
ENV_FILE="${1:-local.env}"

if [ ! -f "$ENV_FILE" ]; then
  echo "ERROR: env file '$ENV_FILE' not found."
  echo "  Local mode:  bash start.sh local.env"
  echo "  VPS mode:    see GUIDE.md"
  exit 1
fi

# Load env vars (skip comment and blank lines)
set -a
# shellcheck disable=SC1090
source <(grep -v '^\s*#' "$ENV_FILE" | grep -v '^\s*$')
set +a

# ── Verify venv ────────────────────────────────────────────────────────────────
if [ ! -f "$PYTHON" ]; then
  echo "Virtualenv not found. Creating..."
  python3 -m venv .venv
  .venv/bin/pip install --quiet cryptography flask requests scikit-learn pandas numpy \
    fastapi "uvicorn[standard]" pydantic slowapi apscheduler httpx pytest pytest-asyncio
fi

PYTHON="${PYTHON:-.venv/bin/python}"

# ── Cleanup on exit ────────────────────────────────────────────────────────────
PIDS=()
cleanup() {
  echo ""
  echo "Stopping all services..."
  for pid in "${PIDS[@]}"; do
    kill "$pid" 2>/dev/null || true
  done
  wait 2>/dev/null || true
  echo "Done."
}
trap cleanup EXIT INT TERM

# ── Registry ───────────────────────────────────────────────────────────────────
echo "[1/6] Starting registry on :${REGISTRY_PORT}..."
GUARD_ADDR="$GUARD_ADDR" GUARD_PORT="$GUARD_PORT" \
MIDDLE_ADDR="$MIDDLE_ADDR" MIDDLE_PORT="$MIDDLE_PORT" \
EXIT_ADDR="$EXIT_ADDR"   EXIT_PORT="$EXIT_PORT" \
  "$PYTHON" registry/registry.py &
PIDS+=($!)
sleep 1

# ── Exit relay (start before middle and guard so NEXT_HOP targets are ready) ──
echo "[2/6] Starting exit relay on :${EXIT_PORT}  stats :${EXIT_STATS_PORT}..."
NEXT_HOP="$EXIT_NEXT_HOP" NODE_TYPE=exit \
LISTEN_PORT="$EXIT_PORT" STATS_PORT="$EXIT_STATS_PORT" \
  "$PYTHON" relay/relay.py &
PIDS+=($!)
sleep 0.5

# ── Middle relay ───────────────────────────────────────────────────────────────
echo "[3/6] Starting middle relay on :${MIDDLE_PORT}  stats :${MIDDLE_STATS_PORT}..."
NEXT_HOP="$MIDDLE_NEXT_HOP" NODE_TYPE=middle \
LISTEN_PORT="$MIDDLE_PORT" STATS_PORT="$MIDDLE_STATS_PORT" \
  "$PYTHON" relay/relay.py &
PIDS+=($!)
sleep 0.5

# ── Guard relay ────────────────────────────────────────────────────────────────
echo "[4/6] Starting guard relay on :${GUARD_PORT}  stats :${GUARD_STATS_PORT}..."
NEXT_HOP="$GUARD_NEXT_HOP" NODE_TYPE=guard \
LISTEN_PORT="$GUARD_PORT" STATS_PORT="$GUARD_STATS_PORT" \
  "$PYTHON" relay/relay.py &
PIDS+=($!)
sleep 0.5

# ── ML ─────────────────────────────────────────────────────────────────────────
echo "[5/6] Starting ML anomaly detector on :8001..."
_UVICORN="$(pwd)/${PYTHON%python}uvicorn"
(cd ml && API_SECRET_KEY=dev "$_UVICORN" app:app --port 8001 --log-level warning) &
PIDS+=($!)
sleep 0.5

# ── Dashboard ──────────────────────────────────────────────────────────────────
echo "[6/6] Starting dashboard on :${DASHBOARD_PORT}..."
GUARD_STATS_URL="$GUARD_STATS_URL" MIDDLE_STATS_URL="$MIDDLE_STATS_URL" \
EXIT_STATS_URL="$EXIT_STATS_URL"   REGISTRY_URL="$REGISTRY_URL" \
  "$PYTHON" dashboard/app.py &
PIDS+=($!)

echo ""
echo "═══════════════════════════════════════════════════════"
echo "  All services running. Press Ctrl+C to stop."
echo ""
echo "  Registry  → http://${REGISTRY_HOST}:${REGISTRY_PORT}/health"
echo "  Dashboard → http://127.0.0.1:${DASHBOARD_PORT}"
echo "  ML        → http://127.0.0.1:8001/health"
echo "  Guard     → ${GUARD_ADDR}:${GUARD_PORT}   (stats :${GUARD_STATS_PORT})"
echo "  Middle    → ${MIDDLE_ADDR}:${MIDDLE_PORT}  (stats :${MIDDLE_STATS_PORT})"
echo "  Exit      → ${EXIT_ADDR}:${EXIT_PORT}    (stats :${EXIT_STATS_PORT})"
echo "═══════════════════════════════════════════════════════"

# Keep script alive until Ctrl+C
wait
