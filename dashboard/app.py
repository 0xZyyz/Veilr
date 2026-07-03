"""
Admin Dashboard — real-time monitoring of the anonymous network.

Serves a web UI at :7000 showing:
  - Live traffic stats per relay (bytes/s, packets/s, errors)
  - ML anomaly alerts feed
  - Relay blacklist management
  - Network health (which relays are up / blacklisted)

Uses Server-Sent Events (SSE) for real-time updates — no WebSocket needed.

Environment variables (same defaults as capture.py):
  GUARD_STATS_URL   MIDDLE_STATS_URL   EXIT_STATS_URL   REGISTRY_URL
"""
import hmac
import json
import os
import secrets
import time
import threading
from functools import wraps

import requests
from flask import (
    Flask, render_template, jsonify, Response, request,
    session, redirect, url_for,
)

app = Flask(__name__)

RELAY_STATS = {
    "guard":  os.environ.get("GUARD_STATS_URL",  "http://127.0.0.1:8081/stats"),
    "middle": os.environ.get("MIDDLE_STATS_URL", "http://127.0.0.1:8082/stats"),
    "exit":   os.environ.get("EXIT_STATS_URL",   "http://127.0.0.1:8083/stats"),
}
REGISTRY_URL = os.environ.get("REGISTRY_URL", "http://127.0.0.1:5000")

# ── Auth: admin login + outbound service key ───────────────────────────────────
# The dashboard is the only admin surface exposed publicly, so it is gated by a
# username/password login (session cookie). Server-side calls it makes to the
# registry and to relay /stats carry the shared INTERNAL_API_KEY.
_IS_PROD = os.environ.get("IS_PRODUCTION", "0") == "1"


def _required_secret(name: str, dev_default: str) -> str:
    val = os.environ.get(name, "")
    if not val:
        if _IS_PROD:
            raise RuntimeError(f"{name} is not set. Set it before starting in production.")
        app.logger.warning("%s not set — using insecure dev default.", name)
        return dev_default
    return val


# Signs the session cookie. A random dev key logs admins out on restart, which
# is fine locally; production must pin it so sessions survive redeploys.
app.secret_key = (
    os.environ.get("DASHBOARD_SECRET_KEY")
    or (None if _IS_PROD else secrets.token_hex(32))
)
if app.secret_key is None:
    raise RuntimeError("DASHBOARD_SECRET_KEY is not set. Required in production.")

app.config.update(
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
    # Set to True once the dashboard is served over HTTPS (recommended).
    SESSION_COOKIE_SECURE=os.environ.get("COOKIE_SECURE", "0") == "1",
)

ADMIN_USER       = _required_secret("ADMIN_USER", "admin")
ADMIN_PASSWORD   = _required_secret("ADMIN_PASSWORD", "admin")
INTERNAL_API_KEY = _required_secret("INTERNAL_API_KEY", "dev-internal-key")

# Header attached to every outbound call to the registry and relay stats.
_AUTH_HDRS = {"X-API-Key": INTERNAL_API_KEY}


def login_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if not session.get("user"):
            if request.path.startswith("/api/") or request.path == "/events":
                return jsonify({"error": "unauthorized"}), 401
            return redirect(url_for("login", next=request.path))
        return view(*args, **kwargs)
    return wrapped

# Cache so SSE doesn't hit all relays simultaneously
_cache_lock = threading.Lock()
_stats_cache: dict = {}
_last_fetch:  float = 0.0
CACHE_TTL = 4  # seconds


def _fetch_stats() -> dict:
    global _stats_cache, _last_fetch
    now = time.time()
    with _cache_lock:
        if now - _last_fetch < CACHE_TTL:
            return dict(_stats_cache)

    result = {}
    for name, url in RELAY_STATS.items():
        try:
            resp = requests.get(url, timeout=3, headers=_AUTH_HDRS)
            result[name] = resp.json()
        except Exception as exc:
            result[name] = {"error": str(exc), "node_type": name}

    with _cache_lock:
        _stats_cache = result
        _last_fetch  = now
    return result


