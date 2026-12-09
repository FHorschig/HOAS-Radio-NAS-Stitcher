# Radio Program — Android APK Builds

Standalone native Android app (Kotlin + Jetpack Compose + Media3 + Storage Access Framework) backed by the shared Rust UniFFI core (`libradio_core.so` for `arm64-v8a` and `x86_64`).

- **Version:** `1.0.13` (versionCode `14`) — prompts before leaving unsaved views and removes GitHub token/auth from the in-app updater for public downloads
- **Built from commit:** `ecb4d60` (`main`)
- **File:** [`RadioProgram-v1.0.13-debug.apk`](./RadioProgram-v1.0.13-debug.apk) (33 MB, debug-signed for sideloading)
- **Manifest:** [`latest.json`](./latest.json)
- **SHA-256:** `b8251aaa214538cf722072045c4b94d0a7be337e4a42a752f03b2a29026844b0`

## Install / Update
1. If you already have v1.0.10+ installed, tap the **Update** icon in the top bar to download and install v1.0.13 directly (v1.0.13+ checks and downloads without any GitHub token).
2. Otherwise download `RadioProgram-v1.0.13-debug.apk` directly on your Android device (click the file → **Download raw file**), or install over USB via `adb install -r RadioProgram-v1.0.13-debug.apk`.
