# Radio Program — Android APK Builds

Standalone native Android app (Kotlin + Jetpack Compose + Media3 + Storage Access Framework) backed by the shared Rust UniFFI core (`libradio_core.so` for `arm64-v8a` and `x86_64`).

- **Version:** `1.0.8` (versionCode `9`) — adds `WAKE_LOCK` + `ExoPlayer.setWakeMode(C.WAKE_MODE_NETWORK)` so screen-off doesn't pause/cut playback, guards fallback recovery with reachability checks & exponential backoff (30 s → 5 min) so broken primary streams don't interrupt playing songs, adds `switchLock` around EOF/skip, and retries up to 3 local tracks before folder failover
- **Built from commit:** `4652dbc` (`main`)
- **File:** [`RadioProgram-v1.0.8-debug.apk`](./RadioProgram-v1.0.8-debug.apk) (32 MB, debug-signed for sideloading)
- **Manifest:** [`latest.json`](./latest.json)
- **SHA-256:** `fc70b296949072e7fbfe0234a58aaca1616215d4f5145a1d36649041ad9740bb`

## Install / Update
1. If you already have v1.0.7 installed, tap the **Update** icon in the top bar to download and install v1.0.8 directly.
2. Otherwise download `RadioProgram-v1.0.8-debug.apk` directly on your Android device (click the file → **Download raw file**), or install over USB via `adb install -r RadioProgram-v1.0.8-debug.apk`.
