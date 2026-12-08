# Radio Program — Android APK Builds

Standalone native Android app (Kotlin + Jetpack Compose + Media3 + Storage Access Framework) backed by the shared Rust UniFFI core (`libradio_core.so` for `arm64-v8a` and `x86_64`).

- **Version:** `1.0.7` (versionCode `8`) — adds in-app Update button in the top bar that checks `latest.json` on `android-apk`, downloads newer APKs with progress + SHA-256 verification, and launches the Android installer (supports private-repo read-only GitHub PAT or browser fallback)
- **Built from commit:** `01f797f` (`main`)
- **File:** [`RadioProgram-v1.0.7-debug.apk`](./RadioProgram-v1.0.7-debug.apk) (32 MB, debug-signed for sideloading)
- **Manifest:** [`latest.json`](./latest.json)
- **SHA-256:** `c09e352cee9440e0e280988c6a63d28da3be338990f1dfbbc85fa913c2249e0a`

## Install / Update
1. Download `RadioProgram-v1.0.7-debug.apk` directly on your Android device (click the file → **Download raw file**), or install over USB via `adb install -r RadioProgram-v1.0.7-debug.apk`.
2. Allow **Install unknown apps** when prompted (upgrades cleanly over v1.0.6 without losing your saved programs/sources).
3. From v1.0.7 onward, tap the **Update** icon in the top bar to check and install newer releases directly from inside the app.
