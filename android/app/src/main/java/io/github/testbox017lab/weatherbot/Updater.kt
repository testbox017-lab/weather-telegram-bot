package io.github.testbox017lab.weatherbot

import android.content.Context
import android.content.Intent
import android.provider.Settings
import androidx.core.content.FileProvider
import androidx.core.net.toUri
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import java.io.File
import java.net.HttpURLConnection
import java.net.URL
import java.security.MessageDigest

/**
 * Обновление из GitHub Releases. Номер последнего выпуска берём из переадресации
 * github.com/…/releases/latest → …/tag/app-v1.2.3 (не через api.github.com: там лимит 60 запросов в час).
 * «Погода · Funnel» выпускается отдельно (funnel-vX.Y.Z, не «Latest» — иначе обычное приложение увидело бы
 * чужой тег): её номер — в funnel-version.txt постоянного выпуска funnel-latest.
 * Рядом с APK лежит .sha256 — файл проверяется перед установкой.
 */
object Updater {
    private const val REPO = "https://github.com/testbox017-lab/weather-telegram-bot"
    private val TAG = if (BuildConfig.FUNNEL) "funnel-v" else "app-v"
    private val APK = if (BuildConfig.FUNNEL) "weather-funnel-" else "weather-app-"

    class NotReady : Exception("release assets are not uploaded yet")
    class BadHash : Exception("sha256 mismatch")

    /** Версия последнего выпуска («1.2.3») или null, если выпусков ещё нет. */
    suspend fun latest(): String? = if (BuildConfig.FUNNEL) latestFunnel() else latestApp()

    /** funnel-version.txt из выпуска funnel-latest (переадресация на хранилище GitHub — по GET она работает). */
    private suspend fun latestFunnel(): String? = withContext(Dispatchers.IO) {
        val http = URL("$REPO/releases/download/funnel-latest/funnel-version.txt").openConnection() as HttpURLConnection
        http.connectTimeout = 10_000
        http.readTimeout = 15_000
        try {
            if (http.responseCode != 200) return@withContext null
            http.inputStream.bufferedReader().use { it.readText() }.trim().takeIf { it.matches(Regex("""\d+\.\d+\.\d+""")) }
        } finally {
            http.disconnect()
        }
    }

    private suspend fun latestApp(): String? = withContext(Dispatchers.IO) {
        val http = URL("$REPO/releases/latest").openConnection() as HttpURLConnection
        http.instanceFollowRedirects = false
        http.requestMethod = "HEAD"
        http.connectTimeout = 10_000
        http.readTimeout = 15_000
        try {
            http.responseCode
            val location = http.getHeaderField("Location") ?: return@withContext null
            Regex("""/tag/app-v(\d+\.\d+\.\d+)$""").find(location)?.groupValues?.get(1)
        } finally {
            http.disconnect()
        }
    }

    /** a новее b? Сравниваем только числа «x.y.z» (суффикс -debug не мешает). */
    fun isNewer(a: String, b: String): Boolean {
        fun parts(v: String) = v.substringBefore('-').split('.').map { it.toIntOrNull() ?: 0 }
        val x = parts(a)
        val y = parts(b)
        for (i in 0 until maxOf(x.size, y.size)) {
            val d = x.getOrElse(i) { 0 } - y.getOrElse(i) { 0 }
            if (d != 0) return d > 0
        }
        return false
    }

    private fun fetch(url: String): HttpURLConnection {
        val http = URL(url).openConnection() as HttpURLConnection
        http.connectTimeout = 15_000
        http.readTimeout = 60_000
        if (http.responseCode == 404) {
            http.disconnect()
            throw NotReady()          // тег уже есть, а APK ещё собирается
        }
        return http
    }

    /** Скачать APK версии [version] в кэш и проверить sha256. */
    suspend fun download(ctx: Context, version: String): File = withContext(Dispatchers.IO) {
        val base = "$REPO/releases/download/$TAG$version/$APK$version.apk"
        val expected = fetch("$base.sha256").let { http ->
            try { http.inputStream.bufferedReader().readText().trim().split(Regex("\\s+")).first().lowercase() }
            finally { http.disconnect() }
        }
        val dir = File(ctx.cacheDir, "updates").apply { mkdirs() }
        dir.listFiles()?.forEach { it.delete() }
        val file = File(dir, "$APK$version.apk")
        val digest = MessageDigest.getInstance("SHA-256")
        val http = fetch(base)
        try {
            http.inputStream.use { input ->
                file.outputStream().use { out ->
                    val buf = ByteArray(64 * 1024)
                    while (true) {
                        val n = input.read(buf)
                        if (n < 0) break
                        digest.update(buf, 0, n)
                        out.write(buf, 0, n)
                    }
                }
            }
        } finally {
            http.disconnect()
        }
        val actual = digest.digest().joinToString("") { "%02x".format(it) }
        if (actual != expected) {
            file.delete()
            throw BadHash()
        }
        file
    }

    /** Разрешено ли приложению ставить APK; если нет — открыть настройку и вернуть false. */
    fun ensureCanInstall(ctx: Context): Boolean {
        if (ctx.packageManager.canRequestPackageInstalls()) return true
        ctx.startActivity(
            Intent(Settings.ACTION_MANAGE_UNKNOWN_APP_SOURCES, ("package:" + ctx.packageName).toUri())
                .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
        )
        return false
    }

    fun install(ctx: Context, apk: File) {
        val uri = FileProvider.getUriForFile(ctx, ctx.packageName + ".files", apk)
        ctx.startActivity(
            Intent(Intent.ACTION_VIEW)
                .setDataAndType(uri, "application/vnd.android.package-archive")
                .addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION or Intent.FLAG_ACTIVITY_NEW_TASK)
        )
    }
}
