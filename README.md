# Radio Program — Android APK Builds

Standalone native Android app (Kotlin + Jetpack Compose + Media3 + Storage Access Framework) backed by the shared Rust UniFFI core (`libradio_core.so` for `arm64-v8a` and `x86_64`).

- **Built from commit:** `566e40d` (`main`)
- **File:** [`RadioProgram-v0.1.0-debug.apk`](./RadioProgram-v0.1.0-debug.apk) (32 MB, debug-signed for sideloading)
- **SHA-256:** `ef2beddd804f3a032b38580f202e8aea11fe053f895b933e136fa0b63bfe7f80`

## Install
1. Download `RadioProgram-v0.1.0-debug.apk` directly on your Android device (click the file → **Raw** / **Download**), or install via `adb install -r RadioProgram-v0.1.0-debug.apk`.
2. Allow **Install unknown apps** when prompted.
3. Open the **Sources** tab, edit **Router-NAS Musik** (or add a **Local Folder** source), and select your local music folder via Android's folder picker.
