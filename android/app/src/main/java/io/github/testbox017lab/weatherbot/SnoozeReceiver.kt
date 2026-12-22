package io.github.testbox017lab.weatherbot

import android.app.AlarmManager
import android.app.PendingIntent
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.os.Bundle

/**
 * «Отложить на час» в уведомлении о предупреждении: уведомление убирается, через час появляется снова.
 * Будильник неточный (AlarmManager.set, без разрешения на точные), телефон ради него не будится —
 * напоминание придёт, когда телефон проснётся, чуть позже часа. Перезагрузка телефона напоминание отменяет.
 */
class SnoozeReceiver : BroadcastReceiver() {
    override fun onReceive(ctx: Context, intent: Intent) {
        val data = intent.getBundleExtra(EXTRA_DATA)?.let { b -> b.keySet().associateWith { b.getString(it).orEmpty() } }
            ?: return
        val key = data["key"] ?: "alert"
        when (intent.action) {
            ACTION_SNOOZE -> {
                Push.cancel(ctx, key)
                val am = ctx.getSystemService(AlarmManager::class.java)
                am.set(AlarmManager.RTC, System.currentTimeMillis() + SNOOZE_MS, pending(ctx, ACTION_REPEAT, data, key))
            }
            // пока ждали, пришло более новое предупреждение для того же места — старое не показываем (Push.show)
            ACTION_REPEAT -> Push.show(ctx, data)
        }
    }

    companion object {
        private const val ACTION_SNOOZE = "io.github.testbox017lab.weatherbot.SNOOZE"
        private const val ACTION_REPEAT = "io.github.testbox017lab.weatherbot.SNOOZE_REPEAT"
        private const val EXTRA_DATA = "data"
        const val SNOOZE_MS = 60 * 60 * 1000L

        /** PendingIntent для кнопки «Отложить на час». */
        fun snooze(ctx: Context, data: Map<String, String>, key: String) = pending(ctx, ACTION_SNOOZE, data, key)

        private fun pending(ctx: Context, action: String, data: Map<String, String>, key: String): PendingIntent {
            val bundle = Bundle().apply { data.forEach { (k, v) -> putString(k, v) } }
            val intent = Intent(ctx, SnoozeReceiver::class.java).setAction(action).putExtra(EXTRA_DATA, bundle)
            // requestCode по ключу: у каждого места своё «отложить», повторное нажатие переносит напоминание
            return PendingIntent.getBroadcast(
                ctx, (action + key).hashCode(), intent, PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE,
            )
        }
    }
}
