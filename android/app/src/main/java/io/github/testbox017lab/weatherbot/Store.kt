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
        ctx.getSharedPreferences(FILE, Context.MODE_PRIVATE).edit {
            putString("url", c.url)
            putString("token", c.token)
        }
    }

    fun clear(ctx: Context) {
        ctx.getSharedPreferences(FILE, Context.MODE_PRIVATE).edit { clear() }
    }
}
