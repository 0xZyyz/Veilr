# Anonymous Network — Team Guide
## What to Edit · How to Run · Local vs VPS

---

## Table of Contents

1. [Project Structure](#1-project-structure)
2. [Two Deployment Modes](#2-two-deployment-modes)
3. [One-Time Setup (both modes)](#3-one-time-setup-both-modes)
4. [Mode A — Local (all nodes on one machine)](#4-mode-a--local-all-nodes-on-one-machine)
5. [Mode B — VPS (one machine per node)](#5-mode-b--vps-one-machine-per-node)
6. [Student Responsibilities — What to Edit](#6-student-responsibilities--what-to-edit)
7. [Mobile App Setup](#7-mobile-app-setup)
8. [How to Verify Everything Works](#8-how-to-verify-everything-works)
9. [Switching Between Modes](#9-switching-between-modes)
10. [Docker Alternative](#10-docker-alternative)

---

## 1. Project Structure

```
ppp/
├── crypto/
│   ├── onion.py          ← Student 3 — AES-256-GCM onion build/peel
│   └── test_onion.py     ← crypto self-test (run first)
│
├── registry/
│   └── registry.py       ← Student 1 — Flask directory service
│
├── relay/
│   └── relay.py          ← Student 2 — runs as guard, middle, or exit
│
├── ml/
│   ├── anomaly.py        ← Student 4 — Isolation Forest detector
│   └── capture.py        ← stats collector (used by anomaly.py)
│
├── dashboard/
│   ├── app.py            ← admin web UI backend (Flask)
│   └── templates/
│       └── index.html    ← admin web UI frontend
│
├── mobile/
│   ├── App.js            ← Student 5 — React Native app
│   └── onion_client.js   ← JS crypto (mirrors onion.py)
│
├── local.env             ← CONFIG for local mode (ready to use)
├── vps.env.template      ← CONFIG template for VPS mode (fill in IPs)
├── start.sh              ← starts ALL services locally (reads local.env)
├── start_service.sh      ← starts ONE service on a VPS (reads vps.env)
└── GUIDE.md              ← this file
```

---

## 2. Two Deployment Modes

| | Local mode | VPS mode |
|---|---|---|
| **Machines** | 1 laptop / desktop | 4 VMs or cloud VPS |
| **Config file** | `local.env` (ready) | `vps.env` (fill in IPs) |
| **How to start** | `bash start.sh` | `bash start_service.sh <role>` |
| **Node addresses** | `127.0.0.1` with ports 9001/9002/9003 | each node's own public IP, all on port 9001 |
| **WireGuard** | not needed | optional (adds encrypted inter-relay transport) |

**You do not need to change any Python code when switching modes.** All addresses, ports, and keys are read from the env file. Only the env file changes.

---

## 3. One-Time Setup (both modes)

Run once on every machine that will run Python services:

```bash
# Clone / copy the project, then:
cd /path/to/ppp

# Create virtualenv and install all Python dependencies
python3 -m venv .venv
.venv/bin/pip install cryptography flask requests scikit-learn pandas numpy

# Verify the crypto module works
.venv/bin/python crypto/test_onion.py
# Expected: "All tests passed."
```

---

## 4. Mode A — Local (all nodes on one machine)

### What `local.env` already sets

| Variable | Value | Meaning |
|---|---|---|
| `GUARD_ADDR` | `127.0.0.1` | guard listens on localhost |
| `GUARD_PORT` | `9001` | guard TCP port |
| `GUARD_STATS_PORT` | `8081` | guard stats HTTP port |
| `MIDDLE_ADDR` | `127.0.0.1` | middle listens on localhost |
| `MIDDLE_PORT` | `9002` | middle TCP port (different from guard!) |
| `MIDDLE_STATS_PORT` | `8082` | middle stats HTTP port |
| `EXIT_ADDR` | `127.0.0.1` | exit listens on localhost |
| `EXIT_PORT` | `9003` | exit TCP port |
| `EXIT_STATS_PORT` | `8083` | exit stats HTTP port |
| `REGISTRY_URL` | `http://127.0.0.1:5000` | used by ML and dashboard |

### Step 1 — Edit nothing (local.env is ready)

The keys in `local.env` are test keys (`aa...aa`, `bb...bb`, `cc...cc`). You can change them later, but they work as-is.

### Step 2 — Start everything with one command

```bash
bash start.sh
# or explicitly:
bash start.sh local.env
```

Output:
```
[1/6] Starting registry on :5000...
[2/6] Starting exit relay on :9003  stats :8083...
[3/6] Starting middle relay on :9002  stats :8082...
[4/6] Starting guard relay on :9001  stats :8081...
[5/6] Starting ML anomaly detector...
[6/6] Starting dashboard on :7000...
═══════════════════════════════════════════════════
  All services running. Press Ctrl+C to stop.
  Registry  → http://127.0.0.1:5000/health
  Dashboard → http://127.0.0.1:7000
  Guard     → 127.0.0.1:9001   (stats :8081)
  Middle    → 127.0.0.1:9002   (stats :8082)
  Exit      → 127.0.0.1:9003   (stats :8083)
═══════════════════════════════════════════════════
```

Press `Ctrl+C` to stop everything cleanly.

### Step 3 — Open the dashboard

```
http://127.0.0.1:7000
```

### Step 4 — Test the relay chain manually

In a second terminal (while `start.sh` is running):

```bash
.venv/bin/python - << 'EOF'
import sys, socket, struct
sys.path.insert(0, "crypto")
from onion import build_onion, decrypt_return

KEY_GUARD  = bytes.fromhex("aa" * 32)
KEY_MIDDLE = bytes.fromhex("bb" * 32)
KEY_EXIT   = bytes.fromhex("cc" * 32)

circuit = {
    "guard":  {"addr": "127.0.0.1", "port": 9001, "key": KEY_GUARD},
    "middle": {"addr": "127.0.0.1", "port": 9002, "key": KEY_MIDDLE},
    "exit":   {"addr": "127.0.0.1", "port": 9003, "key": KEY_EXIT},
    "dest":   {"addr": "93.184.216.34", "port": 80},
}
payload = b"GET / HTTP/1.0\r\nHost: example.com\r\nConnection: close\r\n\r\n"
onion   = build_onion(payload, circuit)

s = socket.socket()
s.settimeout(20)
s.connect(("127.0.0.1", 9001))
s.sendall(struct.pack(">I", len(onion)) + onion)

raw = b""
while len(raw) < 4:
    raw += s.recv(4 - len(raw))
length = struct.unpack(">I", raw)[0]

resp = b""
while len(resp) < length:
    resp += s.recv(length - len(resp))
s.close()

plain = decrypt_return(resp, KEY_GUARD, KEY_MIDDLE, KEY_EXIT)
print(plain[:300].decode(errors="replace"))
EOF
```

You should see the HTML of `example.com` printed in the terminal.

---

## 5. Mode B — VPS (one machine per node)

### Step 1 — Fill in `vps.env`

```bash
cp vps.env.template vps.env
nano vps.env   # or any editor
```

Replace every `*_PUBLIC_IP` placeholder with the real public IPv4 of that machine:

```bash
# Example after filling in:
REGISTRY_HOST=51.75.14.201
REGISTRY_URL=http://51.75.14.201:5000

GUARD_ADDR=51.75.14.202
GUARD_NEXT_HOP=51.75.14.203:9001

MIDDLE_ADDR=51.75.14.203
MIDDLE_NEXT_HOP=51.75.14.204:9001

EXIT_ADDR=51.75.14.204
EXIT_NEXT_HOP=
```

### Step 2 — Copy `vps.env` to every machine

```bash
scp vps.env user@51.75.14.201:~/ppp/
scp vps.env user@51.75.14.202:~/ppp/
scp vps.env user@51.75.14.203:~/ppp/
scp vps.env user@51.75.14.204:~/ppp/
```

### Step 3 — Run on each machine

Each machine runs only its own role. Open a terminal (or use `tmux`) on each VPS:

```bash
# On registry VPS (51.75.14.201) — starts registry + dashboard + ML
bash start_service.sh registry vps.env

# On guard VPS (51.75.14.202)
bash start_service.sh guard vps.env

# On middle VPS (51.75.14.203)
bash start_service.sh middle vps.env

# On exit VPS (51.75.14.204)
bash start_service.sh exit vps.env
```

### Step 4 — Open firewall ports on each VPS

| VPS | Ports to open |
|---|---|
| Registry | TCP 5000, TCP 7000 |
| Guard | TCP 9001, TCP 8080 |
| Middle | TCP 9001, TCP 8080 |
| Exit | TCP 9001, TCP 8080 |

Ubuntu/Debian:
```bash
sudo ufw allow 9001/tcp
sudo ufw allow 8080/tcp
```

### Step 5 — Dashboard

```
http://REGISTRY_PUBLIC_IP:7000
```

---

## 6. Student Responsibilities — What to Edit

### Student 1 — `registry/registry.py`

**What it does:** Flask API that stores relay addresses and blacklist state.

**What you might need to change:**
- Nothing for basic operation — the relay table is built from env vars.
- If you want to add more relays of the same type, add them to the `RELAYS` dict after the existing ones.
- The `/register` endpoint is already there if you want relays to register themselves dynamically.

**How to run it alone (for development):**
```bash
# Local mode defaults (127.0.0.1, ports 9001/9002/9003)
.venv/bin/python registry/registry.py

# Custom addresses:
GUARD_ADDR=10.0.0.1 GUARD_PORT=9001 .venv/bin/python registry/registry.py
```

**How to test it:**
```bash
curl http://127.0.0.1:5000/health
curl http://127.0.0.1:5000/relays/guard
curl http://127.0.0.1:5000/relays/middle
curl http://127.0.0.1:5000/relays/exit
```

---

### Student 2 — `relay/relay.py`

**What it does:** The forwarding node. Exactly the same code runs as guard, middle, or exit — the role is set by environment variables.

**What you might need to change:**
- The `handle_connection` function if you want to change forwarding behaviour.
- Stats collection if you add new metrics.

**How to run each relay alone:**
```bash
# Exit (no next hop — it connects to the real internet)
MY_KEY="cc"*32 \
NEXT_HOP="" \
NODE_TYPE=exit \
LISTEN_PORT=9003 \
STATS_PORT=8083 \
  .venv/bin/python relay/relay.py

# Middle (forwards to exit)
MY_KEY="bb"*32 \
NEXT_HOP=127.0.0.1:9003 \
NODE_TYPE=middle \
LISTEN_PORT=9002 \
STATS_PORT=8082 \
  .venv/bin/python relay/relay.py

# Guard (forwards to middle)
MY_KEY="aa"*32 \
NEXT_HOP=127.0.0.1:9002 \
NODE_TYPE=guard \
LISTEN_PORT=9001 \
STATS_PORT=8081 \
  .venv/bin/python relay/relay.py
```

**Actual commands (copy-paste, using proper hex keys):**
```bash
# Terminal 1 — exit
MY_KEY=cccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccc \
NEXT_HOP="" NODE_TYPE=exit LISTEN_PORT=9003 STATS_PORT=8083 \
  .venv/bin/python relay/relay.py

# Terminal 2 — middle
MY_KEY=bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb \
NEXT_HOP=127.0.0.1:9003 NODE_TYPE=middle LISTEN_PORT=9002 STATS_PORT=8082 \
  .venv/bin/python relay/relay.py

# Terminal 3 — guard
MY_KEY=aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa \
NEXT_HOP=127.0.0.1:9002 NODE_TYPE=guard LISTEN_PORT=9001 STATS_PORT=8081 \
  .venv/bin/python relay/relay.py
```

**How to check it's running:**
```bash
curl http://127.0.0.1:8081/stats   # guard
curl http://127.0.0.1:8082/stats   # middle
curl http://127.0.0.1:8083/stats   # exit
```

---

### Student 3 — `crypto/onion.py`

**What it does:** AES-256-GCM onion encryption. Used by the relay (peel_layer) and the mobile client (build_onion).

**What you might need to change:**
- The layer format if the team decides to add headers (e.g., timestamps, circuit IDs).
- Nothing else — the current implementation is complete and tested.

**How to run the tests:**
```bash
.venv/bin/python crypto/test_onion.py
# Must print: "All tests passed."
```

**This file is imported by relay.py and mobile/onion_client.js.** If you change the wire format here, you must update the JS port too.

---

### Student 4 — `ml/anomaly.py` and `ml/capture.py`

**What it does:** Collects relay stats every 10 seconds, extracts features, trains an Isolation Forest, detects anomalies, and calls `/blacklist` on the registry when a relay looks bad.

**What you might need to change:**
- `BLACKLIST_SCORE` in `anomaly.py` (line ~40): threshold for blacklisting. Currently `-0.3`. Lower (more negative) = stricter.
- `contamination` in `AnomalyDetector.__init__`: expected fraction of anomalies. Currently `0.05` (5%).
- The feature list in `FEATURE_COLS` if you want to add more metrics.
- The `reason` logic in `main()` to classify anomaly types more precisely.

**How to run it alone (relays must be running first):**
```bash
GUARD_STATS_URL=http://127.0.0.1:8081/stats \
MIDDLE_STATS_URL=http://127.0.0.1:8082/stats \
EXIT_STATS_URL=http://127.0.0.1:8083/stats \
REGISTRY_URL=http://127.0.0.1:5000 \
  .venv/bin/python ml/anomaly.py
```

**How to test anomaly injection (separate terminal while everything is running):**
```bash
# Send 100 random packets to the guard to trigger a high error rate
.venv/bin/python - << 'EOF'
import socket, struct, os, time
for i in range(100):
    s = socket.socket()
    s.connect(("127.0.0.1", 9001))
    data = os.urandom(100)
    s.sendall(struct.pack(">I", len(data)) + data)
    try:
        s.recv(4)
    except:
        pass
    s.close()
    time.sleep(0.05)
print("Injection done.")
EOF
```

After the next ML collect cycle (up to 10 seconds), you should see an anomaly alert in the ML logs and in the dashboard.

---

### Student 5 — `mobile/App.js` and `mobile/onion_client.js`

**What to edit in `App.js`:**

**Line ~34 — `REGISTRY_URL`:** Change this based on how you're testing:

| Situation | Value |
|---|---|
| Android emulator on same machine | `"http://10.0.2.2:5000"` |
| Real Android device, same WiFi | `"http://192.168.x.x:5000"` (your machine's LAN IP) |
| iOS Simulator on same machine | `"http://127.0.0.1:5000"` |
| VPS mode | `"http://REGISTRY_PUBLIC_IP:5000"` |

**Lines ~40-44 — `KEYS`:** Must match the `MY_KEY` used when starting each relay. With the default keys:
```js
const KEYS = {
  guard:  new Uint8Array(32).fill(0xaa),   // matches MY_KEY=aa...aa
  middle: new Uint8Array(32).fill(0xbb),   // matches MY_KEY=bb...bb
  exit:   new Uint8Array(32).fill(0xcc),   // matches MY_KEY=cc...cc
};
```

**Line ~100 — `destAddr`:** Currently hardcoded to `93.184.216.34` (example.com). For real usage, add a DNS lookup before building the onion.

**How to install and run:**
```bash
cd mobile
npm install
# Android:
npx react-native run-android
# iOS:
npx react-native run-ios
```

**`onion_client.js` — do not edit unless Student 3 changes `onion.py`.** It must stay in sync with the Python crypto.

---

## 7. Mobile App Setup

The mobile app asks the registry for relay addresses at every request. You don't hardcode relay IPs in the mobile app.

### What happens when you press Send:

1. App calls `GET /relays/guard`, `GET /relays/middle`, `GET /relays/exit` on the registry.
2. Registry returns the address + port for each relay (taken from `local.env` or `vps.env`).
3. App uses those addresses to build the 3-layer onion.
4. App connects to `guard.addr:guard.port` via TCP and sends the onion.
5. App receives encrypted response, decrypts 3 layers, shows the result.

### If the app can't reach the registry

- Check that the registry is running: `curl http://127.0.0.1:5000/health`
- For Android emulator: use `10.0.2.2` not `127.0.0.1`
- For real device: find your machine's LAN IP (`ip a` on Linux) and use that
- Make sure no firewall blocks port 5000 on your development machine

---

## 8. How to Verify Everything Works

### Quick checks (run in order)

```bash
# 1. Crypto: must print "All tests passed."
.venv/bin/python crypto/test_onion.py

# 2. Registry health (must return JSON with status: ok)
curl http://127.0.0.1:5000/health

# 3. Registry relay list (must return guard info with addr and port)
curl http://127.0.0.1:5000/relays/guard

# 4. Relay stats (must return JSON with bytes_in, packets_in etc.)
curl http://127.0.0.1:8081/stats   # guard
curl http://127.0.0.1:8082/stats   # middle
curl http://127.0.0.1:8083/stats   # exit

# 5. Dashboard (must return HTML)
curl -s http://127.0.0.1:7000 | head -5
```

### Full end-to-end relay test

```bash
.venv/bin/python - << 'EOF'
import sys, socket, struct
sys.path.insert(0, "crypto")
from onion import build_onion, decrypt_return

K_G = bytes.fromhex("aa" * 32)
K_M = bytes.fromhex("bb" * 32)
K_E = bytes.fromhex("cc" * 32)

circuit = {
    "guard":  {"addr": "127.0.0.1", "port": 9001, "key": K_G},
    "middle": {"addr": "127.0.0.1", "port": 9002, "key": K_M},
    "exit":   {"addr": "127.0.0.1", "port": 9003, "key": K_E},
    "dest":   {"addr": "93.184.216.34", "port": 80},
}
payload = b"GET / HTTP/1.0\r\nHost: example.com\r\nConnection: close\r\n\r\n"
onion   = build_onion(payload, circuit)

s = socket.socket()
s.settimeout(20)
s.connect(("127.0.0.1", 9001))
s.sendall(struct.pack(">I", len(onion)) + onion)

hdr = b""
while len(hdr) < 4:
    hdr += s.recv(4 - len(hdr))
length = struct.unpack(">I", hdr)[0]

body = b""
while len(body) < length:
    body += s.recv(length - len(body))
s.close()

plain = decrypt_return(body, K_G, K_M, K_E)
print(plain[:400].decode(errors="replace"))
EOF
```

If you see `HTTP/1.0 200 OK` followed by HTML, the entire chain is working correctly.

---

## 9. Switching Between Modes

All code reads from environment variables. To switch:

```bash
# Switch to local mode
bash start.sh local.env

# Switch to VPS mode (after filling in vps.env)
# On each VPS:
bash start_service.sh <role> vps.env
```

No code changes are needed. The only file that changes is the `.env` file.

### Changing keys

Edit `local.env` or `vps.env`:
```bash
GUARD_KEY=<64 hex characters>   # 32 bytes = 64 hex chars
MIDDLE_KEY=<64 hex characters>
EXIT_KEY=<64 hex characters>
```

Then update `KEYS` in `mobile/App.js` to match.

Generate a real random key:
```bash
python3 -c "import os; print(os.urandom(32).hex())"
```

---

## 10. Docker Alternative

If you prefer Docker over running processes directly:

```bash
# Local mode (everything in containers on the same machine)
docker-compose up --build

# Dashboard: http://localhost:7000
# Registry:  http://localhost:5000/health
# Guard stats: http://localhost:8081/stats
```

The Docker setup uses the same env vars, configured inside `docker-compose.yml`. If you change keys or ports in `local.env`, also update them in `docker-compose.yml`.

For VPS with Docker: use `docker-compose.prod.yml` and fill in the WireGuard config templates in `wireguard/`. See `wireguard/generate_keys.sh` for key generation.

---

## Port Reference

| Service | Local port | VPS port | Notes |
|---|---|---|---|
| Registry API | 5000 | 5000 | mobile + ML + dashboard |
| Guard relay | 9001 | 9001 | mobile connects here |
| Middle relay | 9002 | 9001 | not internet-facing in VPS mode |
| Exit relay | 9003 | 9001 | not internet-facing in VPS mode |
| Guard stats | 8081 | 8080 | ML polling |
| Middle stats | 8082 | 8080 | ML polling |
| Exit stats | 8083 | 8080 | ML polling |
| Dashboard | 7000 | 7000 | admin web UI |

> **Why different ports locally?** Because all nodes share the same IP (`127.0.0.1`), they need different ports to coexist. On VPS, each node has its own IP so they all use port 9001.
