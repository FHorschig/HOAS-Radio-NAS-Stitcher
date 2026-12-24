# HOAS-Radio-NAS-Stitcher (`radio_program`)

<p align="center">
  <img src="radio_program/logo.png" alt="Radio Program Stitcher logo" width="160" />
</p>

A cross-platform scheduled radio, podcast, and local-music stitcher built around a **shared Rust core (`radio_program/radio_core/`, exposed via UniFFI)**:

- **Home Assistant OS (HAOS) Add-on (`radio_program/`):** Stitches local router NAS music (`/media`), live radio streams (direct MP3/AAC, `.m3u`, `.pls`, HLS `.m3u8`), and RSS podcasts into one continuous Cast-compatible MP3 stream (`http://<YOUR-HA-IP>:8000/stream.mp3`), with a German-by-default (`DE | EN`) Web GUI via HA Ingress (`:8099`) and Google Cast control.
- **Standalone Native Android App (`android/`):** Pure Kotlin + Jetpack Compose + AndroidX Media3 (`ExoPlayer` + `MediaSessionService`) app with **no backend required**, backed by local device music folders via Android Storage Access Framework (SAF), live radio streams, RSS podcasts, and the exact same Rust scheduler, SQLite schema, shuffling, and 30-entry lookahead engine.

See [`design.md`](design.md) for the complete architecture, API contract, and technical specification.

---

## Architecture Overview

```text
                ┌───────────────────────────────────────────────┐
                │   Shared Rust Core (radio_program/radio_core) │
                │   SQLite WAL DB · Scheduler · Shuffling       │
                │   30-Entry Projector · Queue Now · RSS/M3U    │
                │   Native PCM Crossfade & Ramp-Down            │
                └──────────────┬─────────────────┬──────────────┘
                 UniFFI Python + C ABI       UniFFI Kotlin + JNI
                               │                 │
      ┌────────────────────────▼──┐         ┌────▼──────────────────────────┐
      │  HAOS Python Add-on       │         │  Native Android App (android/) │
      │  FastAPI + uvicorn[std]   │         │  Jetpack Compose + Media3 +    │
      │  FFmpeg + Cast (:8099)    │         │  Fast SAF Folder Scan (Offline)│
      │  MP3 Stream (:8000)       │         │  R8 Release APK · No server    │
      └───────────────────────────┘         └────────────────────────────────┘
```

---

## Deploying onto Home Assistant OS (HAOS)

### Prerequisites
1. **Google Cast integration:** Verify your Nest speakers and Speaker Groups appear in Home Assistant under **Settings → Devices & services → Google Cast**.
2. **Router NAS (optional):** Go to **Settings → System → Storage → Add network storage**, mount your router NAS share (SMB/NFS) with usage set to **Media**.
   - *Note:* If you add or modify Network Storage shares later, restart this add-on once so it picks up the updated `/media` mount.

### Option A (Recommended): Install from this GitHub Add-on Repository
1. In Home Assistant, go to **Settings → Add-ons → Add-on Store**.
2. Click **⋮** (top right) → **Repositories**, paste:
   ```text
   https://github.com/FHorschig/HOAS-Radio-NAS-Stitcher
   ```
   and click **Add** → **Close**.
3. Reload the Add-on Store page, scroll to **Radio Program Stitcher Add-on Repository**, click **Radio Program Stitcher**, and click **Install** *(the multi-stage Dockerfile compiles the Rust core and Python runtime automatically)*.
4. Enable **Show in sidebar** and click **Start**. Open **Radioprogramm** in the HA sidebar.

