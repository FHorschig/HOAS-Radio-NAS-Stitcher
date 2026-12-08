# Keep JNA and UniFFI generated bindings for release builds
-keep class com.sun.jna.** { *; }
-keep class * implements com.sun.jna.** { *; }
-keep class uniffi.radio_core.** { *; }
