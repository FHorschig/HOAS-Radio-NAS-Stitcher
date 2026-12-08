# Radio Program — Android APK Builds

Standalone native Android app (Kotlin + Jetpack Compose + Media3 + Storage Access Framework) backed by the shared Rust UniFFI core (`libradio_core.so` for `arm64-v8a` and `x86_64`).

- **Version:** `1.0.1` (versionCode `2`) — fixes `ForegroundServiceDidNotStartInTimeException` crash after ~5s of playback, adds cross-protocol HTTP redirects for radio streams, and guards SAF/coroutine errors
- **Built from commit:** `abfe90f` (`main`)
- **File:** [`RadioProgram-v1.0.1-debug.apk`](./RadioProgram-v1.0.1-debug.apk) (32 MB, debug-signed for sideloading)
- **SHA-256:** `816968a7b259d16239cdc4f8bc1e67e7c9080c4d0ece3777c12af3efa218acab`

## Install / Update
1. Download `RadioProgram-v1.0.1-debug.apk` directly on your Android device (click the file → **Download raw file**), or install over USB via `adb install -r RadioProgram-v1.0.1-debug.apk`.
2. Allow **Install unknown apps** when prompted (upgrades cleanly over v1.0.0 without losing your saved programs/sources).
3. Open **Quellen / Sources**, edit **Router-NAS Musik** (or add a **Lokaler Ordner / Local Folder** source), and select your local music folder via Android's folder picker.
