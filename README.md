# Radio Program — Android APK Builds

Standalone native Android app (Kotlin + Jetpack Compose + Media3 + Storage Access Framework) backed by the shared Rust UniFFI core (`libradio_core.so` for `arm64-v8a` and `x86_64`).

- **Version:** `1.0.12` (versionCode `13`) — adds the custom stitched green & blue fabric radio logo as the Android launcher icon (adaptive + legacy) and TopAppBar emblem
- **Built from commit:** `d510c19` (`main`)
- **File:** [`RadioProgram-v1.0.12-debug.apk`](./RadioProgram-v1.0.12-debug.apk) (33 MB, debug-signed for sideloading)
- **Manifest:** [`latest.json`](./latest.json)
- **SHA-256:** `66a18b3267f3a8071b6934f52d695c98d01f87e49a082e0687af5661e59aa2b1`

## Install / Update
1. If you already have v1.0.10+ installed, tap the **Update** icon in the top bar to download and install v1.0.12 directly.
2. Otherwise download `RadioProgram-v1.0.12-debug.apk` directly on your Android device (click the file → **Download raw file**), or install over USB via `adb install -r RadioProgram-v1.0.12-debug.apk`.
