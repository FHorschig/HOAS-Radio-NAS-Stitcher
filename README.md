# Radio Program — Android APK Builds

Standalone native Android app (Kotlin + Jetpack Compose + Media3 + Storage Access Framework) backed by the shared Rust UniFFI core (`libradio_core.so` for `arm64-v8a` and `x86_64`).

- **Version:** `1.0.9` (versionCode `10`) — adds portable JSON export & import for programs and sources (all programs or single program), deduplicating sources by normalized URL/path and skipping device-local folders
- **Built from commit:** `60cf9cf` (`main`)
- **File:** [`RadioProgram-v1.0.9-debug.apk`](./RadioProgram-v1.0.9-debug.apk) (32 MB, debug-signed for sideloading)
- **Manifest:** [`latest.json`](./latest.json)
- **SHA-256:** `38c34fe19fb9fc034be8cd731dfa93dd2f5451e9d5470471a3861a9a45deede4`

## Install / Update
1. If you already have v1.0.7+ installed, tap the **Update** icon in the top bar to download and install v1.0.9 directly.
2. Otherwise download `RadioProgram-v1.0.9-debug.apk` directly on your Android device (click the file → **Download raw file**), or install over USB via `adb install -r RadioProgram-v1.0.9-debug.apk`.
