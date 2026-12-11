# Engineering & Coding Standards

This document consolidates the repository's coding standards, architecture boundaries, testing rules, quality gates, and release workflow for all agents and contributors. Full system specifications live in `design.md`, and open review findings / UI backlog items are tracked in `BACKLOG.md`.

---

## 1. Repository Architecture & Generated Artifacts

- **Shared Rust Core (`radio_program/radio_core/`):** SQLite schema/persistence, scheduling, selection, projection, content rules, RSS parsing, config import/export, and UniFFI bindings (`radio_core`).
- **HAOS Python Add-on & Web UI (`radio_program/app/`):** FastAPI backend, `ffmpeg` PCM/MP3 pipeline, Cast control, and vanilla JS frontend (`radio_program/app/static/`).
- **Android App (`android/`):** Kotlin, Jetpack Compose, and Media3 (`ExoPlayer`) app consuming `radio_core` via UniFFI/JNA.

### Gitignored Generated Artifacts
Never commit generated UniFFI bindings or compiled shared libraries. Regenerate them after any change to `radio_program/radio_core/`:
- **Python bindings (`radio_program/radio_core_py/`):**
  ```bash
  python scripts/build_core.py   # run in radio_program/
  ```
- **Android JNI libs (`android/app/src/main/jniLibs/`) & Kotlin bindings (`android/app/src/main/java/uniffi/`):**
  ```bash
  bash android/scripts/build_rust_android.sh
  ```

---

## 2. Core Engineering Principles (All Components)

- **Single-purpose design:** Every class, struct, and function has one clear responsibility. Split modules and functions instead of adding mode flags or multi-stage blocks.
- **Pure Core / Imperative Shell:** Keep pure domain logic (scheduling, source/episode selection, timeline projection, content rules, PCM/crossfade math) isolated from I/O. Keep FastAPI routes, DB layers, and Compose/JS views thin.
- **Cross-platform parity:** Shared business logic, database schema, fade policy, and JSON config import/export belong in `radio_program/radio_core/`.
- **Typed contracts:** Pass typed models (Pydantic models / frozen dataclasses in Python, typed structs/records in Rust/Kotlin) across module boundaries. Avoid untyped `dict[str, Any]` in Python.
- **Error handling & logging:** Never write `except Exception: pass` or use `print()`. Catch specific exceptions and log via `logging.getLogger(__name__)`.
- **Security & i18n:** Never commit tokens, credentials, or secrets. Maintain German (`de`, default) and English (`en`) string parity across the Web UI (`radio_program/app/static/i18n_de.js`, `i18n_en.js`) and Android (`Strings.kt`).

---

## 3. Language & Component Standards

### HAOS Python (`radio_program/app/`, `radio_program/tests/`)
Mechanically enforced via `radio_program/pyproject.toml` and `radio_program/tests/test_code_limits.py`:
- **Line width:** `<= 80` characters.
- **File size:** `<= 250` lines for every `app/**/*.py` file.
- **Statements per function/method:**
  - Production (`app/`): `<= 8` executable statements (Ruff `PLR0915`, Pylint `--max-statements=8`).
  - Tests (`tests/`): `<= 15` executable statements (Pylint `--max-statements=15`).
- **Complexity & signatures:**
  - Cyclomatic complexity `<= 6` (McCabe `C901`).
  - Max `5` arguments per function (`PLR0913` / Pylint `max-args = 5` — group related arguments into a frozen dataclass).
  - Max `6` branches per function (`max-branches = 6`).
  - Max nesting depth `<= 3` (prefer early returns and guard clauses).
  - Max `20` public methods per class (Pylint `R0904`).
- **Typing & lint:** `disallow_untyped_defs = true` under `mypy app/`; `ruff format --check .`, `ruff check .`, and `pylint` (`10.00/10`) must all pass cleanly.

### HAOS Web UI (`radio_program/app/static/*.js`)
Mechanically enforced via `radio_program/tests/test_code_limits.py`:
- **File size:** `<= 250` lines per `.js` file (keep translations split across `i18n_de.js` and `i18n_en.js` rather than truncating).
- **Line width:** `<= 80` characters.
- **Structure:** Single-purpose functions with a small centralized state object and clean render functions.
- **XSS safety:** Zero `innerHTML` usage. Construct DOM nodes with `dom.js` (`el()` using `textContent`).
- **HA Ingress compatibility:** Use strictly relative `./` paths (`./api/`, `./styles.css`, `./app.js`).

