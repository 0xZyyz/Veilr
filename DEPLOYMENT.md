# Production Deployment — 4 VMs, Docker + WireGuard

End-to-end guide to deploy the anonymous network on **4 VMs** using Docker Compose,
with a private WireGuard mesh so internal APIs are never exposed on the public
internet. The mobile client (React Native) talks only to the public proxy.

---

## 1. Topology

WireGuard mesh `10.10.0.0/24`:

```
┌───────────────────────────────────────────────────────────────────────┐
│ Control VM   10.10.0.5   registry + ml + dashboard + proxy              │
│              public: 7000 (dashboard, login)  8090 (proxy)  51820/udp   │
│                                                                         │
│ Guard VM     10.10.0.2   guard relay     public: 51820/udp only         │
│ Middle VM    10.10.0.3   middle relay    public: 51820/udp only         │
│ Exit VM      10.10.0.4   exit relay      public: 51820/udp only         │
└───────────────────────────────────────────────────────────────────────┘

Mobile app  ──HTTP──▶  proxy :8090  ──WireGuard──▶  registry + guard→middle→exit
```

What is reachable from the public internet:

| Service | Port | Public? | Protection |
| --- | --- | --- | --- |
| Dashboard | 7000 | yes | admin username/password login |
| Mobile proxy | 8090 | yes | open (user-facing `/browse`) |
| WireGuard | 51820/udp | yes | encrypted tunnel, peer keys |
| Registry | 5000 | **no** | bound to WireGuard IP + `X-API-Key` |
| Relay circuit | 9001 | **no** | bound to WireGuard IP |
| Relay stats | 8080 | **no** | bound to WireGuard IP + `X-API-Key` |
| ML | 8001 | optional | `X-API-Key` (firewall to admin IP if exposed) |

---

## 2. What to copy to each VM

**Recommended: clone the whole repository on every VM.** Docker builds each image
from this directory (build context `.`), and the extra files are harmless.

```bash
git clone <your-repo-url> ppp
cd ppp
```

You do **not** need the mobile app source on the VMs — it is built on your laptop.
WireGuard configs are **not** taken from the repo as-is; you fill in templates and
place the result at `/etc/wireguard/wg0.conf` on the host (Step 5).

