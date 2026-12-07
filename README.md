# HOAS-Radio-NAS-Stitcher (`radio_program`)

Home Assistant OS (HAOS) add-on that stitches local router NAS music (`/media`), live radio streams (direct MP3/AAC, `.m3u`, `.pls`, HLS `.m3u8`), and RSS podcasts into one continuous Cast-compatible MP3 stream (`http://<YOUR-HA-IP>:8000/stream.mp3`), complete with a German-by-default (`DE | EN`) Web GUI via HA Ingress and Google Cast control.

- **Web GUI / Admin API (`:8099`):** Authenticated via HA Ingress locally or at `http://localhost:8099` during local testing.
- **Cast MP3 Stream (`:8000`):** Exposes **only** `GET`/`HEAD /stream.mp3` and `GET /health`. Stays dormant (0 `ffmpeg` processes) until a listener or speaker connects, then shuts back down 15 s after the last listener disconnects.

See [`design.md`](design.md) for the complete architecture, API contract, and technical specification.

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
3. Reload the Add-on Store page, scroll to **Radio Program Stitcher Add-on Repository**, click **Radio Program Stitcher**, and click **Install** *(takes ~1–2 minutes to build on a Raspberry Pi)*.
4. Enable **Show in sidebar** and click **Start**. Open **Radioprogramm** in the HA sidebar.

### Option B: Manual Local Add-on Copy (`/addons/radio_program/`)
1. Using the **Samba share** or **Advanced SSH & Web Terminal** add-on, copy the `radio_program` folder to **`/addons/radio_program/`** (for example `\\homeassistant\addons\radio_program\`).
   - Place it **one level directly under `/addons/`** (not `/addons/local/`).
2. Go to **Settings → Add-ons → Add-on Store → ⋮ (top right) → Check for updates** and refresh the browser if needed.
3. Scroll to **Local add-ons**, click **Radio Program Stitcher**, and click **Install**.
4. Enable **Show in sidebar** and click **Start**.

### Add-on Configuration & Updates
- **Options** (under the add-on's **Configuration** tab — both optional):
  - `timezone`: Leave blank to inherit the HA system timezone (falls back to `Europe/Berlin`).
  - `lan_host`: Leave blank to auto-detect the primary LAN IPv4 via HA Supervisor; set manually if HA has multiple NICs/VLANs.
- **Updating:** On Option A, click **Update** in the add-on panel when a new commit lands; on Option B, replace `/addons/radio_program/` and click **Rebuild**.
- **Optional 1-Tap Dashboard Card:** See [`radio_program/DOCS.md`](radio_program/DOCS.md) for a ready-to-paste `media_player.play_media` Dashboard button YAML snippet.

---

## Running a Test Server on Windows

You can run the full add-on locally on a Windows PC—including browser playback and casting to Google Nest speakers via `pychromecast`—either natively in Python or via Docker Desktop.

### Option 1: Native Windows (PowerShell — Recommended for Local Testing & Cast)

1. **Install Prerequisites (Python 3.12+ and FFmpeg):**
   ```powershell
   winget install Python.Python.3.12
   winget install Gyan.FFmpeg
   ```
   Open a **new** PowerShell window so `PATH` updates take effect, then verify:
   ```powershell
   py -3.12 --version
   ffmpeg -version
   ffprobe -version
   ```

2. **Clone, Create Virtual Environment & Install Dependencies:**
   ```powershell
   git clone https://github.com/FHorschig/HOAS-Radio-NAS-Stitcher.git
   cd HOAS-Radio-NAS-Stitcher\radio_program
   py -3.12 -m venv .venv
   .\.venv\Scripts\Activate.ps1
   pip install -r requirements-dev.txt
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
Tests the exact Linux container image that HAOS builds (omits `pychromecast`; use browser playback or test casting via `catt`/HA):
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

On Linux / macOS (inside `radio_program/`):
```bash
ruff format --check . \
  && ruff check . \
  && pylint --max-statements=8 app/ \
  && pylint --max-statements=15 tests/ \
  && mypy app/ \
  && pytest --timeout=1 --disable-socket --allow-unix-socket
```

On Windows, run `pytest --timeout=1` (without `--disable-socket`, because Windows asyncio event loops use local loopback socket pairs internally).
