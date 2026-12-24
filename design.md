# Design & Implementation Plan: HAOS "Radio Program" Stitcher Add-on

> **Target audience:**
> - **Home Assistant newcomer** (setup, installation, and daily usage)
> - **Flash coding agent** (concise, unambiguous, battle-tested implementation blueprint)

---

## 1. Overview (For the Home Assistant Newcomer)

In Home Assistant OS (HAOS), plugins that run background services like audio processing are called **Add-ons** (self-contained Docker containers installed from the HA Add-on Store).

This add-on will:
1. Let you create and switch between multiple **Programs** (e.g., *Standardprogramm*, *Weihnachtsradio*), each with its own default music source, fallback music source, and visual **24-hour daily schedule** of slots.
2. Read your router NAS music automatically via HAOS's built-in Network Storage (`/media`), alongside live radio streams and podcasts (with episode ordering, date-range filtering, and multi-source queue/random slots).
3. Stitch everything into **one continuous MP3 stream** (`http://<YOUR-HA-IP>:8000/stream.mp3`) — no Home Assistant automations needed.
4. Provide a **German-by-default Web GUI (with DE/EN toggle)** right inside your Home Assistant sidebar (via HA Ingress) with a persistent header showing the active program, currently playing song/episode/station, **👍 / 👎 song voting**, contextual **Skip Slot** / **Skip Song** buttons, and a **Cast button** for any Google Cast speaker or Speaker Group on your network.
5. Persist programs, sources, per-program play history, language preference, and **global song votes/hotness** in a local **SQLite database** (`/data/radio.db`).
6. Stay **completely dormant** (0% streaming CPU/bandwidth) whenever nobody is listening, waking in ~1–2 seconds cold (or near-instantly when UI-pre-warmed on Cast open or program activation).

### Out of Scope for v1
- Voice commands ("Hey Google")
- Home Assistant automations for stitching
- Streaming multiple different programs simultaneously to different rooms (one active program feeds `/stream.mp3`)

---

## 2. Architecture & Technical Spec (For the Flash Agent)

Build a **cross-platform architecture** centered on a **shared Rust core (`radio_program/radio_core/`)** exposed via **UniFFI** (plus zero-copy C ABI symbols for Python PCM mixing):
- **HAOS Add-on (`radio_program/`):** **Python 3.12 (FastAPI + `uvicorn[standard]`)**, **SQLite** (shared WAL schema with persistent connection pooling), and **FFmpeg** (chosen over Liquidsoap for fast ARM64 Raspberry Pi builds, straightforward debugging, and native support for HLS video streams, `.m3u`/`.pls` playlists, RSS podcasts, and local NAS audio files).
- **Standalone Native Android App (`android/`):** **Kotlin + Jetpack Compose + AndroidX Media3 (`ExoPlayer` + `MediaSessionService`)** consuming `libradio_core.so` via UniFFI/JNA with no backend server required (see Section 8).

### Directory Structure

The HAOS add-on lives in `radio_program/` (for manual local installs, copy `radio_program/` to `/addons/radio_program/` — **one level under `/addons/`**, *not* `/addons/local/`):

```text
.github/workflows/
└── build-haos-addon.yaml    # Multi-arch (amd64 + aarch64) GHCR add-on build workflow
radio_program/
├── config.yaml              # HAOS add-on manifest (v0.9.0, Ingress + optional :8099 + :8000 + /media + HA API)
├── Dockerfile               # Multi-stage rust:1-slim (cached Cargo deps + strip) -> python:3.12-slim + ffmpeg
├── pyproject.toml           # Ruff, Pylint (jobs = 0, max 8/15 stmts), Mypy, and Pytest rules
├── requirements.txt         # HAOS runtime deps: fastapi, uvicorn[standard], httpx, pydantic
├── requirements-dev.txt     # Local dev/test deps: -r requirements.txt + pychromecast, pytest*, ruff, pylint, mypy
├── scripts/build_core.py    # Compiles radio_core, runs uniffi-bindgen, strips copied libradio_core.so
├── radio_core/              # Shared Rust workspace (lto = "thin", codegen-units = 1)
│   ├── Cargo.toml           # Workspace root (members = [".", "bindgen"])
│   ├── bindgen/             # Isolated uniffi-bindgen CLI crate (keeps ~58 CLI crates out of radio_core)
│   └── src/                 # SQLite DB, scheduler, selector, weights, projector, content_rules, rss, playlist, config_io, pcm
├── tests/                   # Offline unit & API tests (<1 s each, zero network sockets)
└── app/
    ├── main.py              # Server wiring, StreamSafeGZipMiddleware, NoCacheStaticFiles & signal handling
    ├── http_perf.py         # StreamSafeGZipMiddleware (skips /stream.mp3, /api/songs/preview) & RFC 8288 Link preload hints
    ├── routes/              # Thin FastAPI routers split by domain (programs, sources, content, songs, stream, upcoming, cast, podcast_cache)
    ├── db.py                # Thread-safe SQLite pool, WAL + synchronous=NORMAL, DbCache & sub-stores
    ├── models.py            # Typed Pydantic / frozen dataclass schemas & validation
    ├── scheduler.py         # Pure wrapper over radio_core slot matching, repeat_hourly, podcast filters
    ├── pcm.py               # Zero-copy ctypes bridge into radio_core PCM crossfade & ramp-down
    ├── sources.py           # URL/.m3u/.pls/RSS/NAS resolvers & duration probing
    ├── cast.py              # Cast adapter (HA Core API in HAOS; optional pychromecast on dev PC)
    ├── engine.py            # Thin asyncio orchestrator (engine_controller, engine_mixer, engine_proc, engine_encoder, engine_switch, engine_prewarm, engine_promote)
    ├── upcoming.py          # 30-entry projection, manual Queue Now catalog & mutations
    ├── podcast_cache.py     # Local podcast episode pre-caching & auto-delete sweep
    └── static/              # Vanilla ES modules (<=250 lines/file, dom.js textContent only, i18n_de/en, modals)
android/                     # Standalone Kotlin/Compose/Media3 Android app (v1.10.0+, see Section 8)
```

### Docker, Runtime & Environment Variables (`Dockerfile` & `requirements*.txt`)
- Multi-stage **`rust:1-slim` → `python:3.12-slim`** (glibc — avoids musl/Rust wheel build failures for `pydantic-core` on ARM64 Raspberry Pi that happen on Alpine).
- Rust builder stage pre-builds Cargo dependencies (`cargo build --release --lib` and `cargo build --release -p uniffi-bindgen`) in a cached Docker layer before copying `radio_core/src`, compiles `libradio_core.so` (`lto = "thin"`, `codegen-units = 1`), generates UniFFI Python bindings, verifies `radio_core.py` is non-empty, and runs `strip --strip-unneeded` on the copied `.so`.
- Python stage installs `ffmpeg` and `tzdata`, sets `WORKDIR /app`, installs `requirements.txt` only (keeping `pychromecast` and test/lint tools out of the HAOS image), copies `radio_core_py/` and `app/`, and runs `CMD ["python", "-m", "app.main"]`.
- `requirements.txt`: `fastapi`, `uvicorn[standard]` (`uvloop` + `httptools`), `httpx`, `pydantic`.
- `requirements-dev.txt`: `-r requirements.txt` plus `pychromecast`, `pytest`, `pytest-asyncio`, `pytest-timeout`, `pytest-socket`, `ruff`, `pylint`, `mypy`.
- Configurable environment variables (enables local dev/testing outside HAOS without root):
  - `DATA_DIR` (default `/data`, stores `radio.db` and `podcast_cache/`)
  - `MEDIA_DIR` (default `/media`; supports multiple labeled roots separated by `:` on Linux/macOS or `;` on Windows)
  - `OPTIONS_FILE` (default `/data/options.json`)
  - `LAN_HOST` (optional override for dev PC LAN IPv4)
  - `STREAM_URL` (optional full `http://`/`https://` override for Cast/API stream URL)

### HAOS Manifest (`config.yaml`)

```yaml
name: "Radio Program Stitcher"
description: "Multi-program radio, NAS music, and podcast stitcher with timeline GUI and Cast control"
version: "0.9.0"
image: "ghcr.io/fhorschig/{arch}-addon-radio_program"
slug: "radio_program"
init: true
arch:
  - aarch64
  - amd64
map:
  - media:ro
homeassistant_api: true
hassio_api: true
ingress: true
ingress_port: 8099
panel_icon: "mdi:radio"
panel_title: "Radioprogramm"
ports:
  8000/tcp: 8000
  8099/tcp: null
ports_description:
  8000/tcp: "Continuous MP3 stream for Google Nest / Cast"
  8099/tcp: "Direct Web GUI & API (disabled by default; enable only behind an authenticating reverse proxy such as Nginx + Authelia)"
options:
  timezone: ""
  lan_host: ""
  stream_url: ""
schema:
  timezone: str?
  lan_host: str?
  stream_url: str?
  proxy_secret: password?
```

> **PID 1 note:** Keep `init: true` (do **not** set `init: false` on `python:3.12-slim`) so HAOS injects a proper init reaper for any orphaned `ffmpeg`/`ffprobe` child processes.

- **Timezone handling:** HA Supervisor injects the HA system timezone into `TZ`. Resolve timezone as: `options.timezone` (if non-empty) → `os.environ.get("TZ")` → `"Europe/Berlin"`. Always compute schedule times and podcast date filters using `datetime.now(zoneinfo.ZoneInfo(tz))` (fallback safely to `"Europe/Berlin"` if invalid).
- **Custom stream URL override (`stream_url`):** Optional full `http://` or `https://` URL (e.g. `https://radio-stream.homelab.internal/stream.mp3`) resolved as `options.stream_url` (from `$OPTIONS_FILE`, if valid HTTP/HTTPS URL) → `os.environ.get("STREAM_URL")`. When set, overrides the auto-built `http://<lan_host>:8000/stream.mp3` URL for Cast playback and `/api/status` / `/api/cast/devices`. Invalid values log a warning and fall back to `lan_host`.
- **Reverse-proxy shared secret (`proxy_secret`):** Optional `password?` (omitted from `options:` so empty defaults do not trigger Supervisor password checks) resolved as `options.proxy_secret` → `os.environ.get("PROXY_SECRET")`. When set, `ProxySecretMiddleware` requires matching `X-Radio-Proxy-Secret` header on non-Ingress HTTP requests to port `8099`, while bypassing `GET /health` and HA Supervisor (`172.30.32.2` / `::ffff:172.30.32.2`).
- **Auto-detecting LAN IPv4 for Cast:** Cast devices require a reachable numeric LAN IPv4 (`http://<lan-ip>:8000/stream.mp3`; `.local` hostnames often fail on Cast). Resolve the host in order:
  1. `options.lan_host` (from `$OPTIONS_FILE`, if non-empty)
  2. `os.environ.get("LAN_HOST")` (if non-empty)
  3. In HAOS (`SUPERVISOR_TOKEN` set, `hassio_api: true`): `GET http://supervisor/network/info` with `Authorization: Bearer $SUPERVISOR_TOKEN` → read primary non-loopback IPv4 from `data.interfaces[].ipv4.address[]` and **strip the CIDR suffix** (`addr.split("/")[0]`, e.g., `"192.168.1.50/24"` → `"192.168.1.50"`).
  4. On a dev PC: local UDP socket probe (`connect(("8.8.8.8", 80))`, no packets sent) to obtain primary LAN IPv4.

---

### Cast Discovery & Control (`cast.py`)

