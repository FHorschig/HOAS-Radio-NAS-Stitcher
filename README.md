# Radio Program — Android APK Builds

Standalone native Android app (Kotlin + Jetpack Compose + Media3 + Storage Access Framework) backed by the shared Rust UniFFI core (`libradio_core.so` for `arm64-v8a` and `x86_64`).

- **Version:** `1.0.6` (versionCode `7`) — adds `.opus` (plus `.oga`, `.aac`, `.m4b`, `.weba`, `.webm`) audio detection in folder scans and removes SAF empty-MIME filtering so `.opus` files are always indexed and playable
- **Built from commit:** `4186bbd` (`main`)
- **File:** [`RadioProgram-v1.0.6-debug.apk`](./RadioProgram-v1.0.6-debug.apk) (32 MB, debug-signed for sideloading)
- **SHA-256:** `322f7367546df5ff442e1107f89acaa0677c3e088e3a12756f54a60a29a6edd7`

## Install / Update
1. Download `RadioProgram-v1.0.6-debug.apk` directly on your Android device (click the file → **Download raw file**), or install over USB via `adb install -r RadioProgram-v1.0.6-debug.apk`.
2. Allow **Install unknown apps** when prompted (upgrades cleanly over v1.0.5 without losing your saved programs/sources).
