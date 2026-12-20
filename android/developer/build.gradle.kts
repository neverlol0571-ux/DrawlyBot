plugins {
    id("com.android.application")
    id("org.jetbrains.kotlin.android")
    id("org.jetbrains.kotlin.plugin.compose")
}
val releaseSigningReady =
    !System.getenv("DRAWLYBOT_KEYSTORE_PATH").isNullOrBlank() &&
    !System.getenv("DRAWLYBOT_STORE_PASSWORD").isNullOrBlank() &&
    !System.getenv("DRAWLYBOT_KEY_ALIAS").isNullOrBlank() &&
    !System.getenv("DRAWLYBOT_KEY_PASSWORD").isNullOrBlank()
android {
    // Reuse the primary app's exact icon asset so all companion apps share the brand.
    sourceSets.getByName("main").res.srcDir("../app/src/main/res")
    namespace = "studio.minereal.drawlybot.developer"
    compileSdk = 35
    defaultConfig {
        applicationId = "studio.minereal.drawlybot.developer"
        minSdk = 26
        targetSdk = 35
        versionCode = maxOf(1, System.getenv("DRAWLYBOT_VERSION_CODE")?.toIntOrNull() ?: 1)
        versionName = "0.1.0"
    }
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
            isMinifyEnabled = false
            if (releaseSigningReady) signingConfig = signingConfigs.getByName("persistentRelease")
        }
    }
    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }
    buildFeatures { compose = true }
    kotlinOptions { jvmTarget = "17" }
}
dependencies {
    implementation(platform("androidx.compose:compose-bom:2024.12.01"))
    implementation("androidx.activity:activity-compose:1.10.0")
    implementation("androidx.compose.ui:ui")
    implementation("androidx.compose.ui:ui-tooling-preview")
    implementation("androidx.compose.material3:material3")
    implementation("androidx.core:core-ktx:1.15.0")
    implementation("androidx.security:security-crypto:1.1.0-alpha06")
    debugImplementation("androidx.compose.ui:ui-tooling")
}
