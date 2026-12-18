// Версии плагинов. Kotlin встроен в AGP 9 (built-in Kotlin): kotlin-android не применяем,
// а строкой ниже только закрепляем версию Kotlin, с которой совпадает плагин Compose.
plugins {
    id("com.android.application") version "9.5.3" apply false
    id("org.jetbrains.kotlin.android") version "2.4.21" apply false
    id("org.jetbrains.kotlin.plugin.compose") version "2.4.21" apply false
    id("com.google.gms.google-services") version "4.6.0" apply false
}
