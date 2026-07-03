"""
Mobile client proxy — bridges the React Native app to crypto/onion.py.

Mobile JS calls POST /browse {"url": "https://example.com"} and gets back
{"response": "...", "circuit": "guard→middle→exit"}.

All onion crypto lives in onion.py — no duplication in JS.
For HTTPS targets the exit relay opens a TLS connection to the destination;
HTTP targets are forwarded as plain TCP (port 80).
"""
import sys, socket, os
from urllib.parse import urlparse
import requests as req
from flask import Flask, request, jsonify
from flask_cors import CORS

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "crypto"))
from onion import setup_circuit, build_onion, decrypt_return, send_frame, recv_frame

REGISTRY = os.environ.get("REGISTRY_URL", "http://127.0.0.1:5000")

# The registry requires this shared key on its endpoints. The proxy calls the
# registry server-side, so the key never reaches the mobile client.
INTERNAL_API_KEY = os.environ.get("INTERNAL_API_KEY", "")
if not INTERNAL_API_KEY:
    if os.environ.get("IS_PRODUCTION", "0") == "1":
        raise RuntimeError(
            "INTERNAL_API_KEY is not set. Set it before starting the proxy "
            "in production (IS_PRODUCTION=1)."
        )
    INTERNAL_API_KEY = "dev-internal-key"
    print("[proxy] WARNING: INTERNAL_API_KEY not set — using insecure dev key.")

_AUTH_HDRS = {"X-API-Key": INTERNAL_API_KEY}

app = Flask(__name__)
CORS(app)


def _parse_url(raw: str):
    """Return (scheme, host, port, path) from a URL or bare hostname."""
    raw = raw.strip()
    if "://" not in raw:
        raw = "http://" + raw
    p = urlparse(raw)
    scheme = p.scheme.lower()
    host   = p.hostname
    port   = p.port or (443 if scheme == "https" else 80)
    path   = p.path or "/"
    if p.query:
        path += "?" + p.query
    return scheme, host, port, path


@app.route("/health")
def health():
    return jsonify({"ok": True})


@app.route("/browse", methods=["POST"])
def browse():
    data = request.get_json(force=True) or {}
    raw  = data.get("url", "http://example.com")

    scheme, host, port, path = _parse_url(raw)

    try:
        dest_ip = socket.gethostbyname(host)
    except OSError:
        return jsonify({"error": f"Cannot resolve {host}"}), 400

    try:
        guards = req.get(f"{REGISTRY}/relays/guard", timeout=5,
                         headers=_AUTH_HDRS).json()
    except Exception as e:
        return jsonify({"error": f"Registry unreachable: {e}"}), 503

    if not guards:
        return jsonify({"error": "No guard relay in registry"}), 503

    guard = guards[0]

    # HTTP/1.1 required by most HTTPS servers; fine for HTTP too
    http_version = "HTTP/1.1" if scheme == "https" else "HTTP/1.0"
    payload = (
        f"GET {path} {http_version}\r\n"
        f"Host: {host}\r\n"
        f"User-Agent: Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/115.0.0.0 Safari/537.36\r\n"
        f"Accept: text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8\r\n"
        f"Accept-Language: en-US,en;q=0.5\r\n"
        f"Connection: close\r\n\r\n"
    ).encode()

    s = socket.socket()
    s.settimeout(20)
    try:
        s.connect((guard["addr"], guard["port"]))

        # Circuit setup: client only talks to guard — relays extend via their NEXT_HOP.
        key_guard, key_middle, key_exit = setup_circuit(s)

        circuit = {
            "guard":  {"key": key_guard},
            "middle": {"key": key_middle},
            "exit":   {"key": key_exit},
            "dest":   {"addr": dest_ip, "port": port},
        }

        onion = build_onion(payload, circuit)
        send_frame(s, onion)

        enc = recv_frame(s)
        if enc is None:
            return jsonify({"error": "Empty response from circuit"}), 502

        plain = decrypt_return(enc, key_guard, key_middle, key_exit)
    except Exception as e:
        return jsonify({"error": str(e)}), 502
    finally:
        s.close()

    raw_text = plain.decode(errors="replace")

    # Split headers from body so the mobile app can render HTML in a WebView.
    headers_part = ""
    body_part    = raw_text
    content_type = "text/plain"
    status_code  = 200

    if "\r\n\r\n" in raw_text:
        headers_part, body_part = raw_text.split("\r\n\r\n", 1)
    elif "\n\n" in raw_text:
        headers_part, body_part = raw_text.split("\n\n", 1)

    # Strip chunked transfer-encoding framing (hex length lines).
    if "transfer-encoding: chunked" in headers_part.lower():
        import re
        body_part = re.sub(r"^[0-9a-fA-F]+\r?\n", "", body_part)
        body_part = re.sub(r"\r?\n[0-9a-fA-F]+\r?\n", "\n", body_part)
        body_part = re.sub(r"\r?\n0\r?\n\r?\n?$", "", body_part)

    for line in headers_part.split("\r\n"):
        low = line.lower()
        if low.startswith("content-type:"):
            content_type = line.split(":", 1)[1].strip().split(";")[0].strip()
        if low.startswith("http/"):
            parts = line.split(" ", 2)
            if len(parts) >= 2 and parts[1].isdigit():
                status_code = int(parts[1])

    return jsonify({
        "response":     raw_text,
        "headers":      headers_part,
        "body":         body_part,
        "content_type": content_type,
        "status_code":  status_code,
        "circuit":      f"{guard['id']} → middle → exit",
        "scheme":       scheme,
    })


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=8090, debug=False)