<details>
<summary>Minimal subset per VM (optional — only if you don't want a full clone)</summary>

Every VM needs: `docker-compose.prod.yml`, `.env`.

| VM | Also needs |
| --- | --- |
| Control | `Dockerfile.{registry,ml,dashboard,proxy}`, `registry/`, `ml/`, `dashboard/`, `mobile/`, `crypto/` |
| Guard / Middle / Exit | `Dockerfile.relay`, `relay/`, `crypto/` |

</details>

---

## 3. Prerequisites

On **all 4 VMs**:

```bash
sudo apt update
sudo apt install -y docker.io docker-compose-plugin wireguard wireguard-tools
sudo usermod -aG docker $USER   # log out/in so docker runs without sudo
```

On your **laptop** (to build the mobile APK — see Step 9): Node.js 18+, JDK 17,
and Android Studio (Android SDK + platform-tools).

---

## 4. Generate secrets and WireGuard keys (once)

Pick any one machine (or your laptop) to generate everything, then distribute.

```bash
# 4a. Application secrets — generate strong values
openssl rand -hex 32      # → INTERNAL_API_KEY
openssl rand -hex 32      # → DASHBOARD_SECRET_KEY
openssl rand -base64 24   # → ADMIN_PASSWORD

# 4b. WireGuard keypairs (creates wireguard/keys/{guard,middle,exit,registry}.{private,public})
bash wireguard/generate_keys.sh
```

Keep the four `.private` keys secret. You will need each node's `.public` key on
the **other** nodes.

---

## 5. WireGuard mesh (host-level, one config per VM)

> **Shortcut:** instead of hand-editing the four templates below, run
> `scripts/render-wg.sh` — it reads `wireguard/keys/` (Step 4) and your 4 public IPs
> and writes ready-to-use configs to `wireguard/rendered/`:
> ```bash
> CONTROL_IP=1.2.3.4 GUARD_IP=1.2.3.5 MIDDLE_IP=1.2.3.6 EXIT_IP=1.2.3.7 \
>   EXIT_NIC=ens3  bash scripts/render-wg.sh
> ```
> Then skip to "Install and start on each VM" at the end of this section. The
> manual mapping below is for reference / debugging.

Replace these placeholders with **your** values:

| Placeholder | Meaning |
| --- | --- |
| `CONTROL_IP` | public IP of the control VM (registry/ml/dashboard/proxy) |
| `GUARD_IP` / `MIDDLE_IP` / `EXIT_IP` | public IP of each relay VM |
| `<role.private>` / `<role.public>` | keys from `wireguard/generate_keys.sh` |

Each node's config = **its own** private key + the **other three** nodes' public
keys and public IPs. `AllowedIPs` (the `10.10.0.x/32` values) never change.

**Control VM** — from `wireguard/registry.conf.template`:

```ini
[Interface]
PrivateKey = <registry.private>
Address    = 10.10.0.5/24
ListenPort = 51820

[Peer]                 # guard
PublicKey  = <guard.public>
AllowedIPs = 10.10.0.2/32
Endpoint   = GUARD_IP:51820

[Peer]                 # middle
PublicKey  = <middle.public>
AllowedIPs = 10.10.0.3/32
Endpoint   = MIDDLE_IP:51820

[Peer]                 # exit
PublicKey  = <exit.public>
AllowedIPs = 10.10.0.4/32
Endpoint   = EXIT_IP:51820
```

**Guard VM** (`guard.conf.template`): `PrivateKey = <guard.private>`, peers →
middle (`MIDDLE_IP`), exit (`EXIT_IP`), registry (`CONTROL_IP`).

**Middle VM** (`middle.conf.template`): `PrivateKey = <middle.private>`, peers →
guard (`GUARD_IP`), exit (`EXIT_IP`), registry (`CONTROL_IP`).

**Exit VM** (`exit.conf.template`): `PrivateKey = <exit.private>`, peers →
guard (`GUARD_IP`), middle (`MIDDLE_IP`), registry (`CONTROL_IP`). **Also** edit the
`PostUp`/`PostDown` lines: change `eth0` to the VM's real NIC (run `ip route | grep default`).

Install and start on **each** VM:

```bash
sudo cp /path/to/filled-config.conf /etc/wireguard/wg0.conf
sudo chmod 600 /etc/wireguard/wg0.conf
sudo systemctl enable --now wg-quick@wg0
```

Verify the mesh **before** Docker:

```bash
sudo wg show                 # each node shows handshakes with the other 3
ping -c1 10.10.0.5           # from a relay VM, reach the control VM
ping -c1 10.10.0.2           # from the control VM, reach the guard
```

---

## 6. Application secrets — `.env` on each VM

```bash
cp .env.prod.template .env
nano .env
```

Fill in (the **same** `INTERNAL_API_KEY` on all 4 VMs — this is how services
authenticate to each other):

```bash
INTERNAL_API_KEY=<the value from Step 4a>     # identical on all 4 VMs
ADMIN_USER=admin
ADMIN_PASSWORD=<the value from Step 4a>
DASHBOARD_SECRET_KEY=<the value from Step 4a>
```

`.env` is gitignored — it is never committed. `docker-compose.prod.yml` reads these
automatically; you do **not** edit the compose file.

---

## 7. Firewall (ufw)

```bash
# All 4 VMs:
sudo ufw allow 22/tcp
sudo ufw allow 51820/udp

# Control VM ONLY — public app ports:
sudo ufw allow 7000/tcp        # dashboard (login-gated)
sudo ufw allow 8090/tcp        # mobile proxy
# Optional: expose ML only to your admin IP (it is key-protected):
# sudo ufw allow from <YOUR_ADMIN_IP> to any port 8001 proto tcp

sudo ufw enable
```

Relay VMs need no extra inbound rules: 9001/8080 are bound to `10.10.0.x` and only
reachable through the tunnel.

---

## 8. Build and start (run on each VM)

WireGuard must already be up (Step 5). Then:

```bash
# Exit VM
docker compose -f docker-compose.prod.yml up -d --build exit

# Middle VM
docker compose -f docker-compose.prod.yml up -d --build middle

# Guard VM
docker compose -f docker-compose.prod.yml up -d --build guard

# Control VM (start last)
docker compose -f docker-compose.prod.yml up -d --build registry ml dashboard proxy
```

Check container logs:

```bash
docker compose -f docker-compose.prod.yml logs -f registry   # or guard / dashboard / ...
```

---

## 9. Verify the backend

```bash
# From the CONTROL VM (inside the WireGuard mesh):
curl http://10.10.0.5:5000/health                                            # 200, no key needed
curl -i http://10.10.0.5:5000/relays/guard                                   # 401 (no key)
curl http://10.10.0.5:5000/relays/guard -H "X-API-Key: $INTERNAL_API_KEY"    # 200
curl http://10.10.0.2:8080/stats        -H "X-API-Key: $INTERNAL_API_KEY"    # guard stats

# From your laptop (public internet):
curl -i --max-time 5 http://CONTROL_IP:5000/health      # should TIME OUT — registry is private
xdg-open http://CONTROL_IP:7000                          # dashboard → redirects to /login
curl -X POST http://CONTROL_IP:8090/browse \
     -H 'Content-Type: application/json' -d '{"url":"https://example.com"}'   # full circuit works
```

Log in to the dashboard at `http://CONTROL_IP:7000` with `ADMIN_USER` / `ADMIN_PASSWORD`.

---

## 10. Mobile app (React Native) — build the APK

The phone talks **only** to the public proxy (`POST /browse`). The repo's `mobile/`
folder contains the JS (`App.js`, `babel.config.js`, `.env`) but **not** the native
Android project, so you scaffold it once, then build.

> Run all of this on your **laptop**, not on a VM.

### 10.1 Point the app at your proxy

Edit `mobile/.env`:

```
PROXY_URL=http://CONTROL_IP:8090
```

### 10.2 Scaffold the native Android project (one time)

```bash
# Create a fresh RN 0.74.2 project next to the repo
npx @react-native-community/cli@latest init OnionBrowser --version 0.74.2
cd OnionBrowser

# Bring in this project's UI + config
cp /path/to/ppp/mobile/App.js        ./App.js
cp /path/to/ppp/mobile/babel.config.js ./babel.config.js
cp /path/to/ppp/mobile/.env          ./.env
rm -f App.tsx                          # use our App.js instead of the template

# Install the env plugin used by App.js (import { PROXY_URL } from '@env')
npm install
npm install --save-dev react-native-dotenv babel-plugin-module-resolver
```

`index.js` already does `import App from './App'`, which now resolves to our `App.js`.

### 10.3 Allow cleartext HTTP (the proxy is plain `http://`)

Android 9+ blocks cleartext by default. In
`OnionBrowser/android/app/src/main/AndroidManifest.xml`, add to the `<application>` tag:

```xml
<application
    android:usesCleartextTraffic="true"
    ... >
```

(Or put TLS in front of the proxy — see Step 12 — and use `https://` instead.)

### 10.4 Quick test on a device/emulator

```bash
# device connected via USB (adb) or an emulator running
npx react-native run-android
```

The app should load relays through the proxy and display the page.

### 10.5 Build a release APK to distribute

```bash
# 1. Create a signing key (once)
cd OnionBrowser/android/app
keytool -genkeypair -v -storetype PKCS12 \
  -keystore onion-release.keystore -alias onion \
  -keyalg RSA -keysize 2048 -validity 10000

# 2. Add credentials to android/gradle.properties
cat >> ../gradle.properties <<'EOF'
ONION_STORE_FILE=onion-release.keystore
ONION_KEY_ALIAS=onion
ONION_STORE_PASSWORD=your-store-password
ONION_KEY_PASSWORD=your-key-password
EOF
```

In `android/app/build.gradle`, inside `android { ... }` add a `signingConfigs.release`
block and reference it from `buildTypes.release`:

```gradle
signingConfigs {
    release {
        storeFile file(ONION_STORE_FILE)
        storePassword ONION_STORE_PASSWORD
        keyAlias ONION_KEY_ALIAS
        keyPassword ONION_KEY_PASSWORD
    }
}
buildTypes {
    release {
        signingConfig signingConfigs.release
        minifyEnabled true
        proguardFiles getDefaultProguardFile("proguard-android-optimize.txt"), "proguard-rules.pro"
    }
}
```

Build:

```bash
cd OnionBrowser/android
./gradlew assembleRelease
# → app/build/outputs/apk/release/app-release.apk
```

Install on a phone:

```bash
adb install app/build/outputs/apk/release/app-release.apk
```

---

## 11. Operations

```bash
# View / follow logs
docker compose -f docker-compose.prod.yml logs -f <service>

# Restart a service
docker compose -f docker-compose.prod.yml restart <service>

# Update after a git pull
git pull
docker compose -f docker-compose.prod.yml up -d --build <services-on-this-vm>

# Stop everything on a VM
docker compose -f docker-compose.prod.yml down
```

WireGuard restarts automatically on boot (`systemctl enable wg-quick@wg0`); containers
restart automatically (`restart: unless-stopped`).

---

## 12. Security hardening (recommended for real production)

- **TLS on public ports.** Put Caddy or nginx in front of the dashboard (7000) and
  proxy (8090) with Let's Encrypt certificates, then set `COOKIE_SECURE=1` for the
  dashboard so the admin session cookie is HTTPS-only. Switch the mobile app to
  `https://` and drop `usesCleartextTraffic`.
- **Rotate `INTERNAL_API_KEY`** if it is ever exposed — update `.env` on all 4 VMs
  and `docker compose ... up -d` to apply.
- **Restrict ML (8001)** to your admin IP via ufw if you don't need it public.
- **Back up** `wireguard/keys/` and your `.env` somewhere safe and out of git.

---

## 13. Troubleshooting

| Symptom | Likely cause |
| --- | --- |
| Dashboard shows `error` / no relays | `INTERNAL_API_KEY` differs between VMs → registry/stats return 401. Make it identical everywhere. |
| `curl …:5000/health` works from public internet | Registry is not bound to the WG IP, or WireGuard is down. Check `sudo wg show` and `BIND_ADDR` in compose. |
| Relay container restarts in a loop | It started before `wg0` existed (can't bind `10.10.0.x`). Ensure `wg-quick@wg0` is up, then `docker compose ... up -d`. |
| Proxy returns "Registry unreachable" | WireGuard tunnel between control VM and registry IP is down, or key mismatch. |
| Exit can't reach the internet | Wrong NIC name in the exit's WireGuard `PostUp`/`PostDown` rule. |
| Mobile app: network request failed | `usesCleartextTraffic` not set, or `PROXY_URL` wrong / proxy port 8090 not open in ufw. |
