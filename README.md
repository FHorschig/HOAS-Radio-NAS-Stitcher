# Radio Program — Android APK Builds

Standalone native Android app (Kotlin + Jetpack Compose + Media3 + Storage Access Framework) backed by the shared Rust UniFFI core (`libradio_core.so` for `arm64-v8a` and `x86_64`).

- **Version:** `1.1.0` (versionCode `17`) — adds Sources vs. Content distinction (timed Radio windows, Podcast episode/filter subsets, searchable/sortable/collapsible Music playlist trees, JSON v2 export/import)
- **Built from commit:** `0086fbc` (`main`)
- **File:** [`RadioProgram-v1.1.0-debug.apk`](./RadioProgram-v1.1.0-debug.apk) (33 MB, debug-signed for sideloading)
- **Manifest:** [`latest.json`](./latest.json)
- **SHA-256:** `8bc19b07176f12fc7c6979b5da19a774a158f9ab01c0b8a79d3305e12d6ddef6`

## Install / Update
1. If you already have v1.0.10+ installed, tap the **Update** icon in the top bar to download and install v1.1.0 directly.
2. Otherwise download `RadioProgram-v1.1.0-debug.apk` directly on your Android device (click the file → **Download raw file**), or install over USB via `adb install -r RadioProgram-v1.1.0-debug.apk`.
