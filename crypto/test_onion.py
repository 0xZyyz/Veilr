"""
Round-trip unit test: build_onion / peel_layer / peel_exit_layer /
                      encrypt_for_return / decrypt_return.
Run: python test_onion.py   (from the crypto/ directory)
"""
from onion import (
    build_onion, peel_layer, peel_exit_layer,
    encrypt_for_return, decrypt_return,
)

KEY_GUARD  = b"A" * 32
KEY_MIDDLE = b"B" * 32
KEY_EXIT   = b"C" * 32

# Client only needs session keys + final destination — no relay IPs in circuit.
CIRCUIT = {
    "guard":  {"key": KEY_GUARD},
    "middle": {"key": KEY_MIDDLE},
    "exit":   {"key": KEY_EXIT},
    "dest":   {"addr": "93.184.216.34", "port": 80},
}

PAYLOAD  = b"GET / HTTP/1.0\r\nHost: example.com\r\n\r\n"
RESPONSE = b"HTTP/1.0 200 OK\r\nContent-Length: 5\r\n\r\nHello"


def test_forward_path():
    onion = build_onion(PAYLOAD, CIRCUIT)
    print(f"[forward] onion size: {len(onion)} bytes (payload: {len(PAYLOAD)} bytes)")

    # Guard peels its layer → gets the middle-layer blob (no addr — uses NEXT_HOP)
    after_guard = peel_layer(onion, KEY_GUARD)
    print(f"[forward] guard peeled its layer, forwarding {len(after_guard)} B to NEXT_HOP  ✓")

    # Middle peels its layer → gets the exit-layer blob (no addr — uses NEXT_HOP)
    after_middle = peel_layer(after_guard, KEY_MIDDLE)
    print(f"[forward] middle peeled its layer, forwarding {len(after_middle)} B to NEXT_HOP  ✓")

    # Exit peels its layer → reads destination address + plaintext payload
    dest, cleartext = peel_exit_layer(after_middle, KEY_EXIT)
    assert dest == "93.184.216.34:80", f"exit saw wrong dest: {dest}"
    assert cleartext == PAYLOAD, "exit cleartext mismatch"
    print(f"[forward] exit dest={dest}  payload OK  ✓")


def test_return_path():
    enc_exit   = encrypt_for_return(RESPONSE, KEY_EXIT)
    enc_middle = encrypt_for_return(enc_exit,   KEY_MIDDLE)
    enc_guard  = encrypt_for_return(enc_middle, KEY_GUARD)

    recovered = decrypt_return(enc_guard, KEY_GUARD, KEY_MIDDLE, KEY_EXIT)
    assert recovered == RESPONSE, "return path decryption mismatch"
    print(f"[return] client recovered response  ✓")


if __name__ == "__main__":
    test_forward_path()
    test_return_path()
    print("\nAll tests passed.")
