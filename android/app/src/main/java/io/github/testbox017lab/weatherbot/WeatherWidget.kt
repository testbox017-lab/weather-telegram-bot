package io.github.testbox017lab.weatherbot

import android.app.PendingIntent
import android.appwidget.AppWidgetManager
import android.appwidget.AppWidgetProvider
import android.content.Context
import android.content.Intent
import android.widget.RemoteViews
import androidx.core.content.edit
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.coroutineScope
import kotlinx.coroutines.launch
import kotlinx.coroutines.withTimeoutOrNull
import org.json.JSONObject
import java.time.LocalDate
import java.time.OffsetDateTime

/**
 * Виджет погоды на главном экране (RemoteViews). Место у каждого виджета своё (WidgetSource), без настройки —
 * первое из «Моих мест». Обновляет его система раз в 30 минут (updatePeriodMillis) — своих фоновых опросов нет,
 * батарея почти не тратится. Ещё обновляется при запуске приложения, после push и нажатием на строку времени.
 * Нет связи — показываем последнюю удачную сводку с её временем. Нажатие открывает погоду этого места.
 */
class WeatherWidget : AppWidgetProvider() {
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.IO)

    override fun onUpdate(ctx: Context, manager: AppWidgetManager, ids: IntArray) {
        val pending = goAsync()
        scope.launch {
            try {
                refresh(ctx.applicationContext, manager, ids)
            } finally {
                pending?.finish()
            }
        }
    }

    override fun onDeleted(ctx: Context, ids: IntArray) = ids.forEach {
        Widgets.forget(ctx, it)
        store(ctx).edit { remove("last_$it") }
    }

    companion object {
        private const val LOAD_MS = 20_000L     // дольше Android сам остановит обновление виджета
        private const val GAP_MS = 5 * 60_000L  // после push — не чаще: серия сообщений не должна будить связь

        private fun store(ctx: Context) = ctx.getSharedPreferences("widget", Context.MODE_PRIVATE)

        private fun updateIntent(ctx: Context, ids: IntArray) = Intent(ctx, WeatherWidget::class.java)
            .setAction(AppWidgetManager.ACTION_APPWIDGET_UPDATE)
            .putExtra(AppWidgetManager.EXTRA_APPWIDGET_IDS, ids)

        /** Обновить все виджеты (при запуске приложения, после подключения и отключения телефона). */
        fun updateAll(ctx: Context) {
            val ids = Widgets.ids(ctx)
            if (ids.isNotEmpty()) ctx.sendBroadcast(updateIntent(ctx, ids))
        }

        /** Пришёл push: предупреждение обновляет виджет сразу, остальные — не чаще раза в 5 минут. */
        fun afterPush(ctx: Context, kind: String, now: Long = System.currentTimeMillis()) {
            if (refreshAfterPush(kind, store(ctx).getLong("at", 0), now)) updateAll(ctx)
        }

        fun refreshAfterPush(kind: String, last: Long, now: Long) = kind == "alert" || now - last >= GAP_MS || now < last

        /** Строка времени на виджете: то же обновление, что раз в 30 минут, но сейчас. */
        private fun refreshButton(ctx: Context): PendingIntent = PendingIntent.getBroadcast(
            ctx, 2, updateIntent(ctx, Widgets.ids(ctx)), PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE,
        )

        private suspend fun refresh(ctx: Context, manager: AppWidgetManager, ids: IntArray) {
            val conn = Store.load(ctx)
            if (conn == null) {
                store(ctx).edit { clear() }
                return ids.forEach { manager.updateAppWidget(it, message(ctx, R.string.widget_connect)) }
            }
            store(ctx).edit { putLong("at", System.currentTimeMillis()) }
            val loading = RemoteViews(ctx.packageName, R.layout.widget_weather)     // видно, что нажатие сработало
            loading.setTextViewText(R.id.widget_updated, "🔄 " + ctx.getString(R.string.widget_loading))
            ids.forEach { manager.partiallyUpdateAppWidget(it, loading) }
            // виджеты одного места обновляет один запрос; места загружаются сразу все, предел времени общий
            coroutineScope {
                ids.groupBy { Widgets.setup(ctx, it) }.forEach { (setup, same) ->
                    launch { refreshPlace(ctx, manager, conn, setup, same) }
                }
            }
        }

        private suspend fun refreshPlace(ctx: Context, manager: AppWidgetManager, conn: Connection, setup: String, ids: List<Int>) {
            var error = 0
            val raw = try {
                withTimeoutOrNull(LOAD_MS) { Api(conn).widgetRaw(widgetPlace(setup)).also { parseWidget(it) } }   // не разобрался — как сбой
            } catch (e: CancellationException) {
                throw e
            } catch (e: ApiException) {
                error = e.code
                null
            } catch (e: Exception) {
                null
            }
            if (error == 401) Store.reject(ctx, conn)   // телефон отключён в боте — больше не спрашиваем
            if (Store.load(ctx) != conn) return updateAll(ctx)  // отключили, пока грузилось
            // пока грузилось, виджету могли выбрать другое место: его загрузка уже идёт
            ids.filter { Widgets.setup(ctx, it) == setup }.forEach { id ->
                if (raw != null) store(ctx).edit { putString("last_$id", raw.toString()).putString("place_$id", setup) }
                manager.updateAppWidget(id, when {
                    raw != null -> render(ctx, id, parseWidget(raw), fresh = true)
                    error == 404 -> message(ctx, R.string.widget_no_place)
                    else -> cached(ctx, id, setup)
                })
            }
        }

        /** Последняя удачная сводка этого виджета — если место с тех пор не сменили. */
        private fun cached(ctx: Context, id: Int, setup: String): RemoteViews = store(ctx).getString("last_$id", null)
            ?.takeIf { store(ctx).getString("place_$id", "") == setup }
            ?.let { runCatching { render(ctx, id, parseWidget(JSONObject(it)), fresh = false) }.getOrNull() }
            ?: message(ctx, R.string.widget_offline)

        private fun openApp(ctx: Context, id: Int, place: Place?): PendingIntent {
            val intent = Intent(ctx, MainActivity::class.java)
                .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_CLEAR_TOP)
            if (place != null) {
                intent.putExtra(Push.EXTRA_TITLE, place.name).putExtra(Push.EXTRA_BODY, "")
                    .putExtra(Push.EXTRA_LAT, place.lat).putExtra(Push.EXTRA_LON, place.lon).putExtra(Push.EXTRA_NAME, place.name)
            }
            // свой номер у каждого виджета: с общим все открывали бы место последнего
            return PendingIntent.getActivity(ctx, OPEN + id, intent, PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE)
        }

        private const val OPEN = 100_000

        private fun message(ctx: Context, text: Int) = RemoteViews(ctx.packageName, R.layout.widget_weather).apply {
            setTextViewText(R.id.widget_emoji, "🌤")
            setTextViewText(R.id.widget_place, ctx.getString(R.string.app_name))
            setTextViewText(R.id.widget_line, ctx.getString(text))
            for (v in listOf(R.id.widget_temp, R.id.widget_range, R.id.widget_rain)) setTextViewText(v, "")
            setTextViewText(R.id.widget_updated, ctx.getString(R.string.widget_retry))
            setOnClickPendingIntent(R.id.widget_root, openApp(ctx, 0, null))
            setOnClickPendingIntent(R.id.widget_updated, refreshButton(ctx))
        }

        private fun render(ctx: Context, id: Int, w: WidgetData, fresh: Boolean) = RemoteViews(ctx.packageName, R.layout.widget_weather).apply {
            setTextViewText(R.id.widget_emoji, w.emoji)
            setTextViewText(R.id.widget_place, w.place.name)
            setTextViewText(R.id.widget_line, w.text)
            setTextViewText(R.id.widget_temp, w.temp?.let { "$it°" }.orEmpty())
            setTextViewText(R.id.widget_range, if (w.min != null && w.max != null) "${w.min}…${w.max}°" else "")
            setTextViewText(R.id.widget_rain, w.rain?.takeIf { it > 0 }?.let { "☔\n$it%" }.orEmpty())
            setTextViewText(R.id.widget_updated,
                ctx.getString(if (fresh) R.string.widget_updated else R.string.widget_stale, updatedTime(w.updated) ?: "?"))
            setOnClickPendingIntent(R.id.widget_root, openApp(ctx, id, w.place))
            setOnClickPendingIntent(R.id.widget_updated, refreshButton(ctx))
        }

        private fun updatedTime(iso: String): String? = runCatching {
            feedTime(OffsetDateTime.parse(iso).toEpochSecond(), LocalDate.now())  // не сегодня — с датой
        }.getOrNull()
    }
}
