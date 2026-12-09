# Radio Program — Android APK Builds

Standalone native Android app (Kotlin + Jetpack Compose + Media3 + Storage Access Framework) backed by the shared Rust UniFFI core (`libradio_core.so` for `arm64-v8a` and `x86_64`).

- **Version:** `1.2.0` (versionCode `19`) — adds dedicated Settings screen for global fading and same-source song fading (0–5000 ms) with zero fading on podcasts
- **Built from commit:** `b9ffa6b` (`main`)
- **File:** [`RadioProgram-v1.2.0-debug.apk`](./RadioProgram-v1.2.0-debug.apk) (33 MB, debug-signed for sideloading)
- **Manifest:** [`latest.json`](./latest.json)
- **SHA-256:** `e7e1c6867ba56b2d800203f16a20e0be19e3998836f94d51b7a6b2c02ac2997e`

## Install / Update
1. If you already have v1.0.10+ installed, tap the **Update** icon in the top bar to download and install v1.2.0 directly.
2. Otherwise download `RadioProgram-v1.2.0-debug.apk` directly on your Android device (click the file → **Download raw file**), or install over USB via `adb install -r RadioProgram-v1.2.0-debug.apk`.
