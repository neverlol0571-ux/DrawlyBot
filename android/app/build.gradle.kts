plugins {
    id("com.android.application")
    id("org.jetbrains.kotlin.android")
    id("org.jetbrains.kotlin.plugin.compose")
    id("com.chaquo.python")
}
android {
    namespace = "studio.minereal.drawlybot"
    compileSdk = 35
    defaultConfig {
        applicationId = "studio.minereal.drawlybot"
        minSdk = 26
        targetSdk = 35
        versionCode = 1
        versionName = "0.1.0"
        ndk {
            // Основная архитектура современных Android-телефонов и x86_64 для эмуляторов.
            abiFilters += listOf("arm64-v8a", "x86_64")
        }
    }
    buildFeatures { compose = true }
}
chaquopy {
    sourceSets {
        getByName("main") {
            srcDir("../../")
        }
    }
    defaultConfig {
        version = "3.11"
        pip {
            install("pyTelegramBotAPI==4.26.0")
            install("python-dotenv==1.0.1")
        }
    }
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
