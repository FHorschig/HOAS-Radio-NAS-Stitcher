# Radio Program — Android APK Builds

Standalone native Android app (Kotlin + Jetpack Compose + Media3 + Storage Access Framework) backed by the shared Rust UniFFI core (`libradio_core.so` for `arm64-v8a` and `x86_64`).

- **Version:** `1.0.4` (versionCode `5`) — fixes periodic stream pauses by probing primary source recovery without interrupting active fallback playback, preserves slot context on slot fallback, uses 120 s retry cadence for empty podcasts, and deduplicates foreground notification updates
- **Built from commit:** `20f6410` (`main`)
- **File:** [`RadioProgram-v1.0.4-debug.apk`](./RadioProgram-v1.0.4-debug.apk) (32 MB, debug-signed for sideloading)
- **SHA-256:** `b8aa299a75733e35143d3ec174d6f4be76f5634b6d58ef9a67ef1768f8a1327e`

## Install / Update
1. Download `RadioProgram-v1.0.4-debug.apk` directly on your Android device (click the file → **Download raw file**), or install over USB via `adb install -r RadioProgram-v1.0.4-debug.apk`.
2. Allow **Install unknown apps** when prompted (upgrades cleanly over v1.0.3 without losing your saved programs/sources).
