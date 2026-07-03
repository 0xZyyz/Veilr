"""
Registry — the directory service for the anonymous network.

Relay addresses are read from environment variables so the same file works
for local dev (all nodes on 127.0.0.1 with different ports) and Docker /
production (each node on its own IP).

Environment variables:
  GUARD_ADDR   GUARD_PORT    (default 127.0.0.1 / 9001)
  MIDDLE_ADDR  MIDDLE_PORT   (default 127.0.0.1 / 9002)
  EXIT_ADDR    EXIT_PORT     (default 127.0.0.1 / 9003)
"""
import hmac
import os
import time
import threading
from flask import Flask, jsonify, request

app  = Flask(__name__)
lock = threading.Lock()

# ── Auth: shared internal API key ──────────────────────────────────────────────
# Every endpoint except /health requires the X-API-Key header to match
# INTERNAL_API_KEY. The registry is reachable only over the WireGuard mesh in
# production, but this token is a second line of defence: even a peer that can
# reach :5000 cannot read the relay directory or touch the blacklist without it.
INTERNAL_API_KEY = os.environ.get("INTERNAL_API_KEY", "")
if not INTERNAL_API_KEY:
    if os.environ.get("IS_PRODUCTION", "0") == "1":
        raise RuntimeError(
            "INTERNAL_API_KEY is not set. Set it before starting the registry "
            "in production (IS_PRODUCTION=1)."
        )
    INTERNAL_API_KEY = "dev-internal-key"
    print("[REGISTRY] WARNING: INTERNAL_API_KEY not set — using insecure dev key.")

# /health stays open so container/load-balancer health checks don't need the key.
_OPEN_PATHS = {"/health"}


@app.before_request
def _require_api_key():
    if request.method == "OPTIONS" or request.path in _OPEN_PATHS:
        return None
    presented = request.headers.get("X-API-Key", "")
    if not hmac.compare_digest(presented, INTERNAL_API_KEY):
        return jsonify({"error": "unauthorized"}), 401
    return None

# ── Relay addresses (env-var driven) ──────────────────────────────────────────

GUARD_ADDR  = os.environ.get("GUARD_ADDR",  "127.0.0.1")
GUARD_PORT  = int(os.environ.get("GUARD_PORT",  "9001"))
MIDDLE_ADDR = os.environ.get("MIDDLE_ADDR", "127.0.0.1")
MIDDLE_PORT = int(os.environ.get("MIDDLE_PORT", "9002"))
EXIT_ADDR   = os.environ.get("EXIT_ADDR",   "127.0.0.1")
EXIT_PORT   = int(os.environ.get("EXIT_PORT",   "9003"))

# ── Relay directory ────────────────────────────────────────────────────────────
# "addr" and "port" are what the mobile uses to reach that node directly.
# For local dev: all 127.0.0.1 with distinct ports.
# For Docker: each container's fixed IP (10.10.0.x) with port 9001.
# For production: the public VPS IP with the exposed port.

RELAYS: dict = {
    "guard": [
        {
            "id":            "guard-01",
            "addr":          GUARD_ADDR,
            "port":          GUARD_PORT,
            "bandwidth":     10_485_760,
            "registered_at": time.time(),
            "blacklisted":   False,
        }
    ],
    "middle": [
        {
            "id":            "middle-01",
            "addr":          MIDDLE_ADDR,
            "port":          MIDDLE_PORT,
            "bandwidth":     10_485_760,
            "registered_at": time.time(),
            "blacklisted":   False,
        }
    ],
    "exit": [
        {
            "id":            "exit-01",
            "addr":          EXIT_ADDR,
            "port":          EXIT_PORT,
            "bandwidth":     10_485_760,
            "registered_at": time.time(),
            "blacklisted":   False,
        }
    ],
}

alerts: list = []


# ── Mobile: get available relays of a given type ───────────────────────────────

@app.route("/relays/<node_type>", methods=["GET"])
def get_relays(node_type):
    if node_type not in RELAYS:
        return jsonify({"error": "unknown type"}), 404
    with lock:
        available = [r for r in RELAYS[node_type] if not r["blacklisted"]]
    return jsonify(available)


# ── ML: blacklist / unblacklist ────────────────────────────────────────────────

@app.route("/blacklist", methods=["POST"])
def blacklist():
    data     = request.json or {}
    relay_id = data.get("relay_id")
    reason   = data.get("reason", "unknown")
    score    = data.get("score")

    with lock:
        for node_type in RELAYS:
            for relay in RELAYS[node_type]:
                if relay["id"] == relay_id:
                    relay["blacklisted"] = True
                    alert = {
                        "relay_id":  relay_id,
                        "reason":    reason,
                        "score":     score,
                        "timestamp": time.time(),
                    }
                    alerts.append(alert)
                    print(f"[REGISTRY] blacklisted {relay_id}: {reason}")
                    return jsonify({"status": "blacklisted", "alert": alert})

    return jsonify({"error": "relay not found"}), 404


@app.route("/unblacklist", methods=["POST"])
def unblacklist():
    relay_id = (request.json or {}).get("relay_id")
    with lock:
        for node_type in RELAYS:
            for relay in RELAYS[node_type]:
                if relay["id"] == relay_id:
                    relay["blacklisted"] = False
                    print(f"[REGISTRY] unblacklisted {relay_id}")
                    return jsonify({"status": "unblacklisted"})
    return jsonify({"error": "relay not found"}), 404


# ── Dashboard: status endpoints ────────────────────────────────────────────────

@app.route("/health", methods=["GET"])
def health():
    with lock:
        blacklisted = [
            r["id"]
            for nt in RELAYS
            for r in RELAYS[nt]
            if r["blacklisted"]
        ]
        relay_counts = {k: len(v) for k, v in RELAYS.items()}
    return jsonify({
        "status":       "ok",
        "relay_counts": relay_counts,
        "blacklisted":  blacklisted,
        "timestamp":    time.time(),
    })


@app.route("/alerts", methods=["GET"])
def get_alerts():
    limit = int(request.args.get("limit", 50))
    with lock:
        return jsonify(alerts[-limit:])


@app.route("/relays/all", methods=["GET"])
def get_all_relays():
    with lock:
        return jsonify(RELAYS)


# ── Optional: relay self-registration ─────────────────────────────────────────

@app.route("/register", methods=["POST"])
def register():
    data      = request.json or {}
    node_type = data.get("type")
    if node_type not in RELAYS:
        return jsonify({"error": "unknown type"}), 400
    data["registered_at"] = time.time()
    data["blacklisted"]   = False
    with lock:
        RELAYS[node_type].append(data)
    print(f"[REGISTRY] registered {node_type}: {data.get('addr')}:{data.get('port')}")
    return jsonify({"status": "registered"})


if __name__ == "__main__":
    print(f"[REGISTRY] guard  → {GUARD_ADDR}:{GUARD_PORT}")
    print(f"[REGISTRY] middle → {MIDDLE_ADDR}:{MIDDLE_PORT}")
    print(f"[REGISTRY] exit   → {EXIT_ADDR}:{EXIT_PORT}")
    app.run(host="0.0.0.0", port=5000, debug=False)
