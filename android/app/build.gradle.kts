import java.io.File
import java.util.Properties

plugins {
    id("com.android.application")
    id("org.jetbrains.kotlin.android")
    id("org.jetbrains.kotlin.plugin.compose")
}

val hostCoreLibDir: String = layout.projectDirectory
    .dir("../../radio_program/radio_core/target/release")
    .asFile
    .canonicalPath

val localSigningPropsFile = rootProject.file("keystore.properties")
val homeSigningPropsFile = File(
    providers.systemProperty("user.home").get(),
    ".android/radio_program_signing.properties",
)
val localSigningPropsText = providers.fileContents(
    objects.fileProperty().fileValue(localSigningPropsFile),
).asText.orNull
val homeSigningPropsText = if (localSigningPropsText.isNullOrBlank()) {
    providers.fileContents(
        objects.fileProperty().fileValue(homeSigningPropsFile),
    ).asText.orNull
} else {
    null
}
val activeSigningPropsFile = if (!localSigningPropsText.isNullOrBlank()) {
    localSigningPropsFile
} else {
    homeSigningPropsFile
}
val signingPropsText = localSigningPropsText?.takeIf { it.isNotBlank() } ?: homeSigningPropsText
val releaseSigningProps = Properties().apply {
    if (!signingPropsText.isNullOrBlank()) {
        load(signingPropsText.reader())
    }
}
val envStorePath = providers.environmentVariable("ANDROID_KEYSTORE_PATH").orNull
val propStorePath = releaseSigningProps.getProperty("storeFile")
val releaseStorePassword = providers.environmentVariable("ANDROID_KEYSTORE_PASSWORD").orNull
    ?: releaseSigningProps.getProperty("storePassword")
val releaseKeyAlias = providers.environmentVariable("ANDROID_KEY_ALIAS").orNull
    ?: releaseSigningProps.getProperty("keyAlias")
val releaseKeyPassword = providers.environmentVariable("ANDROID_KEY_PASSWORD").orNull
    ?: releaseSigningProps.getProperty("keyPassword")
val releaseStoreFile = when {
    !envStorePath.isNullOrBlank() ->
        File(envStorePath).let { if (it.isAbsolute) it else rootProject.file(envStorePath) }
    !propStorePath.isNullOrBlank() ->
        File(propStorePath).let {
            if (it.isAbsolute) it else File(activeSigningPropsFile.parentFile, propStorePath)
        }
    else -> null
}?.takeIf { it.isFile }
val hasReleaseSigning = releaseStoreFile != null &&
    !releaseStorePassword.isNullOrBlank() &&
    !releaseKeyAlias.isNullOrBlank() &&
    !releaseKeyPassword.isNullOrBlank()

android {
    namespace = "com.friedrichhauser.radio"
    compileSdk = 35

    defaultConfig {
        applicationId = "com.friedrichhauser.radio"
        minSdk = 26
        targetSdk = 35
        versionCode = 34
        versionName = "1.10.2"

        testInstrumentationRunner = "androidx.test.runner.AndroidJUnitRunner"
        ndk {
            abiFilters += listOf("arm64-v8a", "x86_64")
        }
    }

    signingConfigs {
        if (hasReleaseSigning) {
            create("release") {
                storeFile = releaseStoreFile
                storePassword = releaseStorePassword
                keyAlias = releaseKeyAlias
                keyPassword = releaseKeyPassword
                if (releaseStoreFile?.extension.equals("p12", ignoreCase = true)) {
                    storeType = "PKCS12"
                }
            }
        }
    }

    buildTypes {
        debug {
            applicationIdSuffix = ".debug"
            versionNameSuffix = "-debug"
        }
        release {
            isMinifyEnabled = true
            isShrinkResources = true
            signingConfig = if (hasReleaseSigning) {
                signingConfigs.getByName("release")
            } else {
                signingConfigs.getByName("debug")
            }
            proguardFiles(
                getDefaultProguardFile("proguard-android-optimize.txt"),
                "proguard-rules.pro"
            )
        }
    }

    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }
    kotlinOptions {
        jvmTarget = "17"
    }
    buildFeatures {
        compose = true
        buildConfig = true
    }
    packaging {
        resources {
            excludes += "/META-INF/{AL2.0,LGPL2.1}"
        }
    }
    testOptions {
        unitTests.isReturnDefaultValues = true
        unitTests.all {
            it.systemProperty("jna.library.path", hostCoreLibDir)
            it.environment("RADIO_DB_SYNC_OFF", "1")
        }
    }
}

dependencies {
    val composeBom = platform("androidx.compose:compose-bom:2024.10.01")
    implementation(composeBom)
    implementation("androidx.compose.ui:ui")
    implementation("androidx.compose.ui:ui-graphics")
    implementation("androidx.compose.ui:ui-tooling-preview")
    implementation("androidx.compose.material3:material3")
    implementation("androidx.compose.material:material-icons-extended")

    implementation("androidx.core:core-ktx:1.13.1")
    implementation("androidx.lifecycle:lifecycle-runtime-ktx:2.8.6")
    implementation("androidx.lifecycle:lifecycle-runtime-compose:2.8.6")
    implementation("androidx.activity:activity-compose:1.9.3")
    implementation("androidx.documentfile:documentfile:1.0.1")

    // AndroidX Media3 (ExoPlayer + HLS + MediaSessionService)
    val media3Version = "1.4.1"
    implementation("androidx.media3:media3-exoplayer:$media3Version")
    implementation("androidx.media3:media3-exoplayer-hls:$media3Version")
    implementation("androidx.media3:media3-session:$media3Version")
    implementation("androidx.media3:media3-common:$media3Version")

    // HTTP client for RSS feeds and .pls/.m3u radio playlists
    implementation("com.squareup.okhttp3:okhttp:4.12.0")

    // Coroutines
    implementation("org.jetbrains.kotlinx:kotlinx-coroutines-android:1.8.1")

    // UniFFI Kotlin runtime (JNA AAR for Android)
    implementation("net.java.dev.jna:jna:5.14.0@aar")

    // Unit testing (with desktop JNA for calling host libradio_core.so in JVM tests)
    testImplementation("junit:junit:4.13.2")
    testImplementation("net.java.dev.jna:jna:5.14.0")
    testImplementation("org.jetbrains.kotlinx:kotlinx-coroutines-test:1.8.1")

    debugImplementation("androidx.compose.ui:ui-tooling")
}
