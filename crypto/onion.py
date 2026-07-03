import os
import struct
import socket
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey, X25519PublicKey
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from cryptography.hazmat.primitives import hashes

# ── Protocol message types ─────────────────────────────────────────────────────
# Sent as the first byte of every encrypted frame body.
MSG_HELLO    = 0x01  # Client→Relay  [type | client_eph_pub(32)]
MSG_ACK      = 0x02  # Relay→Client  [type | relay_eph_pub(32)]
MSG_EXTEND   = 0x03  # Client→Relay  [type | client_eph_pub_for_next(32)]
#                      Relay uses its own NEXT_HOP env var — no addr in message.
MSG_EXTENDED = 0x04  # Relay→Client  [type | eph_pub(32)] — may be nested
MSG_RELAY    = 0x05  # Client→Guard  [type | opaque_blob] — telescopic relay
MSG_DATA     = 0x06  # Guard/middle: [type | inner_onion]
#                      Exit:         [type | dest_addr(6) | payload]

# ── AES-256-GCM primitives ─────────────────────────────────────────────────────

def aes_encrypt(plaintext: bytes, key: bytes) -> bytes:
    """Encrypt with AES-256-GCM. Returns nonce(12) + ciphertext + tag(16)."""
    nonce = os.urandom(12)
    return nonce + AESGCM(key).encrypt(nonce, plaintext, None)


def aes_decrypt(data: bytes, key: bytes) -> bytes:
    """Decrypt AES-256-GCM. Raises InvalidTag on tamper."""
    return AESGCM(key).decrypt(data[:12], data[12:], None)


# ── Address codec ──────────────────────────────────────────────────────────────

def encode_addr(ip: str, port: int) -> bytes:
    """Pack ip:port into 6 bytes (4 IP + 2 port big-endian)."""
    return socket.inet_aton(ip) + struct.pack(">H", port)


def decode_addr(data: bytes):
    """Unpack 6 bytes into (ip_string, port_int)."""
    return socket.inet_ntoa(data[:4]), struct.unpack(">H", data[4:6])[0]


# ── ECDH key derivation ────────────────────────────────────────────────────────

def ecdh_derive_key(shared_secret: bytes) -> bytes:
    """Derive a 32-byte AES session key from an X25519 shared secret via HKDF-SHA256."""
    return HKDF(
        algorithm=hashes.SHA256(),
        length=32,
        salt=None,
        info=b"onion-session-v1",
    ).derive(shared_secret)


# ── Wire protocol helpers ──────────────────────────────────────────────────────

def recvall(sock: socket.socket, n: int) -> bytes | None:
    buf = b""
    while len(buf) < n:
        chunk = sock.recv(n - len(buf))
        if not chunk:
            return None
        buf += chunk
    return buf


def send_frame(sock: socket.socket, data: bytes):
    """Send a length-prefixed frame: [4-byte big-endian length][data]."""
    sock.sendall(struct.pack(">I", len(data)) + data)


def recv_frame(sock: socket.socket) -> bytes | None:
    """Receive one length-prefixed frame."""
    raw = recvall(sock, 4)
    if raw is None:
        return None
    length = struct.unpack(">I", raw)[0]
    return recvall(sock, length)


# ── Client: telescopic ECDH circuit setup ─────────────────────────────────────