Docker bridge networking in HAOS blocks mDNS multicast (`224.0.0.251:5353`), so `pychromecast` cannot discover speakers inside a standard HAOS add-on container. Implement a two-backend Cast adapter:

1. **HAOS Backend (auto-selected when `SUPERVISOR_TOKEN` env var is set; never import `pychromecast` in this mode):**
   - Authenticate all requests with `Authorization: Bearer $SUPERVISOR_TOKEN`.
   - **List devices (`GET ./api/cast/devices`):**
     - Call `GET http://supervisor/core/api/states`.
     - Include all non-`unavailable` `media_player.*` entities supporting `PLAY_MEDIA` (`(attributes.get("supported_features", 0) & 512) != 0`).
     - Optionally call `POST http://supervisor/core/api/template` with `{"template": "{{ integration_entities('cast') | tojson }}"}` (falling back gracefully on any error) to prioritize/filter Cast speakers & Speaker Groups first.
     - `device_id` is the HA `entity_id` (e.g., `media_player.nest_kitchen`). Compute `is_casting_us` by checking whether `state in ("playing", "buffering")` and our `/stream.mp3` URL appears in `attributes.media_content_id` (or matches our last cast target if HA omits `media_content_id`).
   - **Play:** `POST http://supervisor/core/api/services/media_player/play_media` with **flat top-level JSON body** (not nested under `data`):
     ```json
     {
       "entity_id": "media_player.nest_kitchen",
       "media_content_id": "http://<lan-ip>:8000/stream.mp3",
       "media_content_type": "audio/mpeg",
       "extra": { "title": "<Active Program>", "stream_type": "LIVE" }
     }
     ```
   - **Stop:** `POST http://supervisor/core/api/services/media_player/media_stop` with `{"entity_id": "media_player.nest_kitchen"}`.
2. **Direct LAN Backend (auto-selected outside HAOS when `SUPERVISOR_TOKEN` is absent):**
   - Guard import with `try: import pychromecast except ImportError:` (if absent, return `backend: "unavailable"` and `devices: []` cleanly).
   - **CRITICAL — Non-blocking:** Run **every** `pychromecast` call (`get_chromecasts`, `cast.wait`, `mc.play_media`, `mc.stop`) inside `asyncio.to_thread(...)` so synchronous mDNS/socket I/O never stalls the 100 ms PCM pump. Always call `pychromecast.discovery.stop_discovery(browser)` after discovery/on shutdown to avoid leaked zeroconf threads.
   - `device_id` is `str(chromecast.uuid)`.

---

### Dual-Port Server Split (`main.py` & `http_perf.py`)

**SECURITY REQUIREMENT:** Never serve the admin GUI/API on port `8000`. Create **two separate FastAPI apps** sharing the same in-process `db`, `engine`, and `cast_manager`:

1. **`ingress_app` (`0.0.0.0:8099` — HA Ingress authenticated; optional host mapping disabled by default):**
   - When `proxy_secret` is configured, wrap outermost with `ProxySecretMiddleware` (requires constant-time-matched `X-Radio-Proxy-Secret` on non-Ingress peers while bypassing `GET /health` and HA Supervisor `172.30.32.2` / `::ffff:172.30.32.2`).
   - Wrap with `StreamSafeGZipMiddleware` (GZip-compresses API JSON and static assets ≥ 500 B while explicitly bypassing `/stream.mp3` and `/api/songs/preview` so preview audio serves uncompressed `206 Partial Content` range responses).
   - Register all `/api/*` and `GET`/`HEAD /stream.mp3` routes **first**.
   - Mount `NoCacheStaticFiles(directory="app/static", html=True)` at `"/"` **last** (sets `Cache-Control: no-cache, must-revalidate` with ETag 304 revalidation, forces `application/manifest+json; charset=utf-8` on `.webmanifest`, and emits RFC 8288 `Link` `preload` / `modulepreload` hints on `/` responses while excluding `sw.js`).
2. **`stream_app` (`0.0.0.0:8000` — unauthenticated LAN port for Google Nest):**
   - Serves **ONLY** `GET`/`HEAD /stream.mp3` and `GET /health`.
3. **Startup & Clean Dual-Server Shutdown:**
   - Create two `uvicorn.Server(uvicorn.Config(...))` instances and disable their per-server signal handlers (`ingress_server.install_signal_handlers = lambda: None`, `stream_server.install_signal_handlers = lambda: None`).
   - Install **one** shared signal handler (`loop.add_signal_handler` for `SIGINT`/`SIGTERM`, with `signal.signal` fallback) that sets `should_exit = True` on **both** servers, then run `await asyncio.gather(ingress_server.serve(), stream_server.serve())`.
   - On shutdown, cleanly terminate all FFmpeg subprocesses, flush any active `radio_history.ended_at`, and close the SQLite connection pool.

---

### SQLite Database Schema (`db.py` / `radio_core/src/db*.rs`, stored at `$DATA_DIR/radio.db`)

- **Connection & Concurrency Safety:**
  - Set `PRAGMA journal_mode=WAL;` and execute DDL, migrations, and bootstrap seeds in a single transaction on startup.
  - Reuse persistent thread-local connections (`ConnectionPool` in Python, persistent pooled connection in Rust `radio_core`) initialized with `PRAGMA foreign_keys=ON; PRAGMA busy_timeout=5000; PRAGMA synchronous=NORMAL;`.
  - Serialize DB writes via a lock and execute DB calls off the asyncio event loop (`asyncio.to_thread`) backed by an in-memory `DbCache` so slow Pi SD cards never stall the 100 ms PCM pump.

```sql
CREATE TABLE settings (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
-- Keys: 'active_program_id', 'language' ('de' default | 'en'),
--       'crossfade_ms', 'same_source_crossfade_ms', 'auto_delete_played_episodes'

CREATE TABLE sources (
    id                 TEXT PRIMARY KEY,
    name               TEXT NOT NULL,
    type               TEXT NOT NULL CHECK (type IN ('radio', 'file', 'podcast')),
    url                TEXT,                 -- http(s):// for 'radio'/'podcast' (response model allows "" for unconfigured seeded presets; POST/PUT/test validate http(s)://)
    path               TEXT,                 -- required for 'file': RELATIVE to $MEDIA_DIR ("" = root)
    podcast_order      TEXT NOT NULL DEFAULT 'newest_first'
                           CHECK (podcast_order IN ('oldest_first', 'newest_first')),
    podcast_age_filter TEXT NOT NULL DEFAULT 'all'
                           CHECK (podcast_age_filter IN ('all', 'today', 'this_week', 'this_month', 'this_year')),
    created_at         TEXT NOT NULL,
    updated_at         TEXT NOT NULL
);

CREATE TABLE programs (
    id                 TEXT PRIMARY KEY,
    name               TEXT NOT NULL,
    default_source_id  TEXT NOT NULL REFERENCES sources(id) ON DELETE RESTRICT,
    fallback_source_id TEXT NOT NULL REFERENCES sources(id) ON DELETE RESTRICT,
    crossfade_ms       INTEGER NOT NULL DEFAULT 500,
    created_at         TEXT NOT NULL,
    updated_at         TEXT NOT NULL
);

CREATE TABLE program_slots (
    id                      TEXT PRIMARY KEY,
    program_id              TEXT NOT NULL REFERENCES programs(id) ON DELETE CASCADE,
    name                    TEXT NOT NULL,
    enabled                 INTEGER NOT NULL DEFAULT 1,
    selection_mode          TEXT NOT NULL DEFAULT 'queue'
                                CHECK (selection_mode IN ('queue', 'random')),
    start_minute            INTEGER NOT NULL CHECK (start_minute >= 0 AND start_minute < 1440),
    end_minute              INTEGER NOT NULL CHECK (end_minute > start_minute AND end_minute <= 1440),
    repeat_hourly           INTEGER NOT NULL DEFAULT 0,   -- if 1, requires duration 1..60; repeats hourly until repeat_until_minute
    repeat_until_minute     INTEGER,                      -- optional cutoff minute (0..1440, >= start_minute) when repeat_hourly = 1
    weekdays                TEXT NOT NULL DEFAULT '[0,1,2,3,4,5,6]', -- JSON array of 0=Mon..6=Sun
    end_on_episode_conclude INTEGER NOT NULL DEFAULT 1,   -- legacy migration column (kept synced with soft_end on write)
    soft_end                INTEGER NOT NULL DEFAULT 1,   -- 1=never cut off playing song or podcast at end_minute (3600s cap); 0=hard cut at end_minute
    sort_order              INTEGER NOT NULL DEFAULT 0
);

-- Ordered, deduplicated collection of sources belonging to a slot (≥1 source required per slot)
CREATE TABLE program_slot_sources (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    slot_id           TEXT NOT NULL REFERENCES program_slots(id) ON DELETE CASCADE,
    source_id         TEXT NOT NULL REFERENCES sources(id) ON DELETE RESTRICT,
    position          INTEGER NOT NULL DEFAULT 0,
    podcast_fill_mode TEXT NOT NULL DEFAULT 'next_source'
                          CHECK (podcast_fill_mode IN ('next_source', 'play_another', 'end_early')),
    UNIQUE (slot_id, source_id)
);

-- Play history: Radio time frames per program (ended_at updated every 30 s + on switch/skip/stop)
CREATE TABLE radio_history (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    program_id  TEXT NOT NULL REFERENCES programs(id) ON DELETE CASCADE,
    source_id   TEXT NOT NULL REFERENCES sources(id) ON DELETE CASCADE,
    started_at  TEXT NOT NULL,
    ended_at    TEXT NOT NULL
);

-- Play history: Local music file play counter per program
CREATE TABLE music_play_counts (
    program_id     TEXT NOT NULL REFERENCES programs(id) ON DELETE CASCADE,
    source_id      TEXT REFERENCES sources(id) ON DELETE SET NULL,
    file_path      TEXT NOT NULL,              -- relative to $MEDIA_DIR
    play_count     INTEGER NOT NULL DEFAULT 0,
    last_played_at TEXT NOT NULL,
    PRIMARY KEY (program_id, file_path)
);

-- Play history: Podcast/news episodes played per program
CREATE TABLE podcast_played_episodes (
    program_id    TEXT NOT NULL REFERENCES programs(id) ON DELETE CASCADE,
    source_id     TEXT NOT NULL REFERENCES sources(id) ON DELETE CASCADE,
    episode_guid  TEXT NOT NULL,               -- RSS <guid>, falling back to <enclosure url>
    episode_title TEXT,
    episode_url   TEXT,
    published_at  TEXT,
    played_at     TEXT NOT NULL,
    PRIMARY KEY (program_id, source_id, episode_guid)
);

-- Pre-cached podcast audio files stored locally ($DATA_DIR/podcast_cache/ or filesDir/podcast_cache/)
CREATE TABLE podcast_episode_cache (
    source_id       TEXT NOT NULL REFERENCES sources(id) ON DELETE CASCADE,
    episode_guid    TEXT NOT NULL,
    file_name       TEXT NOT NULL,
    episode_title   TEXT NOT NULL,
    episode_url     TEXT NOT NULL,
    published_at    TEXT,
    duration_sec    REAL,
    file_size_bytes INTEGER NOT NULL DEFAULT 0,
    downloaded_at   TEXT NOT NULL,
    PRIMARY KEY (source_id, episode_guid)
);

-- Song up/downvotes & hotness: local music files only, global across all programs
CREATE TABLE song_votes (
    file_path          TEXT PRIMARY KEY,           -- relative to $MEDIA_DIR
    source_id          TEXT REFERENCES sources(id) ON DELETE SET NULL,
    vote               INTEGER NOT NULL DEFAULT 0 CHECK (vote IN (-1, 0, 1)), -- 1=liked, -1=disliked, 0=neutral
    like_count         INTEGER NOT NULL DEFAULT 0,
    hotness            REAL NOT NULL DEFAULT 0.0,
    hotness_updated_at TEXT,
    updated_at         TEXT NOT NULL
);
```

