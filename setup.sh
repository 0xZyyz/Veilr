#!/bin/bash
# setup.sh — one-shot project setup
# Run this once on your development machine (Kali or Ubuntu).
# It checks deps, installs Python packages for local testing, and verifies crypto.

set -euo pipefail
cd "$(dirname "$0")"

echo "═══════════════════════════════════════════════════════"
echo " Anonymous Network — Setup"
echo "═══════════════════════════════════════════════════════"

# ── 1. Check Docker ────────────────────────────────────────────────────────────
echo ""
echo "▶ Checking Docker..."
if ! command -v docker &>/dev/null; then
  echo "  ERROR: Docker not found. Install from https://docs.docker.com/get-docker/"
  exit 1
fi
if ! command -v docker-compose &>/dev/null && ! docker compose version &>/dev/null 2>&1; then
  echo "  ERROR: docker-compose not found."
  exit 1
fi
echo "  Docker OK: $(docker --version)"

# ── 2. Install Python deps locally (for testing without Docker) ────────────────
echo ""
echo "▶ Installing Python deps for local testing..."
python3 -m venv .venv
.venv/bin/pip install --quiet cryptography flask requests scikit-learn pandas numpy

# ── 3. Verify crypto module ────────────────────────────────────────────────────
echo ""
echo "▶ Running crypto self-test..."
.venv/bin/python crypto/test_onion.py
echo "  Crypto OK."

# ── 4. WireGuard keys (optional — only needed for production deploy) ───────────
echo ""
echo "▶ WireGuard key generation (for production, skip for local dev)..."
if command -v wg &>/dev/null; then
  echo "  wg found. Run:  bash wireguard/generate_keys.sh"
  echo "  Then fill in wireguard/*.conf.template with your VPS IPs and keys."
else
  echo "  wg not installed — skipping (needed only for production VPS deploy)."
  echo "  Install: sudo apt install wireguard"
fi

# ── 5. Quick instructions ──────────────────────────────────────────────────────
echo ""
echo "═══════════════════════════════════════════════════════"
echo " WHAT TO DO NEXT"
echo "═══════════════════════════════════════════════════════"
echo ""
echo " LOCAL TESTING (all-in-one machine, no WireGuard):"
echo "   docker-compose up --build"
echo "   → Dashboard:  http://localhost:7000"
echo "   → Registry:   http://localhost:5000/health"
echo "   → Guard stats: http://localhost:8080/stats"
echo ""
echo " TEST THE CRYPTO (no Docker needed):"
echo "   cd crypto && python test_onion.py"
echo ""
echo " TEST THE RELAY CHAIN (no Docker needed):"
echo "   bash test_local.sh"
echo ""
echo " PRODUCTION (separate VPS machines + WireGuard):"
echo "   1. Run: bash wireguard/generate_keys.sh"
echo "   2. Fill VPS IPs in wireguard/*.conf.template → rename to *.conf"
echo "   3. Copy project to each VPS"
echo "   4. On each VPS: docker-compose -f docker-compose.prod.yml up <service>"
echo ""
