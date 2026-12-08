# Radio Program — Android APK Builds

Standalone native Android app (Kotlin + Jetpack Compose + Media3 + Storage Access Framework) backed by the shared Rust UniFFI core (`libradio_core.so` for `arm64-v8a` and `x86_64`).

- **Version:** `1.0.10` (versionCode `11`) — bakes in the read-only GitHub updater token at build time (`BuildConfig.GITHUB_UPDATE_TOKEN`) so in-app updates work without manual token entry
- **Built from commit:** `4d59b4a` (`main`)
- **File:** [`RadioProgram-v1.0.10-debug.apk`](./RadioProgram-v1.0.10-debug.apk) (32 MB, debug-signed for sideloading)
- **Manifest:** [`latest.json`](./latest.json)
- **SHA-256:** `d5e702a74ae17c4c3f7790908a9690e98a4921870adb23234ab007a8c11fceab`

## Install / Update
1. If you already have v1.0.7+ installed with a valid token, tap the **Update** icon in the top bar to download and install v1.0.10 directly. From v1.0.10 onward, updates work automatically without entering a token.
2. Otherwise download `RadioProgram-v1.0.10-debug.apk` directly on your Android device (click the file → **Download raw file**), or install over USB via `adb install -r RadioProgram-v1.0.10-debug.apk`.
