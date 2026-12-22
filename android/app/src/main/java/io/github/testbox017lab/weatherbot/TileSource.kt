package io.github.testbox017lab.weatherbot

import android.content.Context

/** Своё для QuickAccess.kt: ярлыки «Погоды» и что показывает плитка — погода того же места, что на виджете. */
object TileSource {
    val icon = R.drawable.ic_notification
    const val screen = "weather"

    fun screens(ctx: Context) = listOf(
        QuickScreen("weather", "🌤", ctx.getString(R.string.tab_weather)),
        QuickScreen("alerts", "🚨", ctx.getString(R.string.tab_alerts)),
        QuickScreen("trips", "🧳", ctx.getString(R.string.tab_trips)),
    )

    /** Метка подключения (не сам токен); null — телефон не подключён. */
    fun account(ctx: Context): String? = Store.load(ctx)?.let { "${it.url} ${it.token.hashCode()}" }

    suspend fun load(ctx: Context): TileInfo {
        val conn = Store.load(ctx) ?: throw IllegalStateException("not linked")
        val w = try {
            parseWidget(Api(conn).widgetRaw())
        } catch (e: ApiException) {
            when (e.code) {
                401 -> Store.reject(ctx, conn)      // телефон отключён в боте
                404 -> return TileInfo(ctx.getString(R.string.tile_no_place), false)
            }
            throw e
        }
        return TileInfo(tileText(w), false)
    }
}

/** «🌧 +3° Київ». */
fun tileText(w: WidgetData): String {
    val t = w.temp?.let { (if (it > 0) "+" else "") + it + "°" }
    return listOfNotNull(w.emoji.ifBlank { null }, t, w.place.name).joinToString(" ")
}
