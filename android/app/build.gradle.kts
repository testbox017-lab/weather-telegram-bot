plugins {
    id("com.android.application")
    id("org.jetbrains.kotlin.plugin.compose")
}

import com.android.build.api.variant.BuildConfigField
import groovy.json.JsonSlurper

// Push через Firebase: google-services.json кладёт CI из секрета GOOGLE_SERVICES_JSON (в git его нет).
// Плагин google-services не подключаем: он роняет сборку, если в файле нет клиента для пакета (а у нас их
// четыре: обычное, .funnel и их .debug). Ключи Firebase для своего пакета каждая сборка берёт сама
// (BuildConfig.FB_*), приложение запускает Firebase вручную (App.kt). Нет клиента — эта сборка без push.
val firebaseClients: Map<String, Map<String, String>> = file("google-services.json").takeIf { it.exists() }?.let { f ->
    @Suppress("UNCHECKED_CAST")
    val root = JsonSlurper().parse(f) as Map<String, Any?>
    val project = root["project_info"] as Map<String, Any?>
    (root["client"] as List<Map<String, Any?>>).associate { c ->
        val info = c["client_info"] as Map<String, Any?>
        val pkg = (info["android_client_info"] as Map<String, Any?>)["package_name"] as String
        val key = ((c["api_key"] as List<Map<String, Any?>>?)?.firstOrNull()?.get("current_key") as String?).orEmpty()
        pkg to mapOf(
            "FB_APP_ID" to info["mobilesdk_app_id"] as String,
            "FB_API_KEY" to key,
            "FB_PROJECT_ID" to project["project_id"] as String,
            "FB_SENDER_ID" to project["project_number"] as String,
        )
    }
} ?: emptyMap()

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

    // Две сборки одного кода: обычная (через Tailscale на телефоне) и «Погода · Funnel» (без Tailscale, через
    // публичный https-адрес Tailscale Funnel). Разные пакеты — ставятся рядом и не мешают друг другу;
    // у Funnel своё имя, цвет значка (src/funnel/res) и свои выпуски funnel-vX.Y.Z.
    flavorDimensions += "access"
    productFlavors {
        create("tailnet") {
            dimension = "access"
            isDefault = true
            buildConfigField("boolean", "FUNNEL", "false")
        }
        create("funnel") {
            dimension = "access"
            applicationIdSuffix = ".funnel"
            buildConfigField("boolean", "FUNNEL", "true")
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

    testOptions { unitTests.isReturnDefaultValues = true }   // OkHttp пишет в android.util.Log

    lint {
        abortOnError = true
        checkReleaseBuilds = false
        error += "NewApi"   // всё новее Android 13 — только с проверкой версии
    }
}

androidComponents {
    onVariants { variant ->
        val pkg = "io.github.testbox017lab.weatherbot" +
            (if (variant.flavorName == "funnel") ".funnel" else "") +
            (if (variant.buildType == "debug") ".debug" else "")
        val fb = firebaseClients[pkg].orEmpty()
        if (firebaseClients.isNotEmpty() && fb.isEmpty()) {
            logger.warn("google-services.json: нет клиента для $pkg — сборка ${variant.name} без push")
        }
        for (name in listOf("FB_APP_ID", "FB_API_KEY", "FB_PROJECT_ID", "FB_SENDER_ID")) {
            variant.buildConfigFields?.put(name, BuildConfigField("String", "\"${fb[name].orEmpty()}\"", null))
        }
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
    implementation("com.squareup.okhttp3:okhttp:5.5.1")   // сеть: отмена запросов и срок на каждый
    implementation("com.journeyapps:zxing-android-embedded:4.3.0")
    implementation("com.google.zxing:core:3.4.1")   // «QR из фото»; та же версия, что тянет zxing-embedded
    implementation(platform("com.google.firebase:firebase-bom:35.3.0"))
    implementation("com.google.firebase:firebase-messaging")

    testImplementation("junit:junit:4.13.2")
    testImplementation("com.squareup.okhttp3:mockwebserver3:5.5.1")
    testImplementation("org.json:json:20261213")   // настоящий org.json вместо заглушки android.jar
}
