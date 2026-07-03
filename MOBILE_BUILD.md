# Mobile App — Build Guide (React Native)

Step-by-step to build the Android app from the `mobile/` folder and connect it to
your deployed network.

The app is **pure UI**: it sends a URL to the **proxy** (`POST /browse` on the
control VM) and shows the response. All onion crypto happens server-side in
`mobile/client_proxy.py`. The phone never talks to the registry or the relays —
only to the public proxy on port `8090`.

> The repo's `mobile/` folder has the JavaScript (`App.js`, `babel.config.js`,
> `.env`) but **not** the native Android project, so you scaffold it once, then build.
> Do all of this on your **laptop/desktop**, not on a VM.

---

## How traffic flows (and the HTTPS note)

```
Phone ──HTTP POST /browse──▶ Proxy (control VM :8090)
                                │  builds 3-hop onion circuit
                                ▼
                     Guard ─▶ Middle ─▶ Exit ──TLS(:443)──▶ destination website
```

- **Phone → proxy:** plain HTTP by default (see Step 5 about cleartext). Put TLS in
  front of the proxy for real production.
- **Exit → destination:** when the target is `https://` (port 443) the exit performs
  a real TLS handshake to the site, so that leg **is** HTTPS. Note the exit terminates
  this TLS itself, so a malicious exit could read the content — this is a known
  difference from real Tor's end-to-end TLS.

---

## 0. Prerequisites (install once)

| Tool | Notes |
| --- | --- |
| Node.js 18+ | `node -v` |
| JDK 17 | `java -version` — Temurin/OpenJDK 17 |
| Android Studio | installs the Android SDK + `adb` + an emulator |
| Android SDK env | `ANDROID_HOME` set, `platform-tools` on `PATH` |

Set the SDK environment (Linux/macOS — add to `~/.bashrc` or `~/.zshrc`):

```bash
export ANDROID_HOME=$HOME/Android/Sdk
export PATH=$PATH:$ANDROID_HOME/platform-tools:$ANDROID_HOME/emulator
```

Verify:

```bash
adb --version
node -v
java -version
```

---

## 1. Point the app at your proxy

Edit `mobile/.env` in the repo and set the control VM's public IP:

```
PROXY_URL=http://CONTROL_IP:8090
```

(`10.0.2.2` is only for an emulator talking to a proxy on the same laptop.)

---

## 2. Scaffold the native Android project (one time)

Create a fresh React Native 0.74.2 project, then drop in this app's files:

```bash
# from a folder NEXT TO the repo (not inside it)
npx @react-native-community/cli@latest init OnionBrowser --version 0.74.2
cd OnionBrowser
```

> If the CLI errors on the version, pin it: `npx @react-native-community/cli@13.6.9 init OnionBrowser --version 0.74.2`.

Copy this project's UI + config into the scaffold (adjust the path to your clone):

```bash
PPP=../ppp          # path to your cloned repo
cp "$PPP/mobile/App.js"          ./App.js
cp "$PPP/mobile/babel.config.js" ./babel.config.js
cp "$PPP/mobile/.env"            ./.env
rm -f App.tsx                     # use our App.js, not the template's App.tsx
```

`index.js` already does `import App from './App'`, which now resolves to `App.js`.

---

## 3. Install dependencies

```bash
npm install
npm install --save-dev react-native-dotenv babel-plugin-module-resolver
```

`react-native-dotenv` is what makes `import { PROXY_URL } from '@env'` work (it's
wired up in `babel.config.js`).

---

## 4. Allow cleartext HTTP

The proxy is plain `http://`, and Android 9+ blocks cleartext by default. Edit
`android/app/src/main/AndroidManifest.xml` and add `usesCleartextTraffic` to the
`<application>` tag:

```xml
<application
    android:usesCleartextTraffic="true"
    android:name=".MainApplication"
    ... >
```

(If you front the proxy with TLS instead, use `https://` in `.env` and skip this.)

---

## 5. Run it for testing (debug build)

Connect a phone over USB with USB-debugging enabled, **or** start an emulator from
Android Studio. Then:

```bash
# terminal 1 — JS bundler
npx react-native start

# terminal 2 — build, install, launch the debug app
npx react-native run-android
```

Type a URL (e.g. `https://example.com`) and tap **Send**. You should see the page
text and a `guard-01 → middle → exit` circuit line.

> Testing on a **physical phone**: the phone must reach `CONTROL_IP:8090`. Over
> mobile data / the internet that's the public IP (port 8090 open in ufw). On the
> same Wi-Fi as your laptop you could instead point `PROXY_URL` at the laptop's LAN IP.

---

## 6. Build a release APK (to distribute / install standalone)

### 6.1 Create a signing key (once)

```bash
cd android/app
keytool -genkeypair -v -storetype PKCS12 \
  -keystore onion-release.keystore -alias onion \
  -keyalg RSA -keysize 2048 -validity 10000
# remember the passwords you set
cd ../..
```

### 6.2 Add the credentials to `android/gradle.properties`

```properties
ONION_STORE_FILE=onion-release.keystore
ONION_KEY_ALIAS=onion
ONION_STORE_PASSWORD=your-store-password
ONION_KEY_PASSWORD=your-key-password
```

### 6.3 Reference the key in `android/app/build.gradle`

Inside the `android { ... }` block:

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

### 6.4 Build

```bash
cd android
./gradlew assembleRelease
# → app/build/outputs/apk/release/app-release.apk
```

(For a Play Store upload bundle instead: `./gradlew bundleRelease` → `.aab`.)

### 6.5 Install on a phone

```bash
adb install app/build/outputs/apk/release/app-release.apk
```

Or copy the `.apk` to the phone and open it (enable "install from unknown sources").

---

## 7. Rebuilding after you change the proxy IP

The `PROXY_URL` is baked in at build time. If the control VM's IP changes, edit
`.env`, then rebuild:

```bash
# debug
npx react-native run-android
# or release
cd android && ./gradlew assembleRelease
```

---

## 8. Troubleshooting

| Symptom | Fix |
| --- | --- |
| `Network request failed` / blank response | `usesCleartextTraffic` not set (Step 4), or `PROXY_URL` wrong, or port 8090 not open in ufw on the control VM. |
| App can't reach proxy on a real phone | Phone isn't on a network that can route to `CONTROL_IP:8090`. Test with `curl http://CONTROL_IP:8090/health` from another machine. |
| `SDK location not found` | Create `android/local.properties` with `sdk.dir=/home/<you>/Android/Sdk`. |
| `import { PROXY_URL } from '@env'` is undefined | `react-native-dotenv` not installed (Step 3) or `babel.config.js` not copied; clear cache: `npx react-native start --reset-cache`. |
| Metro / build cache weirdness | `cd android && ./gradlew clean`, then rebuild. |
| `adb: no devices` | Enable USB debugging on the phone, or start an emulator; check `adb devices`. |
| Proxy returns `502 / circuit error` | Backend issue, not the app — check the relay/registry containers (see DEPLOYMENT.md §13). |
