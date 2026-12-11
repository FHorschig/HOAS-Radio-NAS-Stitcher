# Keep JNA and UniFFI generated bindings for release builds
-keepattributes RuntimeVisibleAnnotations,InnerClasses,EnclosingMethod,Signature
-keep class com.sun.jna.** { *; }
-keep class * implements com.sun.jna.** { *; }
-keep class * extends com.sun.jna.Structure { *; }
-keep class uniffi.radio_core.** { *; }
-dontwarn com.sun.jna.**
-dontwarn java.awt.**
