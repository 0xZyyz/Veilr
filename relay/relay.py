"""
Relay node — guard, middle, or exit.

Per-connection X25519 ECDH replaces all pre-shared keys.
Each circuit gets fresh ephemeral session keys negotiated inline.

Env vars:
  NEXT_HOP    ("host:port" or empty)   Empty = this node is the exit
  NODE_TYPE   ("guard" | "middle" | "exit")
  LISTEN_PORT (int, default 9001)
  STATS_PORT  (int, default 8080)
"""
import hmac
import os
import socket
import ssl
import threading
import time
import json
import sys
from http.server import HTTPServer, BaseHTTPRequestHandler

from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey, X25519PublicKey

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "crypto"))
from onion import (
    MSG_HELLO, MSG_ACK, MSG_EXTEND, MSG_EXTENDED, MSG_RELAY, MSG_DATA,
    aes_encrypt, aes_decrypt, decode_addr,
    send_frame, recv_frame, ecdh_derive_key,
)

# ── Helpers ────────────────────────────────────────────────────────────────────

def _parse_host_header(payload: bytes) -> str | None:
    """Extract the bare hostname from the HTTP Host header (used for TLS SNI)."""
    try:
        headers = payload.split(b"\r\n\r\n")[0].decode(errors="ignore")
        for line in headers.split("\r\n"):
            if line.lower().startswith("host:"):
                return line.split(":", 1)[1].strip().split(":")[0]
    except Exception:
        pass
    return None


# ── Config ─────────────────────────────────────────────────────────────────────
NEXT_HOP    = os.environ.get("NEXT_HOP", "").strip()
NODE_TYPE   = os.environ.get("NODE_TYPE", "relay")
LISTEN_PORT = int(os.environ.get("LISTEN_PORT", "9001"))
STATS_PORT  = int(os.environ.get("STATS_PORT",  "8080"))

# Interface to bind to. In production set this to the relay's WireGuard IP
# (e.g. 10.10.0.2) so the circuit and stats ports are never exposed on the
# machine's public interface. Defaults to all interfaces for local/dev use.
BIND_ADDR   = os.environ.get("BIND_ADDR", "0.0.0.0")

# Shared internal API key required to read /stats. The dashboard and ML
# scrapers send it via the X-API-Key header.
INTERNAL_API_KEY = os.environ.get("INTERNAL_API_KEY", "")
if not INTERNAL_API_KEY:
    if os.environ.get("IS_PRODUCTION", "0") == "1":
        raise RuntimeError(
            "INTERNAL_API_KEY is not set. Set it before starting a relay "
            "in production (IS_PRODUCTION=1)."
        )
    INTERNAL_API_KEY = "dev-internal-key"
    print(f"[{NODE_TYPE}] WARNING: INTERNAL_API_KEY not set — using insecure dev key.")

# ── Stats ──────────────────────────────────────────────────────────────────────
_stats = {
    "bytes_in": 0, "bytes_out": 0,
    "packets_in": 0, "packets_out": 0,
    "errors": 0, "active_connections": 0,
    "started_at": time.time(),
}
_stats_lock = threading.Lock()


def inc(**kwargs):
    with _stats_lock:
        for k, v in kwargs.items():
            _stats[k] += v


# ── Connection handler ─────────────────────────────────────────────────────────

