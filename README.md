# Radio Program — Android APK Builds

Standalone native Android app (Kotlin + Jetpack Compose + Media3 + Storage Access Framework) backed by the shared Rust UniFFI core (`libradio_core.so` for `arm64-v8a` and `x86_64`).

- **Version:** `1.1.1` (versionCode `18`) — eliminates audio gaps during source/track/slot switches using dual-deck pre-buffered equal-power crossfading and EOF pre-triggering
- **Built from commit:** `0ddd714` (`main`)
- **File:** [`RadioProgram-v1.1.1-debug.apk`](./RadioProgram-v1.1.1-debug.apk) (33 MB, debug-signed for sideloading)
- **Manifest:** [`latest.json`](./latest.json)
- **SHA-256:** `4a1e39f4fe49fc2b85c23e82d63c1cf7bf7452c434a88f878309d8bbe9921318`

## Install / Update
1. If you already have v1.0.10+ installed, tap the **Update** icon in the top bar to download and install v1.1.1 directly.
2. Otherwise download `RadioProgram-v1.1.1-debug.apk` directly on your Android device (click the file → **Download raw file**), or install over USB via `adb install -r RadioProgram-v1.1.1-debug.apk`.
