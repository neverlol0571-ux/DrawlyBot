import org.gradle.api.tasks.Sync
import org.jetbrains.kotlin.gradle.tasks.KotlinCompile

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
