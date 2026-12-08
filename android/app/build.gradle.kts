import java.util.Properties

plugins {
    id("com.android.application")
    id("org.jetbrains.kotlin.android")
    id("org.jetbrains.kotlin.plugin.compose")
}

val localProps = Properties().apply {
    val f = rootProject.file("local.properties")
    if (f.isFile) f.inputStream().use { load(it) }
}
val bakedGithubUpdateToken: String = (
    (project.findProperty("githubUpdateToken") as String?)
        ?: System.getenv("GITHUB_UPDATE_TOKEN")
        ?: localProps.getProperty("github.update.token")
        ?: ""
).trim()
val escapedGithubUpdateToken: String = bakedGithubUpdateToken
    .replace("\\", "\\\\")
    .replace("\"", "\\\"")

android {
    namespace = "com.fhorschig.radioprogram"
    compileSdk = 35

    defaultConfig {
        applicationId = "com.fhorschig.radioprogram"
        minSdk = 26
        targetSdk = 35
        versionCode = 13
        versionName = "1.0.12"

        buildConfigField("String", "GITHUB_UPDATE_TOKEN", "\"$escapedGithubUpdateToken\"")

        testInstrumentationRunner = "androidx.test.runner.AndroidJUnitRunner"
        ndk {
            abiFilters += listOf("arm64-v8a", "x86_64")
        }
    }

    buildTypes {
        release {
            isMinifyEnabled = false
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
            val hostLibDir = rootProject.projectDir
                .resolve("../radio_program/radio_core/target/release")
                .canonicalPath
            it.systemProperty("jna.library.path", hostLibDir)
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