def handle_connection(conn: socket.socket, peer_addr):
    downstream = None
    try:
        inc(active_connections=1)

        # ── Phase 1: X25519 ECDH handshake ────────────────────────────────────
        hello = recv_frame(conn)
        if hello is None or hello[0] != MSG_HELLO:
            got = repr(hello[:1]) if hello else 'EOF'
            raise ValueError(f"expected HELLO, got {got}")

        client_eph_pub = hello[1:33]
        my_eph = X25519PrivateKey.generate()
        shared = my_eph.exchange(X25519PublicKey.from_public_bytes(client_eph_pub))
        session_key = ecdh_derive_key(shared)

        send_frame(conn, bytes([MSG_ACK]) + my_eph.public_key().public_bytes_raw())
        print(f"[{NODE_TYPE}] ECDH OK ← {peer_addr[0]}")

        # ── Phase 2: Protocol loop (EXTEND / RELAY / DATA) ────────────────────
        while True:
            frame = recv_frame(conn)
            if frame is None:
                break

            inc(bytes_in=len(frame), packets_in=1)
            dec      = aes_decrypt(frame, session_key)
            msg_type = dec[0]
            body     = dec[1:]

            if msg_type == MSG_EXTEND:
                # Telescopic extension: connect to this relay's pre-configured NEXT_HOP.
                # The client sends only the ephemeral public key — no address in the message.
                if not NEXT_HOP:
                    raise ValueError("EXTEND received on exit node (no NEXT_HOP configured)")
                client_eph_pub_next = body[:32]
                next_host, next_port_str = NEXT_HOP.rsplit(":", 1)
                next_port = int(next_port_str)

                print(f"[{NODE_TYPE}] EXTEND → {next_host}:{next_port}")
                downstream = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
                downstream.settimeout(10)
                downstream.connect((next_host, next_port))

                send_frame(downstream, bytes([MSG_HELLO]) + client_eph_pub_next)
                ack = recv_frame(downstream)
                if ack is None or ack[0] != MSG_ACK:
                    raise ValueError("bad ACK from next relay during EXTEND")
                next_eph_pub = ack[1:33]

                send_frame(conn, aes_encrypt(bytes([MSG_EXTENDED]) + next_eph_pub, session_key))

            elif msg_type == MSG_RELAY:
                # Forward opaque blob to downstream (client encrypts with downstream's key)
                if downstream is None:
                    raise ValueError("RELAY received but no downstream established")
                send_frame(downstream, body)
                relay_resp = recv_frame(downstream)
                if relay_resp is None:
                    raise ValueError("no RELAY response from downstream")
                send_frame(conn, aes_encrypt(bytes([MSG_EXTENDED]) + relay_resp, session_key))

            elif msg_type == MSG_DATA:
                if NEXT_HOP:
                    # Guard or middle: body IS the next-layer onion — forward as-is.
                    if downstream is None:
                        raise ValueError("DATA received but no downstream established")
                    inner = body
                    print(f"[{NODE_TYPE}] DATA → downstream  {len(inner)} B")
                    send_frame(downstream, inner)
                    inc(bytes_out=len(inner), packets_out=1)

                    response = recv_frame(downstream)
                    if response is None:
                        raise RuntimeError("no response from downstream")
                    send_frame(conn, aes_encrypt(response, session_key))

                else:
                    # Exit: body = dest_addr(6) + payload
                    dest_host, dest_port = decode_addr(body[:6])
                    inner = body[6:]
                    print(f"[{NODE_TYPE}] EXIT → {dest_host}:{dest_port}  {len(inner)} B")

                    dest_sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
                    dest_sock.settimeout(15)
                    dest_sock.connect((dest_host, dest_port))

                    if dest_port == 443:
                        sni = _parse_host_header(inner) or dest_host
                        ctx = ssl.create_default_context()
                        dest_sock = ctx.wrap_socket(dest_sock, server_hostname=sni)
                        print(f"[{NODE_TYPE}] TLS handshake OK  SNI={sni}")

                    dest_sock.sendall(inner)
                    inc(bytes_out=len(inner), packets_out=1)

                    response = b""
                    while True:
                        chunk = dest_sock.recv(4096)
                        if not chunk:
                            break
                        response += chunk
                    dest_sock.close()

                    print(f"[{NODE_TYPE}] recv {len(response)} B from dest")
                    send_frame(conn, aes_encrypt(response, session_key))

                break  # one request per circuit

            else:
                raise ValueError(f"unknown message type 0x{msg_type:02x}")

    except Exception as exc:
        print(f"[{NODE_TYPE}] error: {exc}")
        inc(errors=1)
    finally:
        inc(active_connections=-1)
        if downstream:
            downstream.close()
        conn.close()


# ── Stats HTTP server ─────────────────────────────────────────────────────────

class StatsHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path != "/stats":
            self.send_response(404)
            self.end_headers()
            return
        presented = self.headers.get("X-API-Key", "") or ""
        if not hmac.compare_digest(presented, INTERNAL_API_KEY):
            self.send_response(401)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(b'{"error": "unauthorized"}')
            return
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        with _stats_lock:
            payload = dict(_stats)
        payload["node_type"]   = NODE_TYPE
        payload["uptime_secs"] = time.time() - _stats["started_at"]
        self.wfile.write(json.dumps(payload).encode())

    def log_message(self, *_):
        pass


def start_stats_server(port: int = 8080):
    srv = HTTPServer((BIND_ADDR, port), StatsHandler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    print(f"[{NODE_TYPE}] stats → {BIND_ADDR}:{port}/stats")


# ── Main ──────────────────────────────────────────────────────────────────────

def main():
    role = "EXIT" if not NEXT_HOP else f"→ {NEXT_HOP}"
    print(f"[{NODE_TYPE}] ECDH relay  port={LISTEN_PORT}  role={role}")
    start_stats_server(STATS_PORT)

    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.bind((BIND_ADDR, LISTEN_PORT))
    srv.listen(50)
    print(f"[{NODE_TYPE}] ready on {BIND_ADDR}:{LISTEN_PORT}")

    while True:
        conn, addr = srv.accept()
        threading.Thread(target=handle_connection, args=(conn, addr), daemon=True).start()


if __name__ == "__main__":
    main()