- **Legacy Per-Program `song_votes` Migration:** On startup (`bootstrap_schema` / `init_schema`), if an existing `song_votes` table has a `program_id` column (`PRIMARY KEY (program_id, file_path)`), an atomic transaction migrates it to the global `file_path TEXT PRIMARY KEY` schema by collapsing rows per `file_path`: ordered by `updated_at DESC, program_id ASC`, the latest non-zero vote wins; if `-1`, it becomes disliked (`vote = -1, like_count = 0, hotness = 0.0`); if `1`, `like_count = count(vote = 1)`, `hotness = min(4.0, like_count)`, and `hotness_updated_at` is the latest like timestamp; otherwise neutral (`vote = 0`). Deleting a program never removes global votes.
- **Legacy Slot `end_on_episode_conclude` Migration:** On startup (and during JSON import of legacy exports lacking `soft_end` / `source_fill_modes`), migrate `program_slots.soft_end = 1` iff legacy `end_on_episode_conclude = 1` **and** the slot references at least one podcast source (resolving Content subsets via `COALESCE(p.type, s.type) = 'podcast'`), else `0`. Backfill `program_slot_sources.podcast_fill_mode = 'end_early'` when the parent slot had `end_on_episode_conclude = 1`, else `'play_another'`. Legacy column `end_on_episode_conclude` stays synced with `soft_end` on writes.

#### Weighted Shuffling & Global Hotness System (`weights.rs`, `selector.rs`)
- **Weekly Decay & Weight Math (Pure Core in `weights.rs`):**
  - **7-day half-life:** `HOTNESS_HALF_LIFE_SECS = 604800.0` (7 days). Effective hotness at time `t` is:
    - `h_eff(t) = 0.0` when `vote == -1` or `hotness <= 0.0`, otherwise `clamp(hotness * 0.5 ^ (max(0, t - hotness_updated_at) / 604800), 0.0, 4.0)`.
  - **Weight formula for non-disliked tracks (`vote != -1`):**
    - `w(t) = 1.0 + 0.25 * 1[like_count > 0] + 0.75 * h_eff(t)` (`B_floor = 0.25`, `alpha = 0.75`, `H_max = 4.0`).
    - Unvoted tracks have weight `1.0×`; first like starts at `2.0×`; repeated likes stack up to `4.0` hotness (`4.25×` max); over weeks without new likes, every ever-liked song smoothly decays toward the permanent `1.25×` elevated floor (`like_count > 0`).
  - **Vote Transitions:**
    - **Like (`vote = 1`):** Always repeatable (even during the same track play). Clears any prior dislike, increments `like_count += 1`, sets `hotness = min(4.0, h_eff(now) + 1.0)`, `hotness_updated_at = now`.
    - **Dislike (`vote = -1`):** Non-decaying and non-stacking; sets `vote = -1, like_count = 0, hotness = 0.0, hotness_updated_at = NULL`. Does **not** auto-skip the currently playing track (user uses the Skip button); tapping an already-active 👎 toggles back to neutral (`vote = 0`).
    - **Clear (`vote = 0`):** Resets `vote = 0, like_count = 0, hotness = 0.0, hotness_updated_at = NULL`.
- **Two-Tier Stratified Multi-Copy Cycle (`build_weighted_cycle`):**
  1. **Partition:** Split eligible files into Primary `P` (`vote != -1`) and Disliked `D` (`vote == -1`).
  2. **Unbiased Copy Counts + Pigeonhole Cap:** For `|P| >= 2`, compute stochastic copy count `c_i = floor(w_i) + Bernoulli(w_i - floor(w_i))` (minimum `1`), and cap `c_max <= sum_{j != max} c_j` so no single song can exceed 50% of the cycle.
  3. **Jittered Equal-Spacing Placement:** Assign each track `i` a random phase `phi_i in [0, 1)`, stride `delta = 1.0 / c_i`, and place copies at `(phi_i + j * delta + eps) mod 1.0` with bounded jitter `|eps| <= 0.15 * delta`, then sort by key so boosted songs are evenly distributed rather than clustered.
  4. **Zero-Repeat Guarantee:** Apply rotation, local re-insertion repair, and a guaranteed greedy max-remaining-count interleaver fallback so no song ever plays consecutively within a cycle or across cycle boundaries.
  5. **Exhausted-Pool Disliked Turn:** Maintain a separate shuffled disliked deck per `(program_id, source_id)` and append **1** disliked track at the end of each completed primary cycle (`P` empty → shuffle `D`; `|P| == 1` with `|D| >= 1` → alternate `[p, d]` / `[d, p]` to avoid repeats).
- **Live Queue Mutation on Vote:**
  - **Dislike (`-1`):** Immediately strip remaining buffered occurrences of `file_path` from active queues and repair any newly adjacent duplicates.
  - **Like (`+1`) / Clear (`0`):** Keep the first `LIVE_HEAD_PROTECT = 3` queued items untouched so the top of "Up Next (30)" stays stable; Likes insert newly earned copies evenly at valid non-adjacent positions in the remaining tail, while Clear (`0`) inserts 1 neutral copy if un-disliked and trims surplus boosted copies above neutral weight (`round(tail_len / pool_size)`) while preserving non-adjacency.

#### Initial Seed Data (First Launch When `sources` Is Empty)
Seed these editable presets plus one active starter program **`"Standardprogramm"`** (`default_source_id = "nas_default"`, `fallback_source_id = "br3_live"` — so audio plays immediately via Bayern 3 even before a newcomer mounts their NAS):

| Preset ID | Name | Type | Default `url` / `path` (Editable in GUI) |
| :--- | :--- | :--- | :--- |
| `nas_default` | `Router-NAS Musik` | `file` | `path: ""` (root of `$MEDIA_DIR`) |
| `antenne_bayern` | `Antenne Bayern` | `radio` | `https://stream.antenne.de/antenne/stream/mp3` |
| `br3_live` | `Bayern 3` | `radio` | `https://dispatcher.rndfnk.com/br/br3/live/mp3/mid` |
| `br24_live` | `BR24` | `radio` | `https://streams.br.de/br24_2.m3u` |
| `tagesschau24` | `Tagesschau24` | `radio` | `https://tagesschau.akamaized.net/hls/live/2020115/tagesschau/tagesschau_1/master.m3u8` |
| `ard_0630` | `0630 (ARD Audiothek)` | `podcast` | `https://www1.wdr.de/mediathek/audio/wdr/0630bywdraktuell/0630bywdraktuell-100.podcast`, `newest_first`, `today` |

---

### Supported Source Types & Resolution (`sources.py`)

Use one shared browser-compatible `USER_AGENT = "Mozilla/5.0 (compatible; RadioProgramStitcher/0.1)"` constant across both `httpx` and `ffmpeg`.

- **`radio`:**
  - Validate `url.startswith(("http://", "https://"))`.
  - **`.m3u` vs `.m3u8` vs `.pls` (never call `httpx.get()` on an infinite live stream!):** Inspect the URL path suffix (ignoring query string) **first**:
    - If `.m3u8`: pass URL **directly to FFmpeg**.
    - If `.pls`: fetch via `httpx` (`follow_redirects=True`, `timeout=10`), parse lines matching `(?i)^File\d+=(https?://.+)` and pick the first valid HTTP(S) URL.
    - If `.m3u` (and **not** `.m3u8`): fetch the small text playlist via `httpx`; if the text contains `#EXT-X-` (HLS manifest served under `.m3u`), pass the original URL directly to FFmpeg—otherwise strip UTF-8 BOM/whitespace, skip blank/`#` lines, and pick the first `http://`/`https://` URL. *(Note: do **not** trust `Content-Type: application/x-mpegurl` to skip `.m3u` parsing—plain BR `.m3u` radio playlists return that MIME type.)*
    - All other URLs (e.g., direct MP3/AAC like `antenne_bayern`): pass **directly to FFmpeg** without `httpx.get()`.
- **`file` (NAS folder):**
  - `path` is stored **relative to `$MEDIA_DIR`** (`""` = root of `$MEDIA_DIR`). Reject absolute paths (`Path(rel_path).is_absolute()`) and assert `(Path(MEDIA_DIR).resolve() / rel_path).resolve().is_relative_to(Path(MEDIA_DIR).resolve())`.
  - Recursively scan via `asyncio.to_thread` for `.mp3/.flac/.m4a/.ogg/.wav` (case-insensitive, skip hidden `.*` and macOS `._*`). Play shuffled without repeating the last track on reshuffle.
- **`podcast` (RSS):**
  1. Guard `url` before fetching: if `not url or not url.startswith(("http://", "https://"))`, fail cleanly with `code = "invalid_url"` (so unconfigured seeded presets like `ard_0630` never crash the server).
  2. Fetch RSS XML via `httpx` (`follow_redirects=True`, `timeout=10`, `User-Agent`), backed by an **in-memory 120 s TTL cache** keyed by URL (bypassed when `POST ./api/sources/test` is called).
  3. Parse with `xml.etree.ElementTree`. Extract `<guid>` (fallback `<enclosure url>`), `<title>`, `<enclosure url="...">` (validated `http://`/`https://`), `<pubDate>`, and `<itunes:duration>` (XML namespace `http://www.itunes.com/dtds/podcast-1.0.dtd`).
  4. **Date parsing & Source-level calendar filter (in local `TZ`):**
     - Parse `<pubDate>` with `email.utils.parsedate_to_datetime`; if the parsed datetime is naive (`tzinfo is None`), attach `timezone.utc` before converting with `.astimezone(local_tz)`.
     - Filter by `source.podcast_age_filter`: `today` (`>= 00:00` today), `this_week` (`>= Mon 00:00` of current ISO week), `this_month` (`>= 1st of month 00:00`), `this_year` (`>= Jan 1 00:00`), `all` (no date filter).
  5. Exclude episodes already in `podcast_played_episodes` for `(active_program_id, source_id)`.
  6. Sort remaining episodes by `published_at` ascending (`oldest_first`) or descending (`newest_first`).
- **Duration probing (non-blocking for podcasts):**
  - For **`podcast`**: parse `<itunes:duration>` first (0 ms, supporting `SS`, `MM:SS`, and `HH:MM:SS`). If missing/unparseable, spawn an **async** `ffprobe` task (5 s timeout via `kill_proc`) **alongside** playback rather than blocking audio start.
  - For **`file`**: run `ffprobe` locally (fast local/LAN I/O, 3 s timeout via `kill_proc`).
  - Fallback threshold if duration remains unknown: `30 s`.

---

### Core Audio Stitching & History Engine (`engine.py`)

#### 1. Cast-Compatible HTTP Endpoint (`GET` / `HEAD /stream.mp3`)
- Support **both `GET` and `HEAD`**: `HEAD` returns `200 OK` with headers **without** waking FFmpeg or incrementing listeners.
- Headers (no `Content-Length`): `Content-Type: audio/mpeg`, `Cache-Control: no-cache, no-store`, `Accept-Ranges: none`, `Access-Control-Allow-Origin: *`, `X-Accel-Buffering: no`.
- On `GET`: register bounded `asyncio.Queue(maxsize=64)`, cancel idle timer, start engine on `0 → 1`, and clean up in `try ... except asyncio.CancelledError ... finally:` triggering a 15-second idle shutdown at `0` listeners.

