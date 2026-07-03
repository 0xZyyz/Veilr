#!/bin/bash
# test_local.sh — smoke-test the full relay chain on localhost (no Docker, no WireGuard).
#
# Starts a local destination web server + exit/middle/guard relays, then builds a
# 3-hop onion using per-connection X25519 ECDH (the client negotiates fresh session
# keys via setup_circuit) and sends an HTTP request through guard → middle → exit →
# dest, verifying the decrypted response. Exits non-zero on failure.

set -euo pipefail
cd "$(dirname "$0")"

echo "═══════════════════════════════════════════════════════"
echo " Local relay chain test (X25519 ECDH, no Docker)"
echo "═══════════════════════════════════════════════════════"

# Prefer the project venv, but fall back to system python3 if it's missing/broken.
PYTHON=".venv/bin/python"
if ! "$PYTHON" -c "" >/dev/null 2>&1; then
  PYTHON="python3"
fi
echo "▶ Interpreter: $PYTHON"

# Ports — guard is the entry the client connects to.
GUARD_PORT=9001
MIDDLE_PORT=9002
EXIT_PORT=9003
DEST_PORT=8888
# Stats ports must differ so the per-relay stats servers don't collide.
GUARD_STATS=8101
MIDDLE_STATS=8102
EXIT_STATS=8103

# Relays require INTERNAL_API_KEY for their /stats endpoint; any value works locally.
export INTERNAL_API_KEY="local-test-key"
export GUARD_PORT DEST_PORT

LOGDIR="$(mktemp -d)"
DESTDIR="$(mktemp -d)"
printf 'HELLO_ONION_OK\n' > "$DESTDIR/index.html"

cleanup() {
  echo ""
  echo "▶ Cleaning up..."
  kill "${PID_EXIT:-}" "${PID_MIDDLE:-}" "${PID_GUARD:-}" "${PID_DEST:-}" 2>/dev/null || true
  wait 2>/dev/null || true
  rm -rf "$LOGDIR" "$DESTDIR" 2>/dev/null || true
}
trap cleanup EXIT

echo ""
echo "▶ Starting destination web server (port $DEST_PORT)..."
"$PYTHON" -m http.server "$DEST_PORT" --directory "$DESTDIR" >/dev/null 2>&1 &
PID_DEST=$!

echo "▶ Starting exit relay (port $EXIT_PORT)..."
NODE_TYPE=exit LISTEN_PORT="$EXIT_PORT" STATS_PORT="$EXIT_STATS" NEXT_HOP="" \
  "$PYTHON" relay/relay.py >"$LOGDIR/exit.log" 2>&1 &
PID_EXIT=$!

echo "▶ Starting middle relay (port $MIDDLE_PORT → exit $EXIT_PORT)..."
NODE_TYPE=middle LISTEN_PORT="$MIDDLE_PORT" STATS_PORT="$MIDDLE_STATS" NEXT_HOP="127.0.0.1:$EXIT_PORT" \
  "$PYTHON" relay/relay.py >"$LOGDIR/middle.log" 2>&1 &
PID_MIDDLE=$!

echo "▶ Starting guard relay (port $GUARD_PORT → middle $MIDDLE_PORT)..."
NODE_TYPE=guard LISTEN_PORT="$GUARD_PORT" STATS_PORT="$GUARD_STATS" NEXT_HOP="127.0.0.1:$MIDDLE_PORT" \
  "$PYTHON" relay/relay.py >"$LOGDIR/guard.log" 2>&1 &
PID_GUARD=$!

sleep 2

echo ""
echo "▶ Negotiating ECDH circuit and sending request through guard→middle→exit..."

set +e
"$PYTHON" - <<'PYEOF'
import os, sys, socket
sys.path.insert(0, "crypto")
from onion import setup_circuit, build_onion, decrypt_return, send_frame, recv_frame

guard_port = int(os.environ["GUARD_PORT"])
dest_port  = int(os.environ["DEST_PORT"])
payload = b"GET / HTTP/1.0\r\nHost: localhost\r\nConnection: close\r\n\r\n"

s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
s.settimeout(20)
s.connect(("127.0.0.1", guard_port))

# Telescopic X25519 ECDH: the client only talks to the guard; each relay extends
# to its own NEXT_HOP. Returns the three per-hop session keys.
key_guard, key_middle, key_exit = setup_circuit(s)

circuit = {
    "guard":  {"key": key_guard},
    "middle": {"key": key_middle},
    "exit":   {"key": key_exit},
    "dest":   {"addr": "127.0.0.1", "port": dest_port},
}
send_frame(s, build_onion(payload, circuit))
enc = recv_frame(s)
s.close()

plain = decrypt_return(enc, key_guard, key_middle, key_exit)
print("── Response (first 300 bytes) ────────────────────")
print(plain[:300].decode(errors="replace"))
sys.exit(0 if b"HELLO_ONION_OK" in plain else 1)
PYEOF
RC=$?
set -e

echo ""
if [ "$RC" -eq 0 ]; then
  echo "✅ PASS — request routed through guard→middle→exit and response verified."
else
  echo "❌ FAIL — circuit did not return the expected response. Relay logs:"
  for f in guard middle exit; do
    echo "--- $f ---"
    cat "$LOGDIR/$f.log" 2>/dev/null || true
  done
fi

exit "$RC"
