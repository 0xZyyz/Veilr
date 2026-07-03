"""
End-to-end test: telescopic ECDH circuit setup → HTTP request through guard→middle→exit.
Run with: python test_e2e.py   (requires start.sh running)
"""
import sys, socket
sys.path.insert(0, "crypto")
from onion import setup_circuit, build_onion, decrypt_return, send_frame, recv_frame

dest_ip = socket.gethostbyname("example.com")
circuit = {
    "guard":  {"addr": "127.0.0.1", "port": 9001},
    "middle": {"addr": "127.0.0.1", "port": 9002},
    "exit":   {"addr": "127.0.0.1", "port": 9003},
    "dest":   {"addr": dest_ip, "port": 80},
}
payload = b"GET / HTTP/1.0\r\nHost: example.com\r\nConnection: close\r\n\r\n"

print("[1] Connecting to guard 127.0.0.1:9001 ...")
s = socket.socket()
s.settimeout(20)
s.connect(("127.0.0.1", 9001))

print("[2] Telescopic ECDH circuit setup (guard → middle → exit) ...")
key_guard, key_middle, key_exit = setup_circuit(s)
print(f"    key_guard  = {key_guard.hex()[:24]}...")
print(f"    key_middle = {key_middle.hex()[:24]}...")
print(f"    key_exit   = {key_exit.hex()[:24]}...")

circuit["guard"]["key"]  = key_guard
circuit["middle"]["key"] = key_middle
circuit["exit"]["key"]   = key_exit

print("[3] Building 3-layer onion and sending ...")
onion = build_onion(payload, circuit)
send_frame(s, onion)

print("[4] Waiting for response ...")
enc_response = recv_frame(s)
s.close()

print("[5] Decrypting 3-layer return path ...")
plain = decrypt_return(enc_response, key_guard, key_middle, key_exit)
print("\n── Response (first 400 bytes) ──────────────────────")
print(plain[:400].decode(errors="replace"))