#### 2. Persistent Output Encoder & Master Monotonic PCM Pump
- Output FFmpeg command:
  ```text
  ffmpeg -nostdin -loglevel error -fflags +nobuffer \
    -f s16le -ar 44100 -ac 2 -i pipe:0 \
    -c:a libmp3lame -b:a 160k -reservoir 0 -ar 44100 -ac 2 \
    -write_xing 0 -id3v2_version 0 -flush_packets 1 \
    -f mp3 pipe:1
  ```
- Single monotonic clock (`next_tick += 0.1` via `time.monotonic()`; **clamp `next_tick = now` whenever `now - next_tick > 0.5`** to prevent burst catch-up) feeding `17,640 bytes` (`100 ms` of `s16le 44.1kHz stereo`) every tick.
- **Fast Cast Startup & Parked Pre-Warm Pipeline (`engine_prewarm.py`, `engine_promote.py`):**
  - **UI-triggered parked pre-warming (`prewarm_mode = True`):** Opening the Cast popover (`GET ./api/cast/devices?prewarm=true`), launching Cast (`POST ./api/cast/play`, awaiting `ready_wait_sec = 0.35 s` bounded readiness), or switching the active program (`POST ./api/programs/{id}/activate`) pre-warms `StreamEngine` with frozen playback clocks, no `history` writes, and non-popping `peek` on `manual_queue`. Podcasts park immediately with 0 PCM popped; local files fill the initial burst then park; live stations keep pre-roll warm. When a real listener connects to `/stream.mp3`, `promote_controller_from_prewarm()` re-validates schedule/manual state, promotes unchanged tracks instantaneously (or cuts cleanly if stale), and consumes manual queue entries once live.
  - **Cold-start burst & event-driven pump (`PumpCoordinator`):** On cold start (or stale promotion), `pump_and_burst` immediately flushes up to `cold_start_burst_ticks = 15` surplus PCM chunks into the MP3 encoder while preserving `BURST_RESERVE_BYTES` (`0.5 s`) / `EOF_BURST_KEEP_BYTES` (`2.5 s`) floors, and `sleep_next_tick` wakes early on worker `ready_event` or controller state transitions.
  - **Fast probing & deferred `ffprobe`:** HTTP decoders place `-fflags +nobuffer -probesize 131072 -analyzeduration 1000000` before `-i`; local files and `ffprobe` keep default probing (omitting `+nobuffer` and `-probesize 131072` so initial audio samples are never truncated and large cover art probes cleanly). Uncached NAS duration lookups run asynchronously only after `worker.wait_ready()` observes `worker.has_pcm`.
  - Pump holds leading silence during startup grace (`startup_silence_grace_sec = 2.0`, capped at `watchdog_sec * 0.25`) until `worker.ready_for_tick()` is satisfied, keeps encoder pre-roll alive across active crossfades (`ready or in_fade`), and retires silent/unready outgoing workers without fading in against silence.
  - `OutputEncoder` retains a ~2.5 s (`48 KB` at `160 kbps`) MPEG-frame-aligned pre-roll ring buffer and bursts it to newly connecting `/stream.mp3` listeners (`extract_mp3_preroll` synced on `0xFF 0xE0`), clearing pre-roll on song/slot/program switches or error states.
- Fan-out encoder stdout chunks using **`queue.put_nowait(chunk)`**: if a client's queue is full, drop its oldest queued chunk (`get_nowait()` then `put_nowait()`) so one slow client never stalls other listeners or the encoder.
- Auto-restart output encoder on `BrokenPipeError`/`ConnectionResetError` if listeners remain connected.

