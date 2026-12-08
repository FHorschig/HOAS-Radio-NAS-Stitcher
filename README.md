# Radio Program — Android APK Builds

Standalone native Android app (Kotlin + Jetpack Compose + Media3 + Storage Access Framework) backed by the shared Rust UniFFI core (`libradio_core.so` for `arm64-v8a` and `x86_64`).

- **Version:** `1.0.11` (versionCode `12`) — redesigns default/fallback and slot source selection with searchable source picking and drag-and-drop priority reordering (topmost = Default, entries below = cascading Fallback chain)
- **Built from commit:** `1bf42e3` (`main`)
- **File:** [`RadioProgram-v1.0.11-debug.apk`](./RadioProgram-v1.0.11-debug.apk) (32 MB, debug-signed for sideloading)
- **Manifest:** [`latest.json`](./latest.json)
- **SHA-256:** `d5f1fbc8f6d8123acce38da3cd9deb760ee2fe305cea772306f41688ddbb2331`

## Install / Update
1. If you already have v1.0.10+ installed (or v1.0.7+ with a valid token), tap the **Update** icon in the top bar to download and install v1.0.11 directly.
2. Otherwise download `RadioProgram-v1.0.11-debug.apk` directly on your Android device (click the file → **Download raw file**), or install over USB via `adb install -r RadioProgram-v1.0.11-debug.apk`.
