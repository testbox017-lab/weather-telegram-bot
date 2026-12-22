package io.github.testbox017lab.weatherbot

import android.content.Context
import androidx.core.content.edit

/** Адрес бота и токен телефона. Лежат в личных настройках приложения (бэкап выключен в манифесте). */
object Store {
    private const val FILE = "connection"

    fun load(ctx: Context): Connection? {
        val p = ctx.getSharedPreferences(FILE, Context.MODE_PRIVATE)
        val url = p.getString("url", null)
        val token = p.getString("token", null)
        return if (url.isNullOrBlank() || token.isNullOrBlank()) null else Connection(url, token)
    }

    fun save(ctx: Context, c: Connection) {
        Offline.wipe(ctx.filesDir)
        ctx.getSharedPreferences(FILE, Context.MODE_PRIVATE).edit {
            putString("url", c.url)
            putString("token", c.token)
            remove("rejected")
        }
    }

    /** Бот больше не узнаёт [c] (401): забыть подключение и запомнить причину для экрана подключения.
     *  Настройки приложения остаются. Если телефон уже подключили заново — ничего не делаем. */
    fun reject(ctx: Context, c: Connection) {
        if (load(ctx) != c) return
        Offline.wipe(ctx.filesDir)
        QuickAccess.wipe(ctx)
        ctx.getSharedPreferences(FILE, Context.MODE_PRIVATE).edit { clear(); putBoolean("rejected", true) }
    }

    fun rejected(ctx: Context) = ctx.getSharedPreferences(FILE, Context.MODE_PRIVATE).getBoolean("rejected", false)

    fun clear(ctx: Context) {
        Offline.wipe(ctx.filesDir)
        QuickAccess.wipe(ctx)
        ctx.getSharedPreferences(FILE, Context.MODE_PRIVATE).edit { clear() }
    }
}
