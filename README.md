# Radio Program — Android APK Builds

Standalone native Android app (Kotlin + Jetpack Compose + Media3 + Storage Access Framework) backed by the shared Rust UniFFI core (`libradio_core.so` for `arm64-v8a` and `x86_64`).

- **Version:** `1.0.5` (versionCode `6`) — adds folder Rescan controls (on source cards and in the folder editor), 5-minute automatic SAF folder cache TTL, and immediate splicing of newly discovered files into the active shuffle queue
- **Built from commit:** `c95c1ec` (`main`)
- **File:** [`RadioProgram-v1.0.5-debug.apk`](./RadioProgram-v1.0.5-debug.apk) (32 MB, debug-signed for sideloading)
- **SHA-256:** `0eb3e289e8a1d36154f34dfaa8aefd7a551e5dca9cbafffde4d694cf2a75fce2`

## Install / Update
1. Download `RadioProgram-v1.0.5-debug.apk` directly on your Android device (click the file → **Download raw file**), or install over USB via `adb install -r RadioProgram-v1.0.5-debug.apk`.
2. Allow **Install unknown apps** when prompted (upgrades cleanly over v1.0.4 without losing your saved programs/sources).
