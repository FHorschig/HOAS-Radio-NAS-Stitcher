# Radio Program — Android APK Builds

Standalone native Android app (Kotlin + Jetpack Compose + Media3 + Storage Access Framework) backed by the shared Rust UniFFI core (`libradio_core.so` for `arm64-v8a` and `x86_64`).

- **Version:** `1.0.15` (versionCode `16`) — makes the Next 30 button icon-only and opens the Upcoming queue when tapping the now-playing card (excluding inner buttons)
- **Built from commit:** `1036e50` (`main`)
- **File:** [`RadioProgram-v1.0.15-debug.apk`](./RadioProgram-v1.0.15-debug.apk) (33 MB, debug-signed for sideloading)
- **Manifest:** [`latest.json`](./latest.json)
- **SHA-256:** `c55f92e4766278cf043a6f3d73f37dd24dbd6b0f9a1160f2a91963907c6fd6cd`

## Install / Update
1. If you already have v1.0.13+ installed (or v1.0.10+), tap the **Update** icon in the top bar to download and install v1.0.15 directly.
2. Otherwise download `RadioProgram-v1.0.15-debug.apk` directly on your Android device (click the file → **Download raw file**), or install over USB via `adb install -r RadioProgram-v1.0.15-debug.apk`.
