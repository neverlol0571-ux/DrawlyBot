import org.gradle.api.tasks.Sync
import org.jetbrains.kotlin.gradle.tasks.KotlinCompile


plugins {
    id("com.android.application")
    id("org.jetbrains.kotlin.android")
    id("org.jetbrains.kotlin.plugin.compose")
    id("com.chaquo.python")
}

val releaseSigningReady =
    !System.getenv("DRAWLYBOT_KEYSTORE_PATH").isNullOrBlank() &&
    !System.getenv("DRAWLYBOT_STORE_PASSWORD").isNullOrBlank() &&
    !System.getenv("DRAWLYBOT_KEY_ALIAS").isNullOrBlank() &&
    !System.getenv("DRAWLYBOT_KEY_PASSWORD").isNullOrBlank()

android {
    namespace = "studio.minereal.drawlybot"
    compileSdk = 35
    defaultConfig {
        applicationId = "studio.minereal.drawlybot"
        minSdk = 26
        targetSdk = 35
        versionCode = maxOf(4, System.getenv("DRAWLYBOT_VERSION_CODE")?.toIntOrNull() ?: 4)
        versionName = "0.4.0"
        ndk {
            // Основная архитектура современных Android-телефонов и x86_64 для эмуляторов.
            abiFilters += listOf("arm64-v8a", "x86_64")
        }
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
            if (releaseSigningReady) {
                signingConfig = signingConfigs.getByName("persistentRelease")
            }
        }
    }
    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }
    buildFeatures { compose = true }
}
chaquopy {
    sourceSets {
        getByName("main") {
            srcDir(layout.buildDirectory.dir("generated/chaquopy/python"))
        }
    }
    defaultConfig {
        version = "3.11"
        buildPython("python")
        pip {
            install("pyTelegramBotAPI==4.26.0")
            install("python-dotenv==1.0.1")
        }
    }
}

val syncPythonSources = tasks.register<Sync>("syncPythonSources") {
    from("../../drawlybot")
    into(layout.buildDirectory.dir("generated/chaquopy/python/drawlybot"))
}

tasks.withType<KotlinCompile>().configureEach {
    kotlinOptions.jvmTarget = "17"
}

tasks.configureEach {
    // Не добавляем задачу синхронизации в зависимость от самой себя.
    if (this != syncPythonSources.get() && name.endsWith("PythonSources")) {
        dependsOn(syncPythonSources)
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
