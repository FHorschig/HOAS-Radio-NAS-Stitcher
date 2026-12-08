# Radio Program — Android APK Builds

Standalone native Android app (Kotlin + Jetpack Compose + Media3 + Storage Access Framework) backed by the shared Rust UniFFI core (`libradio_core.so` for `arm64-v8a` and `x86_64`).

- **Version:** `1.0.3` (versionCode `4`) — persists podcast episode playback progress in SQLite and automatically resumes mid-episode unless completed or explicitly skipped
- **Built from commit:** `b2c7a0a` (`main`)
- **File:** [`RadioProgram-v1.0.3-debug.apk`](./RadioProgram-v1.0.3-debug.apk) (32 MB, debug-signed for sideloading)
- **SHA-256:** `48f09a14472c4f77015857512d9c2e8a27c062ae39b649d94d48eb837bda8668`

## Install / Update
1. Download `RadioProgram-v1.0.3-debug.apk` directly on your Android device (click the file → **Download raw file**), or install over USB via `adb install -r RadioProgram-v1.0.3-debug.apk`.
2. Allow **Install unknown apps** when prompted (upgrades cleanly over v1.0.2 without losing your saved programs/sources).