def setup_circuit(sock: socket.socket) -> tuple:
    """
    Perform 3-hop telescopic X25519 ECDH over an open TCP socket to guard.

    Protocol (per Tor CREATE/EXTEND design):
      1. HELLO  → guard                   guard derives session_key_G
      2. EXTEND → guard (enc key_G)       guard connects to its NEXT_HOP (middle)
      3. RELAY  → guard (enc key_G,
                  inner enc key_M)         middle connects to its NEXT_HOP (exit)

    Each relay uses its own NEXT_HOP env var — the client never sends relay IPs.
    Returns (key_guard, key_middle, key_exit) — fresh 32-byte AES session keys.
    The socket remains open; caller sends onion DATA next.
    """
    eph_g = X25519PrivateKey.generate()
    eph_m = X25519PrivateKey.generate()
    eph_e = X25519PrivateKey.generate()

    # ── Step 1: HELLO to guard ─────────────────────────────────────────────────
    send_frame(sock, bytes([MSG_HELLO]) + eph_g.public_key().public_bytes_raw())
    ack = recv_frame(sock)
    if ack is None or ack[0] != MSG_ACK:
        raise RuntimeError("guard HELLO failed")
    key_guard = ecdh_derive_key(
        eph_g.exchange(X25519PublicKey.from_public_bytes(ack[1:33]))
    )

    # ── Step 2: EXTEND guard → middle ─────────────────────────────────────────
    # Guard uses its own NEXT_HOP — only the ephemeral key is sent.
    send_frame(sock, aes_encrypt(
        bytes([MSG_EXTEND]) + eph_m.public_key().public_bytes_raw(),
        key_guard,
    ))
    dec = aes_decrypt(recv_frame(sock), key_guard)
    if dec[0] != MSG_EXTENDED:
        raise RuntimeError("guard EXTEND to middle failed")
    key_middle = ecdh_derive_key(
        eph_m.exchange(X25519PublicKey.from_public_bytes(dec[1:33]))
    )

    # ── Step 3: RELAY guard → middle → exit ───────────────────────────────────
    # Middle uses its own NEXT_HOP — inner EXTEND carries only the ephemeral key.
    inner = aes_encrypt(
        bytes([MSG_EXTEND]) + eph_e.public_key().public_bytes_raw(),
        key_middle,
    )
    send_frame(sock, aes_encrypt(bytes([MSG_RELAY]) + inner, key_guard))

    # Guard re-encrypts middle's response in key_guard; we peel two layers.
    dec_outer = aes_decrypt(recv_frame(sock), key_guard)
    if dec_outer[0] != MSG_EXTENDED:
        raise RuntimeError("RELAY to exit: outer layer unexpected")
    dec_inner = aes_decrypt(dec_outer[1:], key_middle)
    if dec_inner[0] != MSG_EXTENDED:
        raise RuntimeError("RELAY to exit: inner layer unexpected")
    key_exit = ecdh_derive_key(
        eph_e.exchange(X25519PublicKey.from_public_bytes(dec_inner[1:33]))
    )

    return key_guard, key_middle, key_exit


# ── Client: build the onion ────────────────────────────────────────────────────

def build_onion(payload: bytes, circuit: dict) -> bytes:
    """
    Wrap payload in 3 AES-GCM layers using ECDH-derived session keys.

    circuit = {
        "guard":  {"key": bytes(32)},
        "middle": {"key": bytes(32)},
        "exit":   {"key": bytes(32)},
        "dest":   {"addr": str, "port": int},
    }

    Guard/middle layers: MSG_DATA(1) + inner_onion
      → relay forwards the inner blob to its pre-configured NEXT_HOP.
    Exit layer:          MSG_DATA(1) + dest_addr(6) + payload
      → exit reads the destination address and delivers the payload.
    """
    key_guard  = circuit["guard"]["key"]
    key_middle = circuit["middle"]["key"]
    key_exit   = circuit["exit"]["key"]

    layer_exit = aes_encrypt(
        bytes([MSG_DATA])
        + encode_addr(circuit["dest"]["addr"], circuit["dest"]["port"])
        + payload,
        key_exit,
    )
    layer_middle = aes_encrypt(
        bytes([MSG_DATA]) + layer_exit,
        key_middle,
    )
    layer_guard = aes_encrypt(
        bytes([MSG_DATA]) + layer_middle,
        key_guard,
    )
    return layer_guard


# ── Relay: peel one onion layer ────────────────────────────────────────────────

def peel_layer(data: bytes, key: bytes) -> bytes:
    """
    Decrypt one guard or middle onion layer.
    Returns the inner payload (next layer or exit layer).
    """
    dec = aes_decrypt(data, key)
    assert dec[0] == MSG_DATA, f"expected MSG_DATA, got 0x{dec[0]:02x}"
    return dec[1:]


def peel_exit_layer(data: bytes, key: bytes):
    """
    Decrypt the exit onion layer.
    Returns (dest_addr_string, payload) — exit reads the destination from the layer.
    """
    dec = aes_decrypt(data, key)
    assert dec[0] == MSG_DATA, f"expected MSG_DATA, got 0x{dec[0]:02x}"
    ip, port = decode_addr(dec[1:7])
    return f"{ip}:{port}", dec[7:]


# ── Return path helpers ────────────────────────────────────────────────────────

def encrypt_for_return(response: bytes, key: bytes) -> bytes:
    """Wrap response in one AES-GCM layer (relay → upstream)."""
    return aes_encrypt(response, key)


def decrypt_return(data: bytes, key_guard: bytes, key_middle: bytes, key_exit: bytes) -> bytes:
    """Strip 3 return-path layers: guard → middle → exit."""
    return aes_decrypt(aes_decrypt(aes_decrypt(data, key_guard), key_middle), key_exit)
