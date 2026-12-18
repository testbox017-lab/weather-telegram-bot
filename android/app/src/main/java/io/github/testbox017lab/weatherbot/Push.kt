package io.github.testbox017lab.weatherbot

import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.app.Notification
import androidx.core.content.edit
import com.google.firebase.FirebaseApp
import com.google.firebase.messaging.FirebaseMessaging
import com.google.firebase.messaging.FirebaseMessagingService
import com.google.firebase.messaging.RemoteMessage
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.launch
import kotlinx.coroutines.suspendCancellableCoroutine
import kotlin.coroutines.resume

/** Сообщение бота, открытое из уведомления. */
data class PushMessage(val title: String, val body: String)

/**
 * Push от бота (push.py): только data {kind, title, body, key, silent}. Уведомление строим сами:
 * канал по виду (каждый можно настроить в Android), ночью — канал без звука, tag = key
 * (новое предупреждение для того же места заменяет старое). Нажатие открывает текст сообщения.
 */
object Push {
    val KINDS = listOf("alert", "sub", "trip", "report", "backup", "action", "test")
    private const val QUIET = "quiet"
    private const val PREFS = "push"
    const val EXTRA_TITLE = "push_title"
    const val EXTRA_BODY = "push_body"

    private fun channelName(kind: String) = when (kind) {
        "alert" -> R.string.channel_alert
        "sub" -> R.string.channel_sub
        "trip" -> R.string.channel_trip
        "report" -> R.string.channel_report
        "backup" -> R.string.channel_backup
        "action" -> R.string.channel_action
        "test" -> R.string.channel_test
        else -> R.string.channel_quiet
    }

    fun createChannels(ctx: Context) {
        val nm = ctx.getSystemService(NotificationManager::class.java)
        val channels = KINDS.map { kind ->
            val importance = if (kind == "backup" || kind == "action") NotificationManager.IMPORTANCE_LOW
            else NotificationManager.IMPORTANCE_HIGH
            NotificationChannel(kind, ctx.getString(channelName(kind)), importance)
        } + NotificationChannel(QUIET, ctx.getString(R.string.channel_quiet), NotificationManager.IMPORTANCE_LOW)
        nm.createNotificationChannels(channels)
    }

    fun onlyAlerts(ctx: Context) = ctx.getSharedPreferences(PREFS, Context.MODE_PRIVATE).getBoolean("only_alerts", false)

    fun setOnlyAlerts(ctx: Context, on: Boolean) =
        ctx.getSharedPreferences(PREFS, Context.MODE_PRIVATE).edit { putBoolean("only_alerts", on) }

    fun show(ctx: Context, data: Map<String, String>) {
        // вид, которого приложение не знает (или без пометки), считаем предупреждением
        val kind = data["kind"]?.takeIf { it in KINDS } ?: "alert"
        if (onlyAlerts(ctx) && kind != "alert" && kind != "test") return
        if (ctx.checkSelfPermission(android.Manifest.permission.POST_NOTIFICATIONS) != PackageManager.PERMISSION_GRANTED) return
        createChannels(ctx)
        val title = data["title"].orEmpty()
        val body = data["body"].orEmpty()
        val key = data["key"] ?: kind
        val channel = if (data["silent"] == "1") QUIET else kind
        val open = Intent(ctx, MainActivity::class.java)
            .addFlags(Intent.FLAG_ACTIVITY_SINGLE_TOP or Intent.FLAG_ACTIVITY_CLEAR_TOP)
            .putExtra(EXTRA_TITLE, title)
            .putExtra(EXTRA_BODY, body)
        val pending = PendingIntent.getActivity(
            ctx, key.hashCode(), open, PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE,
        )
        val n = Notification.Builder(ctx, channel)
            .setSmallIcon(R.drawable.ic_notification)
            .setContentTitle(title)
            .setContentText(body.lineSequence().firstOrNull { it.isNotBlank() }.orEmpty())
            .setStyle(Notification.BigTextStyle().bigText(body))
            .setContentIntent(pending)
            .setAutoCancel(true)
            .setCategory(if (kind == "alert") Notification.CATEGORY_ALARM else Notification.CATEGORY_MESSAGE)
            .build()
        ctx.getSystemService(NotificationManager::class.java).notify(key, 0, n)
    }

    private fun firebaseReady(ctx: Context) = FirebaseApp.getApps(ctx).isNotEmpty()

    /** Сообщить боту FCM-токен этого телефона (при запуске и при смене токена). Без Firebase — ничего. */
    suspend fun register(ctx: Context) {
        val conn = Store.load(ctx) ?: return
        if (!firebaseReady(ctx)) return
        val token = suspendCancellableCoroutine<String?> { cont ->
            FirebaseMessaging.getInstance().token
                .addOnSuccessListener { if (cont.isActive) cont.resume(it) }
                .addOnFailureListener { if (cont.isActive) cont.resume(null) }
        } ?: return
        runCatching { Api(conn).registerPush(token) }
    }

    /** При отключении телефона — попросить бота больше не слать push (если бот доступен). */
    suspend fun unregister(ctx: Context) {
        val conn = Store.load(ctx) ?: return
        runCatching { Api(conn).registerPush(null) }
    }
}

class PushService : FirebaseMessagingService() {
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.IO)

    override fun onMessageReceived(message: RemoteMessage) {
        Push.show(this, message.data)
    }

    override fun onNewToken(token: String) {
        scope.launch { Push.register(applicationContext) }
    }
}