# ── Auth pages ──────────────────────────────────────────────────────────────────

@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        user = request.form.get("username", "")
        pw   = request.form.get("password", "")
        ok = (hmac.compare_digest(user, ADMIN_USER)
              and hmac.compare_digest(pw, ADMIN_PASSWORD))
        if ok:
            session["user"] = user
            dest = request.args.get("next") or url_for("index")
            # Only allow same-site relative redirects.
            if not dest.startswith("/"):
                dest = url_for("index")
            return redirect(dest)
        return render_template("login.html", error="Invalid credentials"), 401
    return render_template("login.html", error=None)


@app.route("/logout")
def logout():
    session.clear()
    return redirect(url_for("login"))


# ── Pages ──────────────────────────────────────────────────────────────────────

@app.route("/")
@login_required
def index():
    return render_template("index.html")


# ── REST API ───────────────────────────────────────────────────────────────────

@app.route("/api/stats")
@login_required
def api_stats():
    return jsonify(_fetch_stats())


@app.route("/api/health")
@login_required
def api_health():
    try:
        return jsonify(requests.get(f"{REGISTRY_URL}/health", timeout=3,
                                    headers=_AUTH_HDRS).json())
    except Exception as exc:
        return jsonify({"error": str(exc)}), 503


@app.route("/api/alerts")
@login_required
def api_alerts():
    try:
        limit = request.args.get("limit", 50)
        return jsonify(
            requests.get(f"{REGISTRY_URL}/alerts?limit={limit}", timeout=3,
                         headers=_AUTH_HDRS).json()
        )
    except Exception as exc:
        return jsonify({"error": str(exc)}), 503


@app.route("/api/relays")
@login_required
def api_relays():
    try:
        return jsonify(requests.get(f"{REGISTRY_URL}/relays/all", timeout=3,
                                    headers=_AUTH_HDRS).json())
    except Exception as exc:
        return jsonify({"error": str(exc)}), 503


@app.route("/api/blacklist", methods=["POST"])
@login_required
def api_blacklist():
    data = request.json or {}
    try:
        resp = requests.post(
            f"{REGISTRY_URL}/blacklist", json=data, timeout=3, headers=_AUTH_HDRS
        )
        return jsonify(resp.json()), resp.status_code
    except Exception as exc:
        return jsonify({"error": str(exc)}), 503


@app.route("/api/unblacklist", methods=["POST"])
@login_required
def api_unblacklist():
    data = request.json or {}
    try:
        resp = requests.post(
            f"{REGISTRY_URL}/unblacklist", json=data, timeout=3, headers=_AUTH_HDRS
        )
        return jsonify(resp.json()), resp.status_code
    except Exception as exc:
        return jsonify({"error": str(exc)}), 503


# ── Server-Sent Events ────────────────────────────────────────────────────────

@app.route("/events")
@login_required
def events():
    """SSE stream — pushes stats every 5 seconds to connected browsers."""
    def generate():
        while True:
            try:
                stats  = _fetch_stats()
                health = requests.get(f"{REGISTRY_URL}/health", timeout=2,
                                      headers=_AUTH_HDRS).json()
                alerts_r = requests.get(f"{REGISTRY_URL}/alerts?limit=5", timeout=2,
                                        headers=_AUTH_HDRS).json()
            except Exception:
                health   = {}
                alerts_r = []

            payload = json.dumps({
                "stats":  stats,
                "health": health,
                "alerts": alerts_r,
                "ts":     time.time(),
            })
            yield f"data: {payload}\n\n"
            time.sleep(5)

    return Response(
        generate(),
        mimetype="text/event-stream",
        headers={
            "Cache-Control":     "no-cache",
            "X-Accel-Buffering": "no",
        },
    )


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=7000, debug=False, threaded=True)
