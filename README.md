# Radio Program — Android APK Builds

Standalone native Android app (Kotlin + Jetpack Compose + Media3 + Storage Access Framework) backed by the shared Rust UniFFI core (`libradio_core.so` for `arm64-v8a` and `x86_64`).

- **Version:** `1.0.2` (versionCode `3`) — rich media notification with live track/source display and **Pause/Resume, Skip, Stop** actions; upgraded main Now Playing bar with **Play/Pause, Stop, Skip, Skip Slot**, elapsed clock, and always-visible **Thumbs Up/Down**; aligned Rust/Kotlin code style and expanded test suites
- **Built from commit:** `8a2e346` (`main`)
- **File:** [`RadioProgram-v1.0.2-debug.apk`](./RadioProgram-v1.0.2-debug.apk) (32 MB, debug-signed for sideloading)
- **SHA-256:** `9471d973935776bebe9be333728146d336ba7917146e35d104d9a74e213bb6e8`

## Install / Update
1. Download `RadioProgram-v1.0.2-debug.apk` directly on your Android device (click the file → **Download raw file**), or install over USB via `adb install -r RadioProgram-v1.0.2-debug.apk`.
2. Allow **Install unknown apps** when prompted (upgrades cleanly over v1.0.1 without losing your saved programs/sources).
