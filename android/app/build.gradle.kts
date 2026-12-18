plugins {
    id("com.android.application")
    id("org.jetbrains.kotlin.plugin.compose")
}

// Push через Firebase: google-services.json кладёт CI из секрета GOOGLE_SERVICES_JSON (в git его нет).
// Без файла приложение собирается и работает, только без push.
if (file("google-services.json").exists()) {
    apply(plugin = "com.google.gms.google-services")
}

// Версия приложения: в CI передаётся -PappVersion=1.2.3 (из тега app-v1.2.3), локально — 0.0.1.
val appVersion = (findProperty("appVersion") as String?)?.takeIf { it.matches(Regex("""\d+\.\d+\.\d+""")) } ?: "0.0.1"
val appVersionCode = appVersion.split(".").map { it.toInt() }.let { (a, b, c) -> a * 10000 + b * 100 + c }

android {
    namespace = "io.github.testbox017lab.weatherbot"
    compileSdk {
        version = release(37) { minorApiLevel = 2 }   // Compose 1.13 требует 37.1+
    }

    defaultConfig {
        applicationId = "io.github.testbox017lab.weatherbot"
        minSdk = 33          // самый старый телефон в семье — Android 13
        targetSdk = 37
        versionCode = appVersionCode
        versionName = appVersion
    }

    // Ключ подписи — из секретов GitHub (ANDROID_KEYSTORE_*), в репозитории его нет.
    val ksFile = System.getenv("ANDROID_KEYSTORE_FILE")
    signingConfigs {
        if (ksFile != null) {
            create("release") {
                storeFile = file(ksFile)
                storePassword = System.getenv("ANDROID_KEYSTORE_PASSWORD")
                keyAlias = System.getenv("ANDROID_KEY_ALIAS")
                keyPassword = System.getenv("ANDROID_KEY_PASSWORD")
            }
        }
    }

    buildTypes {
        release {
            isMinifyEnabled = true
            isShrinkResources = true
            proguardFiles(getDefaultProguardFile("proguard-android-optimize.txt"), "proguard-rules.pro")
            if (ksFile != null) signingConfig = signingConfigs.getByName("release")
        }
        debug {
            applicationIdSuffix = ".debug"
            versionNameSuffix = "-debug"
        }
    }

    buildFeatures {
        compose = true
        buildConfig = true
    }

    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }

    lint {
        abortOnError = true
        checkReleaseBuilds = false
        error += "NewApi"   // всё новее Android 13 — только с проверкой версии
    }
}

dependencies {
    val composeBom = platform("androidx.compose:compose-bom:2026.12.00")
    implementation(composeBom)
    implementation("androidx.compose.material3:material3")
    implementation("androidx.compose.ui:ui")
    implementation("androidx.compose.material:material-icons-core")
    implementation("androidx.activity:activity-compose:1.13.0")
    implementation("androidx.lifecycle:lifecycle-viewmodel-compose:2.11.1")
    implementation("androidx.lifecycle:lifecycle-runtime-compose:2.11.1")
    implementation("androidx.core:core-ktx:1.20.0")
    implementation("com.journeyapps:zxing-android-embedded:4.3.0")
    implementation(platform("com.google.firebase:firebase-bom:35.3.0"))
    implementation("com.google.firebase:firebase-messaging")

    testImplementation("junit:junit:4.13.2")
    testImplementation("org.json:json:20261213")   // настоящий org.json вместо заглушки android.jar
}
