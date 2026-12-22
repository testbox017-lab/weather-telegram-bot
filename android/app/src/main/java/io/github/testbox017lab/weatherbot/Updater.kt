package io.github.testbox017lab.weatherbot

import android.content.Context
import android.content.Intent
import android.provider.Settings
import androidx.core.content.FileProvider
import androidx.core.content.edit
import androidx.core.net.toUri
import okhttp3.Request
import okhttp3.Response
import java.io.File
import java.io.IOException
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
    private const val CHECK_TIMEOUT = 20L
    private const val DOWNLOAD_TIMEOUT = 600L
    private const val DAY_MS = 24 * 60 * 60 * 1000L

    class NotReady : Exception("release assets are not uploaded yet")
    class BadHash : Exception("sha256 mismatch")

    /** Версия последнего выпуска («1.2.3») или null, если выпусков ещё нет. */
    suspend fun latest(): String? = if (BuildConfig.FUNNEL) latestFunnel() else latestApp()

    /** funnel-version.txt из выпуска funnel-latest (переадресация на хранилище GitHub — по GET она работает). */
    private suspend fun latestFunnel(): String? {
        val request = Request.Builder().url("$REPO/releases/download/funnel-latest/funnel-version.txt").build()
        return Http.call(request, CHECK_TIMEOUT) { r ->
            if (r.isSuccessful) r.body.string().trim().takeIf { it.matches(Regex("""\d+\.\d+\.\d+""")) } else null
        }
    }

    private suspend fun latestApp(): String? {
        val request = Request.Builder().url("$REPO/releases/latest").head().build()
        return Http.call(request, CHECK_TIMEOUT, redirects = false) { r ->
            r.header("Location")?.let { Regex("""/tag/app-v(\d+\.\d+\.\d+)$""").find(it) }?.groupValues?.get(1)
        }
    }

    /** Раз в сутки при открытии приложения: номер новой версии для карточки-напоминания или null. В фоне не проверяем. */
    suspend fun dailyCheck(ctx: Context): String? {
        val prefs = ctx.getSharedPreferences("updates", Context.MODE_PRIVATE)
        if (System.currentTimeMillis() - prefs.getLong("checked", 0) in 0 until DAY_MS) return null
        val latest = try {
            latest()
        } catch (_: IOException) {
            return null  // нет связи — проверим при следующем открытии
        }
        prefs.edit { putLong("checked", System.currentTimeMillis()) }
        return latest?.takeIf { isNewer(it, BuildConfig.VERSION_NAME) }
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

    private suspend fun <T> fetch(url: String, timeout: Long, read: (Response) -> T): T =
        Http.call(Request.Builder().url(url).build(), timeout) { r ->
            if (r.code == 404) throw NotReady()          // тег уже есть, а APK ещё собирается
            if (!r.isSuccessful) throw IOException("HTTP ${r.code}")
            read(r)
        }

    /** Скачать APK версии [version] в кэш и проверить sha256. [onProgress] — скачано и всего, байт. */
    suspend fun download(ctx: Context, version: String, onProgress: (Long, Long) -> Unit): File {
        val base = "$REPO/releases/download/$TAG$version/$APK$version.apk"
        val expected = fetch("$base.sha256", CHECK_TIMEOUT) { it.body.string().trim().split(Regex("\\s+")).first().lowercase() }
        val dir = File(ctx.cacheDir, "updates").apply { mkdirs() }
        dir.listFiles()?.forEach { it.delete() }
        val file = File(dir, "$APK$version.apk")
        val digest = MessageDigest.getInstance("SHA-256")
        fetch(base, DOWNLOAD_TIMEOUT) { r ->
            val total = r.body.contentLength()
            var done = 0L
            r.body.byteStream().use { input ->
                file.outputStream().use { out ->
                    val buf = ByteArray(64 * 1024)
                    while (true) {
                        val n = input.read(buf)
                        if (n < 0) break
                        digest.update(buf, 0, n)
                        out.write(buf, 0, n)
                        done += n
                        onProgress(done, total)
                    }
                }
            }
        }
        val actual = digest.digest().joinToString("") { "%02x".format(it) }
        if (actual != expected) {
            file.delete()
            throw BadHash()
        }
        return file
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