#### 3. Swappable Input Workers, Slot Scheduling, Skip & Fallback
- **Input FFmpeg flags:**
  - For **HTTP(S) inputs (`radio` & `podcast`)**, place network flags **before `-i`**:
    ```text
    ffmpeg -nostdin -loglevel error -fflags +nobuffer \
      -probesize 131072 -analyzeduration 1000000 \
      -rw_timeout 15000000 -reconnect 1 -reconnect_streamed 1 \
      -reconnect_on_network_error 1 -reconnect_delay_max 5 \
      -user_agent "Mozilla/5.0 (compatible; RadioProgramStitcher/0.1)" \
      -i <url> -vn -sn -dn -map 0:a:0? -f s16le -ar 44100 -ac 2 pipe:1
    ```
  - For **local files (`file`)**, use default probing before `-i` (omitting `+nobuffer` and all HTTP flags) so initial audio samples and large embedded artwork decode completely:
    ```text
    ffmpeg -nostdin -loglevel error \
      -i <file_path> -vn -sn -dn -map 0:a:0? -f s16le -ar 44100 -ac 2 pipe:1
    ```
  - Always set `stdin=DEVNULL`, drain `stderr` in a background task (keeping last ~20 lines for diagnostics), and terminate processes via `kill_proc` (`terminate()` → 2 s wait → `kill()` + `wait()`).
  - **No-PCM startup/stall watchdog:** Because `-reconnect 1` keeps FFmpeg alive while retrying a dead endpoint, if an input worker produces **0 PCM bytes for 12 seconds** (either at startup or mid-stream, except non-live workers paused at backpressure `FILE_MAX_BUFFER_BYTES`), terminate it via `kill_proc` and treat it as a source failure so multi-source slot retry / `fallback_source_id` triggers promptly.
  - **Two-stage per-worker PCM buffering & EOF pre-roll (`engine_proc.py`, `engine_switch.py`):**
    - **Live radio (`radio`):** Fast `0.3 s` (`3` ticks) `LIVE_INITIAL_READY_BYTES` startup threshold, `1.0 s` (`10` ticks) rebuffer cushion (`LIVE_MIN_READY_BYTES`), and `12.0 s` (`LIVE_MAX_BUFFER_BYTES`) burst cap preserving intact HLS segments / Icecast bursts before trimming oldest whole 4-byte frames.
    - **HTTP podcasts (`podcast`):** Fast `0.2 s` (`2` ticks) `HTTP_INITIAL_READY_BYTES` startup threshold, `0.5 s` (`5` ticks) rebuffer cushion (`HTTP_MIN_READY_BYTES`), and `9.0 s` (`90` ticks) `FILE_MAX_BUFFER_BYTES` OS pipe backpressure cap.
    - **Local NAS files (`file`):** `0.1 s` (`1` tick) ready threshold with `9.0 s` OS pipe backpressure cap and `EOF_PREROLL_MS = 2500 ms` early EOF pre-spawn (including manual-queue EOF fade lead).
    - **No mid-stream zero-padding (`InputWorker.pop_tick`):** On a non-EOF underrun (`buffered_bytes < CHUNK_BYTES`), partial PCM bytes stay buffered untouched and HTTP/live workers re-enter `buffering = True` until `min_ready_bytes` is rebuilt (emitting clean silence rather than rapid partial-tick clicks; EOF tails still drain and pad normally).
  - **Native Rust equal-power PCM crossfade & ramp-down (`radio_core/src/pcm.rs`, `app/pcm.py`):** Stereo `s16le` equal-power (`cos`/`sin`) crossfading (matching Android's `CrossfadeMath.kt`) and 50 ms superseded-worker ramp-down are implemented in Rust (`crossfade_pcm_s16le` / `mix_ramp_down_s16le` UniFFI exports + zero-copy `extern "C"` symbols `radio_core_crossfade_pcm_s16le` / `radio_core_mix_ramp_down_s16le` called via `ctypes` from `app/pcm.py`, `< 1 ms` per 1.0 s crossfade).

- **Slot Window Matching & Precedence:**
  - For regular slots (`repeat_hourly = 0`): active on matching weekday when `start_minute <= current_minute_of_day < end_minute`.
  - For hourly slots (`repeat_hourly = 1`): validated `duration = end_minute - start_minute` in `1..60` with optional `repeat_until_minute` in `[start_minute, 1440]`; active every hour from `start_minute` step `+60` while occurrence start `<= repeat_until_minute.unwrap_or(1439)` on the matching occurrence weekday.
  - **Overlap precedence:** Non-repeating daily slots (`repeat_hourly = 0`) take precedence over `repeat_hourly = 1` slots; ties within the same type are broken by `sort_order`.
  - **Preserving slot state on edit:** `PUT ./api/programs/{id}` preserves client-submitted `slot.id`s (generating UUIDs only for newly added slots) so saving unrelated edits does not reset currently active or skipped slots.

- **Multi-Source Slot Resolution (`selection_mode: 'queue' | 'random'`):**
  - **`queue` mode:** Walk `program_slot_sources` in `position` order and pick the first source with a playable entry (podcast with ≥1 unplayed episode matching its date filter, non-empty NAS folder, or any live radio station).
  - **`random` mode:** Gather all sources in the slot that currently have a playable entry and pick one randomly.
  - **Startup failure within a multi-source slot:** If a chosen source fails to connect/decode on startup (or an RSS feed fails with a network/XML error), record `last_error_code` and try the remaining eligible sources in the slot before falling back to `fallback_source_id`.
  - **Clean 0-match vs. error:** Only mark `(program_id, slot_id, slot_start_datetime)` completed with `status_note_code = "no_eligible_episodes"` when no podcast source in the slot was already consumed and all podcast feeds fetched cleanly with 0 matching unplayed episodes (staying on default music without triggering fallback). When all sources in a slot finish after at least one `next_source` podcast already played, complete the slot cleanly with `status_note_code = None`. On temporary RSS network/XML errors, do **not** mark completed—retry later.
  - **Source behavior inside a slot (per-source `podcast_fill_mode` + slot-level `soft_end`):**
    - **`file` (music) and `radio` sources:** Once selected for a slot, play until `end_minute` (`file` tracks advance track-to-track internally without re-rolling slot sources while before `end_minute`).
    - **`podcast` per-source `podcast_fill_mode` (default `'next_source'`):** When an episode concludes before `end_minute` (when `!on_fallback && !is_manual`):
      - **`next_source`:** Mark this podcast source consumed for `(program_id, slot_id, window_start)` and re-run slot selection so the next eligible source plays (chaining across multiple podcasts, e.g., Podcast 1 → Podcast 2 → Music/Radio). Once all sources are consumed, end the slot early cleanly (`status_note_code = None`).
      - **`play_another`:** Keep this podcast source eligible so it plays another unplayed episode until exhausted (then falls through to the next eligible source) or until `end_minute`.
      - **`end_early`:** Immediately mark the slot window completed and return to the default program (even if time and additional sources remain).
    - **Slot-level `soft_end` (default `true` for new slots):**
      - When **`soft_end = true`**: Any currently playing **podcast episode or local music (`file`) track** (when `!on_fallback && !is_manual`) that crosses `end_minute` is **never cut off**; it plays to completion (subject to the unified `3600 s` safety overrun cap, `skip-slot`, `skip-song`, or program switch). On conclusion (clean EOF, accounting for pre-roll/fade lead, or `skip-song`), the slot immediately ends without starting another item in the expired slot and playback transitions to the next active slot or default program. Live `radio` streams still end at `end_minute` (no natural EOF).
      - When **`soft_end = false`**: Hard end at `end_minute` sharp (cutting/crossfading out any song, podcast, or radio).
    - **Example (`15'` slot overriding default radio):** Default source is live radio; slot `08:00–08:15` (`queue`, `soft_end = true`) has `[ShortNews (2', next_source), Sketch (5', next_source), Music (3'/song)]`. Playback runs `ShortNews` (`08:00–08:02`) → `Sketch` (`08:02–08:07`) → `Music` song 1 (`08:07–08:10`) → song 2 (`08:10–08:13`) → song 3 (`08:13–08:16`, finishes past `08:15` via `soft_end`) → returns to default radio at `08:16` (16 min total). Matches identically in live playback and Next-30 projection.

- **Skip Actions:**
  - **Skip Slot (`POST ./api/stream/skip-slot`):**
    - Returns `409 { "code": "no_active_slot" }` if no slot is currently active (`active_slot_id is None`).
    - Marks the active slot instance **and any overlapping lower-priority slot instances currently active at this timestamp** skipped so playback genuinely returns to default music until the next slot starts.
    - Applies the **first-third rule** below, then crossfades immediately to the program's default music source.
  - **Skip Song (`POST ./api/stream/skip-song`):**
    - Returns `409 { "code": "no_active_song" }` if not currently playing a `file` (NAS music) source (`not can_skip_song`).
    - Applies the **first-third rule** below, terminates the current track's FFmpeg worker, and immediately crossfades to the next shuffled track in the active `file` source — or, if the song was in a slot whose `window_end` has already passed (during `soft_end` overrun), marks the slot completed and transitions to the next planned item/default program.

- **Fallback & Recovery:** On source failure (or 0 files / 3 consecutive NAS decode failures), switch to `fallback_source_id` (`on_fallback = true`) and retry primary every 45 s (and immediately on schedule transition or program switch). If both fail, emit silent PCM while retrying every 5 s.

#### 4. Play History Recording Rules (Per Program — Unified First-Third Rule)
- Track an in-memory `recorded_played: bool = False` flag per playing track/episode so play counts never double-increment and podcast inserts use `INSERT OR IGNORE`.
- **Radio (`radio_history`):** Insert row with `started_at = ended_at = now` when a radio source begins playing; update `ended_at = now` every 30 s and immediately on source switch, skip, program switch, idle shutdown, or server exit.
- **Music (`music_play_counts`):** Once `not recorded_played` and (`elapsed_sec >= duration_sec / 3` or clean EOF; fallback `30 s` if duration unknown), set `recorded_played = True` and increment `play_count` + update `last_played_at`. Skipping via `skip-song`/`skip-slot` or stopping before `duration_sec / 3` leaves `play_count` unchanged.
- **Podcast (`podcast_played_episodes`):** Once `not recorded_played` and (`elapsed_sec >= duration_sec / 3` or clean EOF; fallback `30 s` if duration unknown), set `recorded_played = True` and `INSERT OR IGNORE` into `podcast_played_episodes`. Skipping via `skip-slot` or stopping within the first third leaves the episode **unplayed**.

---

### REST API Contract (`ingress_app` on `:8099`)

- **Uniform Error Envelope (all 4xx/5xx responses):** Return `{"code": "<i18n_key>", "detail": "<optional debug info>"}` via custom exception handlers (never raw English prose for UI display).

| Method & Path | Purpose & Key Payload Shape |
| :--- | :--- |
| `GET ./api/status` | Live header state (see exact field semantics below) |
| `POST ./api/stream/skip-slot` | Skips active slot → default music (`409 { code: "no_active_slot" }` if none active) |
| `POST ./api/stream/skip-song` | Skips active NAS song → next shuffled track (`409 { code: "no_active_song" }` if not playing `file`) |
| `PUT ./api/settings/language` | Body `{ language: "de" \| "en" }` → persists in SQLite `settings` |
| `GET ./api/programs` | `{ active_program_id, programs: [{ id, name, default_source_id, fallback_source_id, crossfade_ms, slot_count }] }` |
| `POST ./api/programs` | Create program → returns created program + `slots: []` |
| `GET ./api/programs/{id}` | Program object + `slots: [{ id, name, enabled, selection_mode, start_minute, end_minute, repeat_hourly, repeat_until_minute, weekdays, soft_end, source_fill_modes: { [source_id]: "next_source" \| "play_another" \| "end_early" }, sort_order, source_ids }]` |
| `PUT ./api/programs/{id}` | Updates program & slots atomically (preserves existing `slot.id`s; generates UUIDs only when `id` omitted; validates ≥1 unique `source_ids` per slot & `repeat_hourly` / `repeat_until_minute` constraints; reloads engine if active) |
| `DELETE ./api/programs/{id}` | Delete program (`400 { code: "cannot_delete_last_program" }` if only 1 left; if deleting active, auto-switches to another program and notifies the engine to crossfade/reload immediately) |
| `POST ./api/programs/{id}/activate` | Set active program (immediately crossfades live stream, cuts pre-warmed track, or pre-warms dormant engine) |
| `GET ./api/sources` | `{ sources: [...] }` (response schema allows `url: ""` for unconfigured seeded presets) |
| `POST ./api/sources` / `PUT ./api/sources/{id}` | Create / update source (`radio`, `file`, `podcast`; validates `http(s)://` URL for `radio`/`podcast`) |
| `DELETE ./api/sources/{id}` | Delete source (`400 { code: "source_in_use" }` if referenced by `programs` or `program_slot_sources`) |
| `POST ./api/sources/test` | Body `{ type, url?, path?, podcast_order?, podcast_age_filter? }` (bypasses RSS cache; 6–8 s `ffprobe` timeout for HLS); returns `{ ok, code, detail, preview: { file_count?, matched_episodes?, next_episode?: { title, published_at } } }` |
| `GET ./api/media-folders` | `{ folders: string[] }` — subdirectories relative to `$MEDIA_DIR` (starting with `""` for root, max depth 3, skipping hidden dirs) |
| `POST ./api/votes` | Body `{ program_id?, file_path, source_id?, vote: -1\|0\|1 }` — records global music vote/hotness (`+1` stacks hotness up to `4.0`; `-1` marks disliked without skipping; `0` clears) and returns `{ program_id?, file_path, vote, like_count, hotness, effective_weight }` |
| `GET ./api/programs/{id}/history` | Recent radio timeframes, top music play counts, and played podcast episodes |
| `GET ./api/cast/devices` | `{ backend: "ha" \| "pychromecast" \| "unavailable", stream_url, devices: [{ device_id, name, state, is_casting_us }] }` (`?prewarm=true` warms engine on Cast popover open) |
| `POST ./api/cast/discover` | Trigger fresh discovery (for `pychromecast` backend) |
| `POST ./api/cast/play` / `POST ./api/cast/stop` | Body `{ device_id }` — `play` pre-warms `StreamEngine` with a `0.35 s` bounded readiness wait and starts Cast playback on selected receiver; `stop` stops Cast receiver |
| `GET`/`HEAD ./stream.mp3` | In-browser preview stream over Ingress |
| `GET`/`PUT ./api/podcast-cache/settings` | `{ auto_delete_played_episodes: bool }` — toggle automatic deletion of cached podcast files once an episode reaches the played threshold (enabling immediately sweeps already-played cached episodes) |
| `GET ./api/podcast-cache/episodes` | `{ episodes: [...], total_bytes, auto_delete_played_episodes }` — list downloaded cached podcast episodes |
| `POST ./api/podcast-cache/clear` | Body `{ episodes: [{ source_id, episode_guid }] }` — delete only selected cached episodes (`{ deleted_count, freed_bytes }`) |
| `POST ./api/contents/{id}/precache` | Returns `202 Accepted` scheduling non-blocking background pre-cache of unplayed episodes matching the Content's window (`{ content_id, status, downloaded_count, cached_count, failed_count }`) |
| `GET ./api/contents/{id}/precache` | Poll background pre-cache sync status/progress (`{ content_id, status: "idle"\|"queued"\|"running"\|"done"\|"error", downloaded_count, cached_count, failed_count }`) |
| `GET ./api/config/export` | Export portable JSON backup preserving `radio`, `podcast`, sanitized local `file` root sources, Contents (including Music Contents), and programs/slots |
| `POST ./api/config/import` | Import JSON configuration with `ImportSummary` deduplication (`id` -> path -> lowercase `name` for `file` roots, keeping recipient SAF URIs intact) |
| `GET ./api/songs/tree?source_id=` | List local music files and global vote/play-count metadata for a root `file` source (Ingress only) |
| `GET ./api/songs/details?source_id=&file_path=` | Extract ID3/tag metadata (`ffprobe`), duration, bitrate, global vote state, and play stats (Ingress only) |
| `GET ./api/songs/preview?source_id=&file_path=` | Serve local audio file via `FileResponse` bypassing GZip for `206 Partial Content` seeking (Ingress only) |
| `POST ./api/songs/rate` | Body `{ source_id, file_path, level: -1\|0\|1..4 }` — set global rating level (`0` clears; `1..4` sets exact weight) and sync queue |
| `POST ./api/songs/rate-folder` | Body `{ source_id, folder_path, level: -1\|0\|1..4, overwrite_rated?: bool }` — recursively rate unrated songs (or overwrite all songs, including clearing with `0`, when `overwrite_rated: true`) under `MEDIA_DIR`-relative `folder_path` |

#### Portable JSON Config Export & Import (`config_io.rs`)
- **Preserved Entities (HAOS `0.6.5+` / Android `v1.8.1+`):** JSON exports include all root sources (including `file` folders), all Contents (including Music Contents with relative selections/exclusions), and all program slots (including multiple slots sharing a Music Content/source).
- **Path Sanitization (`sanitize_portable_file_path`):** Strips Android SAF `content://` URIs, OS absolute paths, `.` / `..` traversals, and Windows drive prefixes to `""` on export while preserving safe relative NAS subpaths.
- **Root Matching on Import (`import_config_json`):** Matches `file` root sources by `id` -> non-empty relative path -> lowercase `name` without overwriting existing recipient SAF URIs or collapsing separate named custom folders.

#### Podcast Episode Pre-Caching & Auto-Delete (`podcast_cache`, Settings)
- **Content Option (`precache_episodes`) & Sync Cadence:** Podcast Content subsets (`ContentConfig.precache_episodes = true`) download matching unplayed episodes (`filter_content_episodes_at`, excluding GUIDs already in `podcast_played_episodes` across all programs on both HAOS and Android) into local app storage (`$DATA_DIR/podcast_cache/` in HAOS, `filesDir/podcast_cache/` on Android), keyed by `(history_source_id(source), episode_guid)` in `podcast_episode_cache`. Pre-caching runs on startup, on Content save/trigger, and periodically every 30 minutes (Android skips automatic background downloads on metered networks while keeping manual downloads enabled).
- **Download Caps:** Bounded to at most `20` episodes per Content subset, `1 GiB` total local podcast cache, and `250 MiB` per episode; incomplete `.part` files are always cleaned up on error or cancellation.
- **Offline/Local Playback Preference:** When resolving a podcast episode for playback, if a non-empty cached local file exists for `(history_source_id(source), episode.guid)`, play directly from the local file instead of streaming from `ep.url` (with seamless resume-seek `-ss` support and automatic fallback to `ep.url` if missing).
- **Clear Cached Episodes UI (Modal on Web UI, Activity on Android):** Settings provides **Clear downloaded episodes…** opening a dedicated confirmation modal (`clear_cache_modal.js`) on Web UI or dedicated `ClearPodcastCacheActivity` on Android that lists all cached episodes with every row **preselected**. Any episode unchecked by the user is preserved untouched; only remaining checked episodes are deleted.
- **Auto-Delete Played Episodes Toggle:** Settings includes `auto_delete_played_episodes` (`settings` key). When enabled, as soon as a podcast episode reaches the played threshold (`should_complete_podcast` / `record_podcast_played`) and finishes/closes playback—and via a catch-up sweep on startup, periodic sync, and whenever the toggle is turned ON (excluding any actively playing episode)—its local file and `podcast_episode_cache` row are deleted automatically.

#### Exact `GET ./api/status` Semantics
- Always present (even when dormant): `state` (`"dormant" | "starting" | "playing" | "error"`), `listeners` (`int`), `language` (`"de" | "en"` from SQLite `settings`), `active_program_id`, `active_program_name`, `local_time`, `timezone`, `stream_url` (`"http://<lan-ip>:8000/stream.mp3"`), `status_note_code`, `last_error_code`, `last_error_detail`.
- When `"dormant"`: `active_source_id`, `active_source_name`, `active_source_type`, `active_slot_id`, `active_slot_name`, `current_title`, `current_file_path` = `null`; `can_vote = false`, `current_vote = 0`, `current_hotness = 0.0`, `current_like_count = 0`, `can_skip_slot = false`, `can_skip_song = false`, `on_fallback = false`.
- `current_title`:
  - `file` → filename stem (or optional ID3 `Artist - Title` if probed, fallback to stem)
  - `podcast` → RSS episode `<title>`
  - `radio` → source `name` (no ICY parsing required in v1)
- `can_vote`: `true` iff `state == "playing"` and `active_source_type == "file"` and `current_file_path` is non-null (includes fallback NAS music). `current_vote` is always `-1 | 0 | 1`, `current_hotness` is decayed `0.0..4.0`, and `current_like_count` is total cumulative likes (`0` when neutral, disliked, or `can_vote == false`).
- `can_skip_slot`: `true` iff `state == "playing"` and `active_slot_id` is non-null.
- `can_skip_song`: `true` iff `state == "playing"` and `active_source_type == "file"`.
- `status_note_code` clears on the next source/slot transition or after 60 s; `last_error_code`/`last_error_detail` clear once audio recovers.

---

### Web GUI Requirements (`app/static/*` on Ingress `:8099`)

- **CRITICAL — HA Ingress Path & Routing Rule:** Every `fetch()`, `<script type="module" src="./app.js">`, `<link href="./styles.css">`, and `<audio>` URL **must be relative** (`./...`), never root-relative (`/...`). Use **in-memory state or `#hash` routing only** (never `history.pushState` pathname changes, which break relative `./api/...` URLs under HA Ingress).
- **CRITICAL — German by Default + DE/EN Translation (`i18n.js`):**
  - **All user-visible strings must be German (`de`) by default** — zero hardcoded English labels anywhere in HTML or JS.
  - Centralize every label, button, tooltip, placeholder, status badge, weekday pill (`Mo–So` / `Mon–Sun`), podcast filter/order label, confirmation prompt, and API `code` / `preview` formatter inside `app/static/i18n.js` (`TRANSLATIONS = { de: {...}, en: {...} }` + `t(key, vars)`).
  - Persist language in SQLite `settings.language` (`PUT ./api/settings/language`, default `'de'`), load authoritative value from `GET ./api/status` (`language`), and mirror in `localStorage` to prevent flicker on load; switching updates `document.documentElement.lang` and re-renders immediately.
- **Live polling:** Poll `GET ./api/status` every `2–3 s` (and refresh immediately after user actions).
- **Standalone PWA & Authelia SSO compatibility (`manifest.webmanifest`, `sw.js`, `pwa.js`):**
  - `index.html` declares standalone mobile meta tags, `./apple-touch-icon.png` (`180×180`), and `./manifest.webmanifest` with `crossorigin="use-credentials"` (all strictly `./` relative paths; `icon-192.png`, `icon-512.png`, and safe-zoned `icon-maskable-512.png`).
  - `sw.js` registers only `install`/`activate` lifecycle hooks with **no `fetch` listener** (never intercepting Authelia `302` redirects, live `/stream.mp3`, or `206` song previews) and `pwa.js` skips registration on `/api/hassio_ingress/` paths.
  - `api.js` (`requestJson`, reused by `songs_api.js`) sends `credentials: "same-origin"` and `redirect: "manual"`, treating `opaqueredirect`, `401`, and `200 text/html` responses as `auth_expired` — reloading cleanly when no edits are dirty or showing a single localized toast (`err_auth_expired`) when unsaved edits exist.
  - `.app-header` applies `env(safe-area-inset-top/left/right, 0px)` padding on both desktop and mobile breakpoints for notched standalone PWAs.

#### 1. Persistent Header (Visible on ALL Screens)
- **Left:** App brand + clickable **Active Program** pill (navigates to Program List or opens Active Program).
- **Center:** **Now Playing** readout — shows `Ruhezustand` / `Dormant` or active **Song / Episode / Station** title (+ slot/fallback indicator) alongside contextual icon controls:
  - **👍 / 👎 vote buttons:** Shown **only when `can_vote == true`** (local NAS music file, global across programs). 👍 always submits `+1` (stacking hotness up to `4.0`) and scales visually (`1.0×` when `current_vote != 1`, and `1.08 + 0.10 * clamp(current_hotness, 0.0, 4.0)` = `1.08×..1.48×` when `current_vote == 1`); 👎 submits `-1` when neutral/liked and `0` to undo when active, keeping the current track playing.
  - **Skip Song / Skip Slot:** Compact icon buttons shown contextually (`can_skip_song` / `can_skip_slot`), maximizing space for the active title.
- **Right:** Icon controls for **Queue / Up Next** (opens the 2-row queue drawer showing timestamp + full-width title on row 1, duration/source/slot badges and reorder/skip icons on row 2, with no `#N` numbers, top-right `×` close button beside the title, and **Queue Now** button), **Cast** (popout auto-closes on outside tap/click as does the Next 30 drawer), and **Language (`DE | EN`)**.

#### 2. Main Screen: Program Selection
- Displays all saved programs as cards, highlighting the **currently active program**.
- Actions on each card (compact icon buttons to maximize readability):
  - **Active program card:** Browser preview **Listen / Pause** (`Anhören` / `Pause`) icon button directly on the card (`audio.src = './stream.mp3?t=' + Date.now()`; stopping runs `audio.pause(); audio.removeAttribute('src'); audio.load();`), plus **Edit**, **Export**, and **Delete** icons.
  - **Inactive program cards:** **Activate**, **Edit**, **Export**, and **Delete** icons.
- Top icon actions: **Queue Now**, **+ New Program**, and **Import JSON** (Sources and Content live on their own bottom-navigation tabs).

#### 3. Program Editor Screen (Create / Edit Program + Sorted Schedule List)
- **Program Settings:** Name and ordered **Music / Fallback Sources** chain (index 0 = default, index 1+ = fallback chain). For existing programs, the candidate search, filters, and source list start collapsed behind an inline **`+` / `×` icon toggle** so scheduled slots stay prominent.
- **Sorted Slot Schedule (`slot_list.js` + `slot_time.js`):**
  - Renders a clean, natively scrolling vertical list of program slots sorted by `(start_minute, end_minute, name)` (no nested scroll container or touch-blocking drag canvas so mobile Home Assistant Ingress scrolling is smooth).
  - **Add Slot (`+` icon)** opens the **Slot Inspector modal** with an empty name and empty `source_ids` (no pre-selected default source such as `0630`); tapping any slot card edits it, and the inline trash icon removes it.
  - **Slot Inspector modal (`slot_modal.js` + `slot_time.js`, Android `TimePickerField` + `SlotEditorDialog`):**
    - Canonical native 24h time pickers: HTML5 `<input type="time">` on Web and Material 3 built-in `TimePicker` dialogs (`is24Hour = true`) on Android, paired with a `"24:00"` end-of-day toggle for end times (start and `repeat_until` pickers stay within `00:00`–`23:59`).
    - Slot Name, Enabled toggle, Start & End time pickers.
    - **Source Collection & Mode:** **Queue** (`queue`) vs. **Random** (`random`) multi-source ordered list (`≥1` unique source; search/filter/candidate list collapsible behind `+` / `×`). Each **podcast** row in the slot source list includes a per-source **After episode** fill-mode selector (`next_source` default, `play_another`, `end_early`).
    - **Repeat every hour** (`Stündlich wiederholen`) checkbox (enforces duration `1..60` min) + optional **Repeat until** (`Wiederholen bis (optional)`, `repeat_until_minute`) time picker with a clear button (`×`).
    - Weekday pills (`Mo`–`So` / `Mon`–`Sun`).
    - **Soft end** (`soft_end`, default ON, visible on all slots; finishes the currently playing song or podcast episode past `end_minute` up to the `3600 s` safety cap instead of cutting off; shown as a badge on slot cards).
    - Delete Slot button.

#### 4. Shared Add / Edit Source & Content Modals
- Source Type selector: **Radio** (`url`), **Datei / NAS-Ordner** / **File / NAS Folder** (relative folder dropdown from `./api/media-folders`), or **Podcast** (`url`, **Reihenfolge / Order**: `Älteste zuerst` / `Neueste zuerst`, **Zeitraum / Date Filter**: `Heute` / `Diese Woche` / `Dieser Monat` / `Dieses Jahr` / `Alle`).
- Content music tree & episode lists preserve scroll position when toggling selection checkboxes and expose a single icon-only expand/collapse toggle (`UnfoldMore` / `UnfoldLess`).
- **Test Source** (`Quelle testen`) button (`POST ./api/sources/test`) formatting the structured `preview` object via `i18n.js` (file count, matched episode count, and next episode title & publish date).

#### 5. Songs Browser Screen (5th Bottom Tab — Between Programs & Content)
- **Navigation (`bottom_nav.js`, `#songs`):** Five single-line ellipsized bottom-navigation tabs: **Programs** (`Programme`), **Songs**, **Content** (`Inhalte`), **Sources** (`Quellen`), and **Settings** (`Optionen` in DE, keeping the screen heading as `Einstellungen`).
- **Tree view & controls:** Select any root `file` source, expand/collapse folders recursively with aggregated folder stats (song count, unrated count, rated counts), search by title/path, filter (all / unrated / rated / disliked), and sort (name, rating, play count).
- **Details, Listen-In & Queue:**
  - **Details modal:** Displays `ffprobe` ID3 tags (title, artist, album, year, genre), duration, bitrate, global vote/hotness weight, and cumulative play count.
  - **Local preview player:** In-browser `<audio id="song-preview-audio">` fetching `./api/songs/preview?source_id=&file_path=` (uncompressed HTTP Range seeking via `206 Partial Content`). Starting a preview pauses live stream preview and restores it on close/leave; leaving `#songs` stops preview cleanly. Previews never record play history or mutate the queue.
  - **Queue Now:** Reuses `POST ./api/stream/upcoming/manual` (up to 5 items; surfaces `manual_queue_full` on `409`).
- **Rating & Folder Rating (`Unrated` / `All` Toggle):**
  - Single songs support Dislike (`-1`), Clear/Unrated (`0`), and Like levels `1`–`4` (weights `2.00×`, `2.75×`, `3.50×`, `4.25×`).
  - Folder rating offers a two-state **Unrated** / **All** toggle (defaults to **Unrated** when unrated tracks exist, or **All** when all tracks are rated): **Unrated** applies `-1` or `1`–`4` recursively only to unrated songs (`vote == 0 && like_count == 0`), while **All** (`overwrite_rated: true`) overwrites existing ratings and also allows `0` to clear a folder back to neutral.

---

## 3. Engineering & Code Quality Guidelines (Mandatory for the Flash Agent)

Every file, class, and function must follow these mechanically enforced maintainability rules:

### Size, Complexity & Single-Purpose Rules
- **Single purpose:** Every class and method has **one clear responsibility** — split instead of adding flags or multi-stage blocks.
- **Line width:** **≤ 80 characters** across all Python and JS files.
- **Statements per function/method:**
  - Production code (`app/`): **≤ 8 executable statements** (mechanically enforced via Ruff `PLR0915` & Pylint `--max-statements=8`).
  - Tests (`tests/`): **≤ 15 executable statements** (enforced via Pylint `--max-statements=15`).
- **File size:** **≤ 250 lines** per `.py` and `.js` file (enforced by `tests/test_code_limits.py`; keep translations split in `i18n_de.js` / `i18n_en.js` so strings are never truncated).
- **Complexity & signatures:** Cyclomatic complexity **≤ 6** (`C901`), max **5 arguments** per function (`PLR0913` — group related parameters into a frozen dataclass), max nesting depth **≤ 3** (prefer early returns / guard clauses).
- **Typed contracts everywhere:** Pass typed Pydantic models or frozen `dataclass`es between modules — **no untyped `dict[str, Any]`** across module boundaries; must pass `mypy app/`.
- **Error handling & logging:** **Never** write `except Exception: pass`. Catch specific exceptions and log via `logging.getLogger(__name__)` (never `print()`).

### Module Boundaries (Pure Core / Imperative Shell)
Keep pure business logic isolated from I/O so it is trivial to read and test in milliseconds:
- `scheduler.py` — **pure functions only** (no DB, HTTP, or FFmpeg): slot matching, `repeat_hourly`, overlap precedence, queue/random selection, podcast date/order filtering.
- `pcm.py` — **pure functions only**: `s16le` crossfade, silence generation, 4-byte frame alignment.
- `db.py` — SQLite persistence only (no HTTP, no FFmpeg).
- `sources.py` — URL/`.m3u`/`.pls`/RSS/NAS resolution and duration probing only.
- `cast.py` — HA Core API & optional `pychromecast` adapters only.
- `engine.py` — thin `asyncio` orchestrator for FFmpeg lifecycles, PCM pump, and client fan-out.
- `routes/` & `main.py` — thin FastAPI routers (validate → call service → return; **zero** SQL or FFmpeg logic in routes).

### Frontend Maintainability & Safety (`app/static/*.js`)
- Follow the same **≤ 250 lines/file**, **≤ 80 chars/line**, and **single-purpose function** rules.
- **No unsafe `innerHTML`:** Never interpolate dynamic strings (NAS filenames, podcast titles, station names, errors) into `innerHTML`. Build nodes via `dom.js` (`el(tag, attrs, children)` using `textContent`).
- Keep client state in one small state object with clean render functions rather than scattered DOM mutations inside event handlers.

### Offline, Sub-Second Testing & Dependency Injection
- Every module (`scheduler`, `pcm`, `db`, `sources`, `cast`, `engine`, `routes`) must have unit/API tests in `tests/`.
- **100% offline & < 1 s per test (mechanically enforced):**
  - Inject external boundaries: `now_fn` (clock), `http_client` (mocked via `httpx.MockTransport`), `subprocess_factory` (fake in-memory PCM/EOF/stall streams), `cast_backend`, and configurable watchdog/idle timeouts (e.g., `0.05 s` in tests instead of `12 s`/`15 s`).
  - Use fresh `tmp_path` SQLite DBs per test and `httpx.AsyncClient(transport=httpx.ASGITransport(app=...))` for FastAPI route tests (no TCP sockets needed).
  - Include `tests/test_code_limits.py` asserting every `app/**/*.py` and `app/static/*.js` file is ≤ 250 lines.

### Tooling Config (`pyproject.toml`) & Mandatory "Definition of Done" Gate

```toml
[tool.ruff]
line-length = 80
target-version = "py312"
exclude = ["radio_core", "radio_core_py"]

[tool.ruff.lint]
select = ["E", "F", "I", "B", "C90", "PLR"]

[tool.ruff.lint.mccabe]
max-complexity = 6

[tool.ruff.lint.pylint]
max-statements = 8
max-args = 5
max-branches = 6

[tool.ruff.lint.per-file-ignores]
"tests/*" = ["PLR0915"]

[tool.pylint.main]
disable = ["missing-module-docstring", "too-few-public-methods"]
jobs = 0

[tool.pylint.format]
max-line-length = 80

[tool.pylint.design]
max-args = 5
max-branches = 6

[tool.mypy]
python_version = "3.12"
disallow_untyped_defs = true
ignore_missing_imports = true

[[tool.mypy.overrides]]
module = "radio_core_py.*"
ignore_errors = true

[tool.pytest.ini_options]
asyncio_mode = "auto"
```

**Before declaring work complete, the agent MUST run and pass this gate with 0 errors:**

```bash
ruff format --check . \
  && ruff check . \
  && pylint --max-statements=8 app/ \
  && pylint --max-statements=15 tests/ \
  && mypy app/ \
  && pytest --timeout=1 --disable-socket --allow-unix-socket
```

---

## 4. Build & Verification Checklist (For the Flash Agent)

1. **Scaffold add-on** (`config.yaml` with `init: true`, `Dockerfile` on `python:3.12-slim` with `WORKDIR /app` + `CMD`, `pyproject.toml`, `requirements.txt` + `requirements-dev.txt`) with `DATA_DIR`/`MEDIA_DIR`/`OPTIONS_FILE`/`LAN_HOST` env support, dual FastAPI servers with centralized signal handler, modular `app/routes/`, and `StaticFiles` mounted last.
2. **Implement `models.py` & `db.py`**: typed Pydantic/frozen dataclass contracts, per-connection FK/busy_timeout helper, WAL mode, `program_slot_sources` (`UNIQUE`), `CHECK (end_minute > start_minute)`, `repeat_hourly` duration validation, relative `sources.path`, German-labeled presets (allowing `url: ""` in response schema) + `"Standardprogramm"` (`default=nas_default`, `fallback=br3_live`), `settings.language` (`'de'`), preserving `slot.id`s on `PUT`, `music_play_counts`/`song_votes` `ON DELETE SET NULL`.
3. **Implement pure core (`scheduler.py`, `pcm.py`)**: pure slot matching, `repeat_hourly`, daily precedence, multi-source `queue`/`random` selection, podcast date/order filtering, clamped `s16le` crossfade & silence chunks — plus offline unit tests.
4. **Implement `sources.py` & `cast.py`**: shared `USER_AGENT`, path-suffix `.m3u8`/`.pls`/`.m3u` (`#EXT-X-` check) without `httpx.get()` on live streams, `podcast.url` guard, relative `$MEDIA_DIR` validation, 120 s RSS cache, naive `<pubDate>` UTC handling, `<itunes:duration>` + async `ffprobe`, structured `preview` in `POST ./api/sources/test`, HA Core API Cast backend (Bearer token, CIDR strip, `supported_features & 512`, flat `play_media` JSON) + optional `asyncio.to_thread` `pychromecast` dev backend.
5. **Implement `engine.py`**: DI-friendly orchestrator with monotonic 100 ms PCM pump + drift clamp, non-blocking `put_nowait` fan-out, persistent MP3 encoder with Cast flags, HTTP `-rw_timeout`/`-reconnect*` before `-i`, `-map 0:a:0?`, 12 s no-PCM startup/stall watchdog, overrun non-preemption + schedule re-evaluation, `skip-slot` + `skip-song` + unified `1/3` duration threshold with `recorded_played` flag & `INSERT OR IGNORE`, fallback + 45 s recovery, `DELETE` active-program reload, `kill_proc`, and 15 s idle shutdown.
6. **Build `app/static/*`**: `dom.js` (`el()` with `textContent`, zero unsafe `innerHTML`), `i18n_de.js` + `i18n_en.js` + `i18n.js` (German default + EN toggle + structured error/preview formatters), hash/in-memory routing (no `pushState` paths), persistent header (active program, now playing, conditional 👍/👎, conditional Skip Song, conditional Skip Slot, Cast popover, `DE | EN` toggle), Program Selection screen (with browser Listen/Pause toggle on the active program card), Program Editor with sorted slot list (`slot_list.js`) + canonical `<input type="time">` & `24:00` pickers (`slot_time.js`), and shared Source modal.
7. **Verify before finishing:**
   - **Automated Quality & Test Gate:** Run the full Section 3 gate command (`ruff`, `pylint` 8/15 stmts, `mypy`, `pytest --timeout=1 --disable-socket --allow-unix-socket`, plus `test_code_limits.py`) with 0 failures.
   - **Security & Shutdown:** `GET http://localhost:8000/api/programs` returns `404`; `HEAD http://localhost:8000/stream.mp3` returns `200` with Cast headers and spawns **0 `ffmpeg` processes**; `SIGTERM`/`Ctrl+C` exits cleanly within 3 s with 0 zombie processes.
   - **Dormancy:** 0 listeners → 0 `ffmpeg` processes; connect client → MP3 bytes in <1 s; disconnect → all `ffmpeg` processes exit after 15 s.
   - **i18n (DE default + EN toggle):** Fresh load renders 100% in German (including test previews & errors); clicking `EN` switches immediately and persists across reload.
   - **Program switching, history & votes:** Switch active program while streaming → seamless crossfade; verify `radio_history`, `music_play_counts`, `podcast_played_episodes`, and global music-only `song_votes` (`+1` stacking hotness/`-1` non-skipping dislike/`0` clear) in `radio.db`.
   - **Multi-source slots (`queue` vs `random`), per-source podcast fill modes & `soft_end`:** Queue skips empty or consumed podcasts to the next source (e.g., `2'` news + `5'` sketch + `3×3'` music → `16'` soft end back to default radio); random picks only from eligible unconsumed sources; `next_source` advances after 1 episode, `play_another` repeats while eligible, `end_early` ends the slot immediately; `soft_end = true` lets playing podcasts and music finish past `end_minute` (3600 s cap) while live radio ends at `end_minute`; `soft_end = false` hard-cuts at `end_minute`.
   - **Skip Slot & Skip Song + first-third rule:**
     - When no slot is active, Skip Slot button is hidden and `POST ./api/stream/skip-slot` returns `409`.
     - When playing NAS music, Skip Song button is shown; clicking `< 1/3` advances track without incrementing `music_play_counts`; clicking `≥ 1/3` keeps it counted.
     - When a slot is active, clicking Skip Slot `< 1/3` returns to default music until next slot without marking podcast played; `≥ 1/3` records it played.
   - **Sorted Slots UI:** Add, edit, toggle `24:00` end-of-day, configure `repeat_hourly` + `repeat_until_minute`, reorder slot sources, and save; reload page and confirm chronological sorting, exact persistence, and preserved `slot.id`s.

---

## 5. Local Testing on a Developer PC (Outside Home Assistant)

Because the app has no hard Home Assistant dependencies and parameterizes `DATA_DIR`, `MEDIA_DIR`, `OPTIONS_FILE`, and `LAN_HOST`, you can develop and test everything—including casting to a real Nest Home—on a regular PC before deploying to HAOS.

### Option A: Fastest Dev Loop (Direct Python)
With Python 3.12+ and `ffmpeg` installed, place a couple of sample audio files into `./dev_media` and run from `radio_program/`:

```bash
mkdir -p dev_data dev_media
pip install -r requirements-dev.txt
DATA_DIR=./dev_data MEDIA_DIR=./dev_media TZ=Europe/Berlin python -m app.main
```

- **GUI:** Open `http://localhost:8099` in your browser (relative `./api/...` and `./stream.mp3` paths work identically at `/` as they do under HA Ingress).
- **Stream:** Open `http://localhost:8000/stream.mp3` in VLC, `ffplay`, or a browser tab.
- **Cast Button:** Automatically uses the `pychromecast` LAN backend on your PC (ensure inbound TCP port `8000` is allowed by your PC firewall so the Nest can connect back; set `LAN_HOST=<your-pc-ip>` if auto-detection picks a VPN/virtual adapter).

### Option B: Closest to HAOS (Docker)
Tests the exact `Dockerfile` and FFmpeg/Python container environment that HAOS will build:

```bash
docker build -t radio-program ./radio_program
docker run --rm -p 8099:8099 -p 8000:8000 \
  -e TZ=Europe/Berlin \
  -v "$PWD/dev_data:/data" \
  -v "$PWD/dev_media:/media:ro" \
  radio-program
```

*(Note: the HAOS Docker image intentionally omits `pychromecast` since HAOS uses HA's built-in Cast integration. To test direct Cast from your PC, use Option A or Option C.)*

### Option C: Manual Cast Test via CLI or HA
- **Using [`catt`](https://github.com/skorokithakis/catt):**
  ```bash
  pip install catt
  catt -d "Your Nest Name" cast "http://<YOUR-PC-LAN-IP>:8000/stream.mp3"
  ```
- **Or using your existing Home Assistant:** Call `media_player.play_media` (under **Developer Tools → Actions**) targeting your Nest entity with `media_content_id: "http://<YOUR-PC-LAN-IP>:8000/stream.mp3"` and `media_content_type: "audio/mpeg"`.

### What Is Unique to HAOS (Not Exercised Locally)
1. **HA Ingress subpath prefix** (`/api/hassio_ingress/<token>/`) — works automatically as long as all frontend URLs stay strictly relative (`./...`).
2. **HA Core API Cast backend & Supervisor `/network/info`** — exercised once deployed to HAOS with `homeassistant_api: true` and `hassio_api: true`.
3. **`config.yaml` manifest parsing** by HA Supervisor — verified once you copy `radio_program/` into `/addons/radio_program/` and refresh the Add-on Store.

---

## 6. How the Newcomer Installs & Uses It in Home Assistant

1. **Prerequisite — Google Cast Integration:** Make sure your Nest Home (and any Google Home Speaker Groups) appear in HA under **Settings → Devices & services → Google Cast**.
2. **Mount Router NAS:** Go to **Settings → System → Storage → Add network storage**, add your router NAS (SMB/NFS), set usage to **Media**, and name it (e.g., `router_nas`).
3. **Install the Local Add-on:**
   - Using the **Samba share** (or **Advanced SSH & Web Terminal**) add-on, copy the `radio_program` folder to **`/addons/radio_program/`** (in Samba: `\\homeassistant\addons\radio_program\`).
   - Go to **Settings → Add-ons → Add-on Store → ⋮ (top right) → Check for updates**, refresh the browser if needed, scroll to **Local add-ons**, click **Radio Program Stitcher**, and click **Install** *(takes ~1–2 minutes to build on a Raspberry Pi)*.
   - *(Note: If you add or change Network Storage shares later, restart this add-on once so it sees the updated `/media` mount.)*
4. **Configure & Cast:** Start the add-on, enable **Show in sidebar**, open **Radioprogramm** in the sidebar (use the `DE | EN` toggle in the top header anytime to switch between German and English), select or create a program, arrange your daily schedule slots, and click the **Cast button** in the top header to send the stream to your Nest Home or Speaker Group!
5. **Optional — 1-Tap HA Dashboard Button:** If you also want a button directly on your HA Dashboard (in addition to the add-on's Cast button), add a Manual Card with:

   ```yaml
   type: button
   name: Radioprogramm starten
   icon: mdi:radio
   tap_action:
     action: perform-action
     perform_action: media_player.play_media
     target:
       entity_id: media_player.your_nest_or_speaker_group
     data:
       media_content_id: "http://<YOUR-HA-IP>:8000/stream.mp3"
       media_content_type: "audio/mpeg"
       extra:
         title: "Radioprogramm"
         stream_type: "LIVE"
   ```

---

## 7. Queue Now (Manual Priority Queue)

- **Entry points (Web UI & Android):** Accessible from both the top of the **Programs** view and the **Next 30** upcoming sheet via the `Queue Now` (`PlaylistAdd`) action.
- **Cross-source search:** Searches all root `file` (music) and `podcast` sources across the library, with `All` / `Music` / `Podcast` filtering and instant add without losing scroll/query state.
- **Queue semantics (shared in `radio_core`):**
  - Up to **5** items may be manually queued per program (`MAX_MANUAL_QUEUE = 5`; additional attempts return `409 manual_queue_full` / disabled UI).
  - Manual entries are stored in FIFO order; queueing another item never deletes earlier manual entries. Only playback, skipping, or explicit per-item removal (`✕`) removes an entry; reshuffling preserves manual entries untouched.
  - Queued entries play **immediately after the currently playing track/episode**. If a live **radio** stream is currently playing, queueing immediately preempts the radio stream (pushing the radio back behind the manual item(s)).
  - Projection (`project_upcoming`) emits manual items ahead of scheduled items and recalculates all subsequent timestamps, slot boundaries, and radio push-backs so the rest of the program fits cleanly behind them.
- **HAOS API endpoints:**
  - `GET /api/stream/upcoming/catalog?q=&kind=&refresh=` — cross-source searchable catalog of root music files and podcast episodes.
  - `POST /api/stream/upcoming/manual` — enqueue a manual song or podcast episode (preempts live radio immediately).
  - `POST /api/stream/upcoming/manual/remove` — remove a single queued manual item by `manual_id`.

---

## 8. Standalone Native Android App (`android/`, `v1.8.0+`)

The Android application (`minSdk = 26`, `targetSdk = 35`, `compileSdk = 35`) runs completely standalone on-device with no backend server or WebView, sharing the exact same Rust domain core (`radio_program/radio_core/`) via UniFFI/JNA.

### Runtime & Playback Architecture
- **Shared Rust Core (`RadioCore`):** Opened at `filesDir/radio_program.db` with persistent SQLite WAL connection pooling (`synchronous=NORMAL`), providing identical scheduling, weighted shuffling/hotness, Content filtering, manual Queue Now, 30-entry projection, RSS/PLS/M3U parsing, and portable JSON config import/export (preserving sanitized local `file` folders, Music Contents, and local-music slots).
- **Media3 Audio Engine (`PlaybackEngine` + `RadioPlaybackService`):** Dual-player crossfade engine built on AndroidX Media3 (`ExoPlayer` + HLS + `MediaSessionService`) with background foreground-service notification, lock-screen controls, and podcast resume/pre-cache playback.
- **Fast SAF Local Library (`SafMediaLibrary`):** Traverses user-selected `OpenDocumentTree` folders using batched `ContentResolver.query` calls against `DocumentsContract.buildChildDocumentsUriUsingTree(...)` (one IPC query per folder instead of per-file `DocumentFile` round-trips), falling back to `DocumentFile.listFiles()` if a document provider rejects direct queries, with a 5-minute TTL folder cache and pure unit-tested child classification (`classifySafChildren`).
- **Lazy Startup (`AppContainer`, `HttpFetcher`, `AppUpdater`):** `OkHttpClient` instances (`client`, `downloadClient`) and `AppUpdater` are deferred via `by lazy` so `Application.onCreate()` avoids eager thread-pool/socket initialization before the first network request.
- **UI & Feature Parity (Jetpack Compose, German default `DE | EN`):**
  - Icon-first controls, collapsible source picker (`+` / `×`) for existing programs, 2-row **Next 30** sheet with top-right `×` close button and outside-tap dismissal, **Queue Now** (up to 5 items with instant live-radio preemption), scroll-preserving Content selection trees with icon-only expand/collapse toggles, **Songs** bottom tab (`SongsScreen`, `SongBrowserModel`, `SongBrowserDialogs`, `SongMetadataExtractor`, and local `SongPreviewPlayer` pausing/restoring live playback with seekable preview, rating levels `-1, 0, 1..4`, unrated-only recursive folder rating, and Queue Now), dedicated `ClearPodcastCacheActivity`, and Settings **Update Check** (`AppUpdater` reading `android-apk/latest.json`).

### Release Build, R8 Optimization & Signing (`v1.8.0+`)
- **Gradle & R8 Configuration (`android/gradle.properties`, `android/app/build.gradle.kts`, `android/app/proguard-rules.pro`):**
  - Enabled `org.gradle.caching=true`, `org.gradle.parallel=true`, `org.gradle.configuration-cache=true`, and `android.enableR8.fullMode=true`.
  - Release builds enable `isMinifyEnabled = true` and `isShrinkResources = true` with JNA `Structure` (`-keepattributes RuntimeVisibleAnnotations,InnerClasses,EnclosingMethod,Signature`) and `uniffi.radio_core.**` keep rules, shrinking DEX payload from 8 files (`62.91 MB` uncompressed) to 1 `classes.dex` (`4.30 MB` uncompressed / `2.06 MB` compressed) and total release APK size to `~13.8 MB` (down from `~32–36 MB` debug APKs).
  - Bundles stripped `arm64-v8a` and `x86_64` `libradio_core.so` (`lto = "thin"`, `codegen-units = 1`, stripped post-bindgen via NDK `llvm-strip --strip-unneeded`).
  - JVM unit tests (`gradle testDebugUnitTest`) load the host release `libradio_core.so` via `jna.library.path` with `RADIO_DB_SYNC_OFF=1`.
- **Release Signing & Upgrade Path (`v1.8.0` / `versionCode = 29`, current `v1.10.2` / `versionCode = 34`, package `com.friedrichhauser.radio`):**
  - Release signing reads `android/keystore.properties` (supporting PKCS12 `.p12` keystores), falling back to `ANDROID_KEYSTORE_PATH` / `ANDROID_KEYSTORE_PASSWORD` / `ANDROID_KEY_ALIAS` / `ANDROID_KEY_PASSWORD` env vars or `~/.android/radio_program_signing.properties` (falling back to debug signing on unconfigured dev machines; `*.jks`, `*.keystore`, `*.p12`, and `android/keystore.properties` are gitignored).
  - Release APKs are published to the `android-apk` branch (`RadioProgram-v<versionName>-release.apk` + `latest.json`) and verified with `apksigner verify`.
  - `v1.8.1` (`versionCode = 30`) preserves local music folders, Music Contents, and local-music slots across JSON export/import while stripping device-local SAF `content://` URIs (so custom folders imported onto a new device only need their folder re-picked once).
  - `v1.9.0` (`versionCode = 31`) adds the **Songs** tree browser screen with local seekable audio preview, metadata details, single-song rating (`-1, 0, 1..4`), recursive unrated-only folder rating, and manual Queue Now integration.
  - `v1.10.1` (`versionCode = 33`) switches the Android application ID and Kotlin package to `com.friedrichhauser.radio` and signs release APKs with the local `android/keystore.properties` PKCS12 keystore. Installs alongside older `com.fhorschig.radioprogram` builds (export/import JSON config to migrate); future `com.friedrichhauser.radio` releases upgrade in-place.
  - `v1.10.2` (`versionCode = 34`) opens `SongDetailsSheet` (metadata, preview, rating, queue) on long-press for local-music tracks in `UpcomingSheet`, `QueueNowSheet`, and `SongsScreen` via `TrackSongDetails.kt`. Upgrades in-place from `v1.10.1`.

