# Radio Program — Android APK Builds

Standalone native Android app (Kotlin + Jetpack Compose + Media3 + Storage Access Framework) backed by the shared Rust UniFFI core (`libradio_core.so` for `arm64-v8a` and `x86_64`).

- **Version:** `1.0.14` (versionCode `15`) — replaces the TopAppBar DE/EN text toggle with a crisp DE/EN vector flag toggle
- **Built from commit:** `a54a200` (`main`)
- **File:** [`RadioProgram-v1.0.14-debug.apk`](./RadioProgram-v1.0.14-debug.apk) (33 MB, debug-signed for sideloading)
- **Manifest:** [`latest.json`](./latest.json)
- **SHA-256:** `d640db06941a8e2cda4e3d4977130cc502e5058036aa24383940a1945abaa461`

## Install / Update
1. If you already have v1.0.13 installed (or v1.0.10+), tap the **Update** icon in the top bar to download and install v1.0.14 directly.
2. Otherwise download `RadioProgram-v1.0.14-debug.apk` directly on your Android device (click the file → **Download raw file**), or install over USB via `adb install -r RadioProgram-v1.0.14-debug.apk`.