### Shared Rust Core (`radio_program/radio_core/`)
Configured via `radio_program/radio_core/rustfmt.toml` and `radio_program/radio_core/clippy.toml`:
- **Formatting:** `rustfmt` (`edition = "2021"`, `max_width = 100`, `tab_spaces = 4`, Unix newlines).
- **Clippy:** `cognitive-complexity-threshold = 18`, `too-many-arguments-threshold = 10`, zero warnings (`cargo clippy --all-targets -- -D warnings`).
- **Persistence & structure:** Wrap multi-statement SQLite mutations in transactions and keep modules focused and single-purpose.

### Android App (`android/`)
- **Compiler hygiene:** Zero Kotlin compiler warnings on `gradle testDebugUnitTest assembleRelease` (and `assembleDebug`).
- **Single-purpose & pure core:** Extract pure logic (fade math, unsaved-change checks, playlist tree models) into small, unit-testable Kotlin files. Keep new or refactored UI and playback components focused and avoid growing already-large files (`RadioApp.kt`, `PlaybackEngine.kt`). *(Note: no automated `ktlint` or `detekt` plugin is configured yet.)*
- **APK verification:** Built release APKs use R8 minification/resource shrinking (`isMinifyEnabled = true`, `isShrinkResources = true`), must bundle both `arm64-v8a` and `x86_64` `libradio_core.so`, pass `apksigner verify`, and contain no embedded tokens.

---

## 4. Testing Rules

- **Offline, deterministic, sub-second:** Inject clocks, `httpx.MockTransport`, fake subprocesses, and short watchdog/tick timeouts in tests; use fresh `tmp_path` SQLite DBs per test.
- **Socket isolation:** Run Python tests with `--timeout=1 --disable-socket --allow-unix-socket` (all network I/O mocked).
- **Avoid CPU contention:** Do **not** run `pytest --timeout=1` concurrently with heavy builds (`gradle`, `cargo build`) to prevent timing-test flakiness.
- **Android host library:** Android JVM unit tests load host `libradio_core.so` from `radio_program/radio_core/target/release` via `jna.library.path`; ensure the release library is built before running `gradle testDebugUnitTest`.

---

## 5. Mandatory Quality & Test Gates

Run all relevant gates with zero errors/warnings before committing:

1. **Shared Rust Core (`radio_program/radio_core/`):**
   ```bash
   cargo fmt --check && cargo test && cargo clippy --all-targets -- -D warnings
   ```
2. **HAOS Python Add-on & Web UI (`radio_program/`, after `python scripts/build_core.py`):**
   ```bash
   ruff format --check . \
     && ruff check . \
     && pylint --max-statements=8 app/ \
     && pylint --max-statements=15 tests/ \
     && mypy app/ \
     && pytest --timeout=1 --disable-socket --allow-unix-socket
   ```
3. **Android App (`android/`, after `bash android/scripts/build_rust_android.sh`):**
   ```bash
   gradle testDebugUnitTest assembleRelease
   ```
   Verify ABI libraries (`arm64-v8a`, `x86_64`) inside the APK and run `apksigner verify` on the built APK.

---

## 6. Versioning, Git & APK Publishing Workflow

- **Always commit and push:** After verifying changes, commit and push to `origin/main` (do not leave unpushed local work).
- **HAOS add-on version:** Bump `version` in `radio_program/config.yaml` when releasing HAOS add-on changes.
- **Android APK releases:**
  - Bump `versionCode` and `versionName` in `android/app/build.gradle.kts` when releasing Android changes.
  - Fetch the APK branch explicitly with `git fetch origin +refs/heads/android-apk:refs/remotes/origin/android-apk`.
  - Publish the verified release APK (`RadioProgram-v<versionName>-release.apk`) and updated `latest.json` (`versionCode`, `versionName`, `apkFile`, `sha256`, `sizeBytes`, `commit`, `notes`) to `origin/android-apk`.
