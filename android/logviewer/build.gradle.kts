plugins {
    id("com.android.application")
    id("org.jetbrains.kotlin.android")
}

val releaseSigningReady =
    !System.getenv("DRAWLYBOT_KEYSTORE_PATH").isNullOrBlank() &&
    !System.getenv("DRAWLYBOT_STORE_PASSWORD").isNullOrBlank() &&
    !System.getenv("DRAWLYBOT_KEY_ALIAS").isNullOrBlank() &&
    !System.getenv("DRAWLYBOT_KEY_PASSWORD").isNullOrBlank()

android {
    sourceSets.getByName("main").res.srcDir("../app/src/main/res")
    signingConfigs {
        create("persistentRelease") {
            if (releaseSigningReady) {
                storeFile = file(System.getenv("DRAWLYBOT_KEYSTORE_PATH")!!)
                storePassword = System.getenv("DRAWLYBOT_STORE_PASSWORD")
                keyAlias = System.getenv("DRAWLYBOT_KEY_ALIAS")
                keyPassword = System.getenv("DRAWLYBOT_KEY_PASSWORD")
            }
        }
    }
    buildTypes {
        getByName("release") {
            if (releaseSigningReady) signingConfig = signingConfigs.getByName("persistentRelease")
        }
    }
    namespace = "studio.minereal.drawlybot.logviewer"
    compileSdk = 35
    defaultConfig {
        applicationId = "studio.minereal.drawlybot.logviewer"
        minSdk = 26
        targetSdk = 35
        versionCode = maxOf(1, System.getenv("DRAWLYBOT_VERSION_CODE")?.toIntOrNull() ?: 1)
        versionName = "1.0.0"
    }
    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }
    kotlinOptions { jvmTarget = "17" }
}

dependencies {
    implementation("androidx.core:core-ktx:1.15.0")
    implementation("androidx.activity:activity-ktx:1.10.0")
}
