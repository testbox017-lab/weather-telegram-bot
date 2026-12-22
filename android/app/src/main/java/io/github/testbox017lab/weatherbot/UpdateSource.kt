package io.github.testbox017lab.weatherbot

/** Откуда AppUpdate.kt берёт выпуски: $REPO/releases/download/$TAG<версия>/$APK-<версия>.apk (рядом .sha256 и .txt). */
object UpdateSource {
    const val REPO = "https://github.com/testbox017-lab/weather-telegram-bot"
    val TAG: String = if (BuildConfig.FUNNEL) "funnel-v" else "app-v"
    val APK: String = if (BuildConfig.FUNNEL) "weather-funnel" else "weather-app"
}
