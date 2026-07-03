# PPP — Setup & Configuration Guide

> **Primary use case is remote (VPS) deployment.** Local mode runs everything on one machine for development and testing only.


## Prerequisites (all modes)

| Requirement | Version |
| - | - |
| Python | 3.11 or 3.12 |
| pip | bundled with Python |
| Git | any recent |
| Android Studio | for Flutter mobile front-end |
| Node.js + npm | for React Native mobile client |


Clone the repository on every machine:

```
git clone \<repo-url\> ppp  
cd ppp
```

Create and populate the Python virtualenv:

```
python3 -m venv .venv  
.venv/bin/pip install \\  
  cryptography flask requests \\  
  scikit-learn pandas numpy \\  
  fastapi "uvicorn\[standard\]" pydantic \\  
  slowapi apscheduler httpx \\  
  pytest pytest-asyncio
```


## Local mode (testing only)

All 6 services run on `127.0.0.1` with different ports. No VPS required.

### Port layout

| Service | Port | Notes |
| - | - | - |
| Registry | 5000 | relay directory + blacklist API |
| Guard relay | 9001 | entry node, stats :8081 |
| Middle relay | 9002 | relay node, stats :8082 |
| Exit relay | 9003 | exit node, stats :8083 |
| ML detector | 8001 | anomaly detection FastAPI |
| Dashboard | 7000 | web UI |


### Start the stack

```
bash start.sh          \# reads local.env — no edits needed
```

### Verify

```
\# Health check  
curl http://127.0.0.1:5000/health  
  
\# End-to-end circuit test (3-hop ECDH → HTTP through example.com)  
.venv/bin/python test\_e2e.py  
  
\# ML service  
curl http://127.0.0.1:8001/health  
  
\# Dashboard  
open http://127.0.0.1:7000
```

### Stop

Press `Ctrl+C` in the terminal running `start.sh`.

### Mobile (emulator)

- **Flutter front-end** (`mobile\_front/`): open in Android Studio → Run on emulator.

  - Registry URL is pre-set to `http://10.0.2.2:5000` (emulator → host loopback).

- **React Native client** (`mobile/`): `npm install && npx react-native run-android`.


## Remote mode (VPS — production)

Four machines, each running one role. The registry machine also hosts ML and the dashboard.

```
┌──────────────────────────────────────────────────────────┐  
│  Machine 1 — Registry   registry :5000  ML :8001  UI :7000 │  
│  Machine 2 — Guard      relay :9001   stats :8080          │  
│  Machine 3 — Middle     relay :9001   stats :8080          │  
│  Machine 4 — Exit       relay :9001   stats :8080          │  
└──────────────────────────────────────────────────────────┘
```

### Step 1 — Fill in the env file

On your local machine:

```
cp vps.env.template vps.env
```

Edit `vps.env` — replace every `PLACEHOLDER` with the real public IP:

```
REGISTRY\_HOST=51.75.14.201  
REGISTRY\_URL=http://51.75.14.201:5000  
  
GUARD\_ADDR=51.75.14.202  
GUARD\_NEXT\_HOP=51.75.14.203:9001  
  
MIDDLE\_ADDR=51.75.14.203  
MIDDLE\_NEXT\_HOP=51.75.14.204:9001  
  
EXIT\_ADDR=51.75.14.204  
EXIT\_NEXT\_HOP=  
  
GUARD\_STATS\_URL=http://51.75.14.202:8080/stats  
MIDDLE\_STATS\_URL=http://51.75.14.203:8080/stats  
EXIT\_STATS\_URL=http://51.75.14.204:8080/stats
```

### Step 2 — Copy vps.env to every machine

```
scp vps.env user@51.75.14.202:~/ppp/   \# guard  
scp vps.env user@51.75.14.203:~/ppp/   \# middle  
scp vps.env user@51.75.14.204:~/ppp/   \# exit  
\# (registry machine already has it)
```

### Step 3 — Open firewall ports

Run on each VPS (UFW example):

```
\# Machine 1 — Registry  
ufw allow 5000/tcp   \# registry  
ufw allow 7000/tcp   \# dashboard  
ufw allow 8001/tcp   \# ML (optional: restrict to your IP)  
  
\# Machines 2, 3, 4 — Relays  
ufw allow 9001/tcp   \# relay traffic  
ufw allow 8080/tcp   \# stats (restrict to registry IP in production)
```

