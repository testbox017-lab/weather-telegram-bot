package io.github.testbox017lab.weatherbot

import android.app.PendingIntent
import android.appwidget.AppWidgetManager
import android.appwidget.AppWidgetProvider
import android.content.ComponentName
import android.content.Context
import android.content.Intent
import android.widget.RemoteViews
import androidx.core.content.edit
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.launch
import kotlinx.coroutines.withTimeout
import org.json.JSONObject
import java.time.LocalDate
import java.time.OffsetDateTime

/**
 * Виджет погоды на главном экране (RemoteViews). Обновляет его система раз в 30 минут (updatePeriodMillis) —
 * своих фоновых опросов нет, батарея почти не тратится. Ещё обновляется при запуске приложения и кнопкой 🔄.
 * Нет связи — показываем последнюю удачную сводку (с её временем). Нажатие открывает погоду этого места.
 */
class WeatherWidget : AppWidgetProvider() {
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.IO)

    override fun onUpdate(ctx: Context, manager: AppWidgetManager, ids: IntArray) {
        val pending = goAsync()
        scope.launch {
            try {
                refresh(ctx.applicationContext, manager, ids)
            } finally {
                pending.finish()
            }
        }
    }

    companion object {
        private const val PREFS = "widget"
        private const val KEY = "last"

        private fun ids(ctx: Context): IntArray =
            AppWidgetManager.getInstance(ctx).getAppWidgetIds(ComponentName(ctx, WeatherWidget::class.java))

        private fun updateIntent(ctx: Context, ids: IntArray) = Intent(ctx, WeatherWidget::class.java)
            .setAction(AppWidgetManager.ACTION_APPWIDGET_UPDATE)
            .putExtra(AppWidgetManager.EXTRA_APPWIDGET_IDS, ids)

        /** Обновить все виджеты (при запуске приложения и после отключения телефона). */
        fun updateAll(ctx: Context) {
            val ids = ids(ctx)
            if (ids.isNotEmpty()) ctx.sendBroadcast(updateIntent(ctx, ids))
        }

        /** Кнопка 🔄 на виджете: то же обновление, что раз в 30 минут, но сейчас. */
        private fun refreshButton(ctx: Context): PendingIntent = PendingIntent.getBroadcast(
            ctx, 2, updateIntent(ctx, ids(ctx)), PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE,
        )

        private suspend fun refresh(ctx: Context, manager: AppWidgetManager, ids: IntArray) {
            val prefs = ctx.getSharedPreferences(PREFS, Context.MODE_PRIVATE)
            val conn = Store.load(ctx)
            if (conn != null) {  // видно, что нажатие 🔄 сработало
                val loading = RemoteViews(ctx.packageName, R.layout.widget_weather)
                loading.setTextViewText(R.id.widget_updated, ctx.getString(R.string.widget_loading))
                ids.forEach { manager.partiallyUpdateAppWidget(it, loading) }
            }
            val views = if (conn == null) {
                prefs.edit { remove(KEY) }
                message(ctx, ctx.getString(R.string.widget_connect))
            } else {
                try {
                    val raw = withTimeout(20_000) { Api(conn).widgetRaw() }
                    val data = parseWidget(raw)
                    if (Store.load(ctx) != conn) return updateAll(ctx)  // пока грузилось, телефон отключили
                    prefs.edit { putString(KEY, raw.toString()) }
                    render(ctx, data)
                } catch (e: ApiException) {
                    when (e.code) {
                        401 -> {  // телефон отключён в боте — больше не спрашиваем
                            Store.reject(ctx, conn)
                            prefs.edit { remove(KEY) }
                            message(ctx, ctx.getString(R.string.widget_connect))
                        }
                        404 -> message(ctx, ctx.getString(R.string.widget_no_place))
                        else -> cached(ctx, prefs.getString(KEY, null))
                    }
                } catch (e: kotlinx.coroutines.CancellationException) {
                    cached(ctx, prefs.getString(KEY, null))
                } catch (e: Exception) {
                    cached(ctx, prefs.getString(KEY, null))
                }
            }
            ids.forEach { manager.updateAppWidget(it, views) }
        }

        private fun cached(ctx: Context, raw: String?): RemoteViews =
            raw?.let { runCatching { render(ctx, parseWidget(JSONObject(it))) }.getOrNull() }
                ?: message(ctx, ctx.getString(R.string.widget_offline))

        private fun openApp(ctx: Context, place: Place?): PendingIntent {
            val intent = Intent(ctx, MainActivity::class.java)
                .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_CLEAR_TOP)
            if (place != null) {
                intent.putExtra(Push.EXTRA_TITLE, place.name).putExtra(Push.EXTRA_BODY, "")
                    .putExtra(Push.EXTRA_LAT, place.lat).putExtra(Push.EXTRA_LON, place.lon).putExtra(Push.EXTRA_NAME, place.name)
            }
            return PendingIntent.getActivity(ctx, 1, intent, PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE)
        }

        private fun message(ctx: Context, text: String) = RemoteViews(ctx.packageName, R.layout.widget_weather).apply {
            setTextViewText(R.id.widget_emoji, "🌤")
            setTextViewText(R.id.widget_place, ctx.getString(R.string.app_name))
            setTextViewText(R.id.widget_line, text)
            setTextViewText(R.id.widget_updated, "")
            setTextViewText(R.id.widget_temp, "")
            setOnClickPendingIntent(R.id.widget_root, openApp(ctx, null))
            setOnClickPendingIntent(R.id.widget_refresh, refreshButton(ctx))
        }

        private fun render(ctx: Context, w: WidgetData) = RemoteViews(ctx.packageName, R.layout.widget_weather).apply {
            setTextViewText(R.id.widget_emoji, w.emoji)
            setTextViewText(R.id.widget_place, w.place.name)
            setTextViewText(R.id.widget_line, widgetLine(ctx, w))
            setTextViewText(R.id.widget_updated, updatedTime(w.updated)?.let { ctx.getString(R.string.widget_updated, it) }.orEmpty())
            setTextViewText(R.id.widget_temp, w.temp?.let { "$it°" }.orEmpty())
            setOnClickPendingIntent(R.id.widget_root, openApp(ctx, w.place))
            setOnClickPendingIntent(R.id.widget_updated, refreshButton(ctx))
            setOnClickPendingIntent(R.id.widget_refresh, refreshButton(ctx))
        }

        private fun widgetLine(ctx: Context, w: WidgetData): String = buildList {
            if (w.text.isNotBlank()) add(w.text)
            if (w.min != null && w.max != null) add(ctx.getString(R.string.widget_today, w.min, w.max))
            if (w.rain != null && w.rain > 0) add(ctx.getString(R.string.widget_rain, w.rain))
        }.joinToString(", ")

        private fun updatedTime(iso: String): String? = runCatching {
            feedTime(OffsetDateTime.parse(iso).toEpochSecond(), LocalDate.now())  // не сегодня — с датой
        }.getOrNull()
    }
}