### Option B: Manual Local Add-on Copy (`/addons/radio_program/`)
1. Using the **Samba share** or **Advanced SSH & Web Terminal** add-on, copy the `radio_program` folder to **`/addons/radio_program/`** (for example `\\homeassistant\addons\radio_program\`).
   - Place it **one level directly under `/addons/`** (not `/addons/local/`).
2. Go to **Settings → Add-ons → Add-on Store → ⋮ (top right) → Check for updates** and refresh the browser if needed.
3. Scroll to **Local add-ons**, click **Radio Program Stitcher**, and click **Install**.
4. Enable **Show in sidebar** and click **Start**.

### Add-on Configuration & Updates
- **Options** (under the add-on's **Configuration** tab — all optional):
  - `timezone`: Leave blank to inherit the HA system timezone (falls back to `Europe/Berlin`).
  - `lan_host`: Leave blank to auto-detect the primary LAN IPv4 via HA Supervisor; set manually if HA has multiple NICs/VLANs.
  - `stream_url`: Optional full `http://` or `https://` URL (for example `https://radio-stream.homelab.internal/stream.mp3` behind a reverse proxy) advertised to Google Cast speakers and API clients. Overrides `lan_host` when set.
  - `proxy_secret`: Optional shared secret (`password?`). When set, non-Ingress HTTP requests to port `8099` must pass `X-Radio-Proxy-Secret` (HA Supervisor Ingress `172.30.32.2` and `GET /health` stay bypassed).
- **Standalone PWA & Nginx + Authelia SSO:** Port `8099/tcp` is exposed in `config.yaml` as **disabled (`null`) by default** — enable it only behind an authenticating reverse proxy (e.g. `https://radio.homelab.internal` with Authelia + `X-Radio-Proxy-Secret`), while exposing only port `8000` (no Authelia) on e.g. `https://radio-stream.homelab.internal/stream.mp3`. Note that Google Cast requires a publicly trusted TLS cert (e.g. Let's Encrypt DNS-01) for `https://` streams; otherwise use plain HTTP on the LAN.
- **Starting in a Home Assistant Routine:** Call `media_player.play_media` with `media_content_id: "https://radio-stream.homelab.internal/stream.mp3"` (or `http://<YOUR-HA-IP>:8000/stream.mp3`), `media_content_type: "audio/mpeg"`, and `extra: { title: "Radioprogramm", stream_type: "LIVE" }` — the engine wakes on demand and returns to dormant when stopped.
- **Audio & Web Performance (`v0.6.3`–`v0.9.0`):** Equal-power (`cos`/`sin`) native Rust PCM crossfading, `160 kbps` zero-reservoir MP3 encoding, `uvicorn[standard]` (`uvloop` + `httptools`), stream-safe GZip compression + `Link` preload hints on Ingress, two-stage initial/rebuffer cushions (`0.3 s`/`1.0 s` live radio, `0.2 s`/`0.5 s` HTTP podcasts with `9.0 s` file buffer & `12.0 s` HLS capacity), cold-start fast-burst pre-roll fill, UI-triggered parked/frozen-clock pre-warming on Cast open and program activation (never consuming podcasts or `manual_queue` before a listener joins), and installable standalone PWA support (`manifest.webmanifest`, maskable icons, safe-area padding, Authelia session-expiry handling).
- **Updating:** On Option A, click **Update** in the add-on panel when a new release lands; on Option B, replace `/addons/radio_program/` and click **Rebuild**. Multi-arch GHCR images (`amd64` + `aarch64`) can also be built via `.github/workflows/build-haos-addon.yaml`.
- **Full Nginx + Authelia, HA Routine/Script & Dashboard Notes:** See [`radio_program/DOCS.md`](radio_program/DOCS.md).

---

## Standalone Native Android App (`android/`)

The Android app runs completely standalone on-device (Android 8.0+ / API 26+) with no server or WebView:
- Pick any local music folder(s) via Android's native **Storage Access Framework** (`OpenDocumentTree` with persisted read permissions) with fast batched `DocumentsContract` directory scanning.
- Stream live radio (direct MP3/AAC, `.m3u`, `.pls`, HLS `.m3u8`) and RSS podcasts (with optional offline pre-caching and auto-delete after playback) natively via **AndroidX Media3 (`ExoPlayer` + `MediaSessionService`)** with background playback and lock-screen controls.
- Manage programs, scheduled slots, sources/content, global thumbs up/down votes, **Queue Now** (priority queue of up to 5 tracks/episodes with instant live-radio preemption), and the interactive **"Nächste 30" / "Up Next (30)"** queue directly in Jetpack Compose.
- Built-in **Update Check** in Settings pulls release metadata from the `android-apk` branch (`latest.json`).

### Prebuilt Release APKs & Upgrading to `v1.8.0+`
Prebuilt APKs are published on the [`android-apk`](https://github.com/FHorschig/HOAS-Radio-NAS-Stitcher/tree/android-apk) branch (latest: [`RadioProgram-v1.10.2-release.apk`](https://raw.githubusercontent.com/FHorschig/HOAS-Radio-NAS-Stitcher/android-apk/RadioProgram-v1.10.2-release.apk)).

> **Important — One-time uninstall required when upgrading from `v1.7.2` or earlier:**
> Starting with **`v1.8.0` (`versionCode 29`)**, published APKs are R8 full-mode minified, resource-shrunk, stripped (`arm64-v8a` + `x86_64`), and signed with a persistent release certificate (`CN=RadioProgram`, ~`13.8 MB` vs `~36 MB` for prior debug builds). Android rejects an in-place install over older debug-signed APKs. Before uninstalling an older debug build, export your configuration JSON (starting in `v1.8.1` / HAOS `0.6.5`, JSON export preserves local music folders, Music Contents with sanitized relative paths, and all local-music slots — just re-pick any custom SAF folder URI if empty on the new install). All future releases (`v1.8.x+`) upgrade in-place via the in-app updater.

### Building from Source

#### Prerequisites
- Rust toolchain (`rustup`) with Android targets:
  ```bash
  rustup target add aarch64-linux-android x86_64-linux-android
  ```
- Android SDK (API 35) + Android NDK (e.g., NDK 27/28) and JDK 17/21.

#### Build Steps
1. **Cross-compile the shared Rust core & generate Kotlin UniFFI bindings:**
   ```bash
   ./android/scripts/build_rust_android.sh
   ```
   This compiles and strips `libradio_core.so` (`lto = "thin"`, `codegen-units = 1`) for `arm64-v8a` and `x86_64` into `android/app/src/main/jniLibs/` and generates `android/app/src/main/java/uniffi/radio_core/radio_core.kt`. For faster local single-ABI builds during development, set `ANDROID_ABIS=arm64-v8a`.
2. **Build the R8-minified release (or debug) APK and run unit tests:**
   ```bash
   cd android
   gradle testDebugUnitTest assembleRelease   # or assembleDebug
   ```
   Or open `android/` directly in **Android Studio** and click **Run**. Release signing automatically reads `android/keystore.properties`, `ANDROID_KEYSTORE_*` env vars, or `~/.android/radio_program_signing.properties` (falling back to debug signing locally).
3. **Install onto a connected Android device:**
   ```bash
   adb install -r android/app/build/outputs/apk/release/app-release.apk
   ```

---

## Running a Test Server on Windows

You can run the full add-on locally on a Windows PC—including browser playback and casting to Google Nest speakers via `pychromecast`—either natively in Python or via Docker Desktop.

### Option 1: Native Windows (PowerShell — Recommended for Local Testing & Cast)

1. **Install Prerequisites (Python 3.12+, FFmpeg, and Rust):**
   ```powershell
   winget install Python.Python.3.12
   winget install Gyan.FFmpeg
   winget install Rustlang.Rustup
   ```
   Open a **new** PowerShell window so `PATH` updates take effect, then verify:
   ```powershell
   py -3.12 --version
   ffmpeg -version
   cargo --version
   ```

2. **Clone, Build Shared Rust Core, Create Virtual Environment & Install Dependencies:**
   ```powershell
   git clone https://github.com/FHorschig/HOAS-Radio-NAS-Stitcher.git
   cd HOAS-Radio-NAS-Stitcher\radio_program
   py -3.12 -m venv .venv
   .\.venv\Scripts\Activate.ps1
   pip install -r requirements-dev.txt
   python scripts\build_core.py
   New-Item -ItemType Directory -Force dev_data, dev_media | Out-Null
   ```
   *(Note: `requirements-dev.txt` automatically installs `tzdata` on Windows so `Europe/Berlin` timezones work out of the box.)*

   If `dev_media` is empty, generate a short test MP3 so local playback, shuffling, skipping, and song voting work immediately:
   ```powershell
   ffmpeg -y -f lavfi -i "sine=frequency=440:duration=15" -c:a libmp3lame dev_media\test_tone.mp3
   ```

3. **Start the Server (PowerShell):**
   ```powershell
   $env:DATA_DIR = ".\dev_data"
   $env:MEDIA_DIR = ".\dev_media"
   $env:TZ = "Europe/Berlin"
   # Optional: set your Windows PC LAN IPv4 if auto-detection picks WSL/VPN/Docker:
   # $env:LAN_HOST = "192.168.1.42"
   python -m app.main
   ```

   **Multi-root & Router NAS UNC shares on Windows:** Use `;` (Windows path separator, *not* `:`) when specifying multiple `MEDIA_DIR` roots:
   ```powershell
   $env:MEDIA_DIR = "nas=\\fritz.box\FRITZ.NAS\Music;local=.\dev_media"
   ```

   <details>
   <summary>Command Prompt (<code>cmd.exe</code>) alternative</summary>

   ```bat
   cd HOAS-Radio-NAS-Stitcher\radio_program
   .venv\Scripts\activate.bat
   set DATA_DIR=.\dev_data
   set MEDIA_DIR=.\dev_media
   set TZ=Europe/Berlin
   python -m app.main
   ```
   </details>

4. **Windows Firewall & Casting to Google Nest:**
   - Ensure your Windows network profile is **Private** and allow inbound TCP port **`8000`** so Google Nest speakers can pull `http://<YOUR-PC-LAN-IP>:8000/stream.mp3` (run in an elevated Administrator PowerShell):
     ```powershell
     New-NetFirewallRule `
       -DisplayName "Radio Program Stitcher Stream" `
       -Direction Inbound -Protocol TCP -LocalPort 8000 -Action Allow
     ```
   - Check `ipconfig` and set `$env:LAN_HOST` to your real Wi-Fi/Ethernet IPv4 if WSL, Hyper-V, or a VPN adapter is selected first.

5. **Verify the Running Windows Test Server (in a second PowerShell):**
   - Open **`http://localhost:8099`** in your browser for the Web GUI.
   - Open **`http://localhost:8000/stream.mp3`** in a browser tab or VLC/ffplay to hear the live stitched MP3 stream.
   - Quick API & security checks:
     ```powershell
     Invoke-RestMethod http://localhost:8099/api/status
     Invoke-WebRequest -Method Head http://localhost:8000/stream.mp3 | Select-Object StatusCode, Headers
     # Port 8000 must block admin endpoints with 404:
     try { Invoke-WebRequest http://localhost:8000/api/programs } catch { $_.Exception.Response.StatusCode.value__ }
     ```
   - Press `Ctrl+C` in the server terminal to stop cleanly.

### Option 2: Docker Desktop on Windows (PowerShell)
Tests the exact Linux container image that HAOS builds (compiles the Rust core in Docker; omits `pychromecast`):
```powershell
docker build -t radio-program .\radio_program
docker run --rm -p 8099:8099 -p 8000:8000 `
  -e TZ=Europe/Berlin `
  -v "${PWD}\dev_data:/data" `
  -v "${PWD}\dev_media:/media:ro" `
  radio-program
```

---

## Running Locally on Linux / macOS

```bash
cd radio_program
mkdir -p dev_data dev_media
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements-dev.txt
python scripts/build_core.py
DATA_DIR=./dev_data MEDIA_DIR=./dev_media TZ=Europe/Berlin python -m app.main
```

For multiple media roots on Linux/macOS, separate entries with `:`:
```bash
MEDIA_DIR="nas=/mnt/nas:local=./dev_media" DATA_DIR=./dev_data TZ=Europe/Berlin python -m app.main
```

- **Web GUI:** `http://localhost:8099`
- **MP3 Stream:** `http://localhost:8000/stream.mp3`

---

## Quality & Test Gate

1. **Shared Rust Core (`radio_program/radio_core/`):**
   ```bash
   cargo fmt --check && cargo test && cargo clippy --all-targets -- -D warnings
   ```
2. **HAOS Python Add-on (`radio_program/`, after `python scripts/build_core.py`):**
   ```bash
   ruff format --check . \
     && ruff check . \
     && pylint --max-statements=8 app/ \
     && pylint --max-statements=15 tests/ \
     && mypy app/ \
     && pytest --timeout=1 --disable-socket --allow-unix-socket
   ```
   *(On Windows, run `pytest --timeout=1` without `--disable-socket`.)*
3. **Android App (`android/`, after `./android/scripts/build_rust_android.sh` and host `python scripts/build_core.py`):**
   ```bash
   gradle testDebugUnitTest assembleRelease
   apksigner verify --print-certs app/build/outputs/apk/release/app-release.apk
   ```