### Step 4 — Start each machine

Start exit and middle before guard, and registry last (it tries to reach stats at startup).

```
\# Machine 4 — exit  
ssh user@EXIT\_IP "cd ppp && bash start\_service.sh exit vps.env"  
  
\# Machine 3 — middle  
ssh user@MIDDLE\_IP "cd ppp && bash start\_service.sh middle vps.env"  
  
\# Machine 2 — guard  
ssh user@GUARD\_IP "cd ppp && bash start\_service.sh guard vps.env"  
  
\# Machine 1 — registry (last)  
ssh user@REGISTRY\_IP "cd ppp && bash start\_service.sh registry vps.env"
```

Or run each command directly in an SSH session / `screen` / `tmux`.

### Step 5 — Verify

```
\# Registry  
curl http://REGISTRY\_IP:5000/health  
  
\# ML  
curl http://REGISTRY\_IP:8001/health  
  
\# Relay stats  
curl http://GUARD\_IP:8080/stats  
curl http://MIDDLE\_IP:8080/stats  
curl http://EXIT\_IP:8080/stats  
  
\# Dashboard  
open http://REGISTRY\_IP:7000
```

### Step 6 — Mobile configuration for VPS

In **`mobile\_front/lib/main.dart`** (lines 8–9):

```
const String \_registryUrl = 'http://REGISTRY\_IP:5000';  
const String \_mlUrl       = 'http://REGISTRY\_IP:8001';
```

In **`mobile/App.js`** (line 25):

```
const REGISTRY\_URL = "http://REGISTRY\_IP:5000";
```

Rebuild and reinstall the app after changing these values.


## Environment variable reference

| Variable | Used by | Description |
| - | - | - |
| `PYTHON` | start scripts | path to venv python |
| `REGISTRY\_HOST/PORT/URL` | registry, dashboard, ML | registry address |
| `GUARD\_ADDR/PORT` | registry | guard's public address |
| `GUARD\_STATS\_PORT` | guard | port for stats HTTP server |
| `GUARD\_NEXT\_HOP` | guard | `MIDDLE\_IP:PORT` to forward to |
| `MIDDLE\_ADDR/PORT` | registry | middle's public address |
| `MIDDLE\_STATS\_PORT` | middle | port for stats HTTP server |
| `MIDDLE\_NEXT\_HOP` | middle | `EXIT\_IP:PORT` to forward to |
| `EXIT\_ADDR/PORT` | registry | exit's public address |
| `EXIT\_STATS\_PORT` | exit | port for stats HTTP server |
| `EXIT\_NEXT\_HOP` | exit | empty string (exit has no next hop) |
| `GUARD/MIDDLE/EXIT\_STATS\_URL` | ML, dashboard | full URL to each relay's `/stats` |
| `ML\_URL` | dashboard | ML service URL |
| `DASHBOARD\_PORT` | dashboard | port to serve UI on |
| `NODE\_TYPE` | relay | `guard` / `middle` / `exit` — for logging |
| `LISTEN\_PORT` | relay | TCP port to accept circuits on |
| `STATS\_PORT` | relay | TCP port for stats HTTP |
| `NEXT\_HOP` | relay | `HOST:PORT` of next relay, empty if exit |


> There is no `MY\_KEY` or any pre-shared key variable. All session keys are derived per-connection via X25519 ECDH — nothing to configure.


## Running the ML tests

```
cd MLL  
../.venv/bin/pytest tests/ -v
```

Expected: **33/33 passing**.


## Quick-start checklist

### Local

- [ ] `python3 -m venv .venv && .venv/bin/pip install ...`

- [ ] `bash start.sh`

- [ ] `curl http://127.0.0.1:5000/health` returns `\{"status":"ok",...\}`

- [ ] `.venv/bin/python test\_e2e.py` prints HTTP 200 from example.com

### Remote

- [ ] All 4 machines have the repo cloned and venv created

- [ ] `vps.env` filled with real IPs and copied to all machines

- [ ] Firewall ports open on each machine

- [ ] Services started in order: exit → middle → guard → registry

- [ ] `curl http://REGISTRY\_IP:5000/health` returns `\{"status":"ok",...\}`

- [ ] ML + dashboard reachable at `REGISTRY\_IP:8001` and `REGISTRY\_IP:7000`

- [ ] Mobile `REGISTRY\_URL` updated and app rebuilt

