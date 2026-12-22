package io.github.testbox017lab.weatherbot

import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import androidx.core.app.NotificationCompat
import androidx.core.content.edit
import com.google.firebase.FirebaseApp
import com.google.firebase.messaging.FirebaseMessaging
import com.google.firebase.messaging.FirebaseMessagingService
import com.google.firebase.messaging.RemoteMessage
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import kotlinx.coroutines.suspendCancellableCoroutine
import kotlin.coroutines.resume

/** Показывать ли push: общий выключатель и вид (пробный /app test приходит при любом выборе видов). */
fun shouldShow(enabled: Boolean, kindOn: Boolean, kind: String) = enabled && (kindOn || kind == "test")

/** Сообщение бота, открытое из уведомления; [place] — открыть погоду там вместо текста. */
data class PushMessage(val title: String, val body: String, val place: Place? = null)

/** Место из push (lat, lon, name от push.py) или null, если его нет или оно испорчено. */
fun pushPlace(data: Map<String, String?>): Place? {
    val lat = data["lat"]?.toDoubleOrNull() ?: return null
    val lon = data["lon"]?.toDoubleOrNull() ?: return null
    if (lat !in -90.0..90.0 || lon !in -180.0..180.0) return null
    return Place(data["name"].orEmpty(), lat, lon)
}

/** Пришло позже более нового с тем же ключом (или отложенное уже устарело)? [last] — время последнего показанного. */
fun isOutdated(sent: Long, last: Long) = sent in 1 until last

/**
 * Push от бота (push.py): только data {kind, title, body, key, silent, id, lat?, lon?, name?}. Уведомление строим
 * сами: канал по виду (каждый можно настроить в Android), ночью — без звука (setSilent), группа по виду, tag = key
 * (новое предупреждение для того же места заменяет старое). Нажатие открывает свой экран: есть место —
 * погоду там (предупреждение, рассылка, итоги недели), нет — текст сообщения во вкладке «Сообщения».
 */
object Push {
    val KINDS = listOf("alert", "sub", "trip", "report", "backup", "action", "test")
    private const val OLD_QUIET = "quiet"  // до 1.0.8 ночные шли в отдельный канал
    private const val PREFS = "push"
    private const val SUMMARY_ID = 1
    private const val SHOWN_MAX = 200
    const val EXTRA_TITLE = "push_title"
    const val EXTRA_BODY = "push_body"
    const val EXTRA_LAT = "push_lat"
    const val EXTRA_LON = "push_lon"
    const val EXTRA_NAME = "push_name"

    /** Значок вида в списке переключателей (в названии канала Android его нет). */
    fun icon(kind: String) = when (kind) {
        "sub" -> "📬"
        "trip" -> "🧳"
        "report" -> "📋"
        "backup" -> "💾"
        "action" -> "🧰"
        else -> "🚨"
    }

    fun channelName(kind: String) = when (kind) {
        "alert" -> R.string.channel_alert
        "sub" -> R.string.channel_sub
        "trip" -> R.string.channel_trip
        "report" -> R.string.channel_report
        "backup" -> R.string.channel_backup
        "action" -> R.string.channel_action
        "test" -> R.string.channel_test
        else -> R.string.channel_alert
    }

    fun createChannels(ctx: Context) {
        val nm = ctx.getSystemService(NotificationManager::class.java)
        val channels = KINDS.map { kind ->
            val importance = if (kind == "backup" || kind == "action") NotificationManager.IMPORTANCE_LOW
            else NotificationManager.IMPORTANCE_HIGH
            NotificationChannel(kind, ctx.getString(channelName(kind)), importance)
        }
        nm.createNotificationChannels(channels)
        nm.deleteNotificationChannel(OLD_QUIET)
    }

    private fun prefs(ctx: Context) = ctx.getSharedPreferences(PREFS, Context.MODE_PRIVATE)

    /** Общий выключатель: выключено — бот вообще не шлёт push на этот телефон (токен у бота убирается). */
    fun enabled(ctx: Context) = prefs(ctx).getBoolean("enabled", true)

    /** Вид включён? Раньше был переключатель «только предупреждения» — он задаёт начальные значения. */
    fun kindEnabled(ctx: Context, kind: String): Boolean {
        val p = prefs(ctx)
        val legacy = p.getBoolean("only_alerts", false) && kind != "alert" && kind != "test"
        return p.getBoolean("kind_$kind", !legacy)
    }

    fun setKindEnabled(ctx: Context, kind: String, on: Boolean) = prefs(ctx).edit { putBoolean("kind_$kind", on) }

    /** Общий выбор на телефоне; боту о нём сообщает [register] (не дошло — [retry] при открытии). */
    fun setEnabled(ctx: Context, on: Boolean) = prefs(ctx).edit {
        putBoolean("enabled", on)
        putBoolean("unsent", true)
    }

    fun show(ctx: Context, data: Map<String, String>) {
        // вид, которого приложение не знает (или без пометки), считаем предупреждением
        val kind = data["kind"]?.takeIf { it in KINDS } ?: "alert"
        if (!shouldShow(enabled(ctx), kindEnabled(ctx, kind), kind)) return
        if (Store.load(ctx) == null) return  // телефон отключён — старые push не показываем
        if (ctx.checkSelfPermission(android.Manifest.permission.POST_NOTIFICATIONS) != PackageManager.PERMISSION_GRANTED) return
        val key = data["key"] ?: kind
        if (!isNewest(ctx, key, data["sent"]?.toLongOrNull() ?: 0)) return
        createChannels(ctx)
        val title = data["title"].orEmpty()
        val body = data["body"].orEmpty()
        val open = Intent(ctx, MainActivity::class.java)
            .addFlags(Intent.FLAG_ACTIVITY_SINGLE_TOP or Intent.FLAG_ACTIVITY_CLEAR_TOP)
            .putExtra(EXTRA_TITLE, title)
            .putExtra(EXTRA_BODY, body)
        pushPlace(data)?.let { p ->
            open.putExtra(EXTRA_LAT, p.lat).putExtra(EXTRA_LON, p.lon).putExtra(EXTRA_NAME, p.name)
        }
        val pending = PendingIntent.getActivity(
            ctx, key.hashCode(), open, PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE,
        )
        val n = NotificationCompat.Builder(ctx, kind)
            .setSmallIcon(R.drawable.ic_notification)
            .setContentTitle(title)
            .setContentText(body.lineSequence().firstOrNull { it.isNotBlank() }.orEmpty())
            .setStyle(NotificationCompat.BigTextStyle().bigText(body))
            .setContentIntent(pending)
            .setAutoCancel(true)
            .setSilent(data["silent"] == "1")
            .setGroup(kind)
            .setCategory(if (kind == "alert") NotificationCompat.CATEGORY_ALARM else NotificationCompat.CATEGORY_MESSAGE)
        if (kind == "alert") {
            // «Погода» — сразу сводка для места предупреждения; «Отложить на час» — убрать и напомнить через час.
            pushPlace(data)?.let {
                n.addAction(R.drawable.ic_notification, ctx.getString(R.string.action_weather), pending)
            }
            // на заблокированном экране «Отложить» — только после разблокировки: чужой не спрячет предупреждение
            n.addAction(
                NotificationCompat.Action.Builder(
                    R.drawable.ic_notification, ctx.getString(R.string.action_snooze), SnoozeReceiver.snooze(ctx, data, key),
                ).setAuthenticationRequired(true).build(),
            )
        }
        ctx.getSystemService(NotificationManager::class.java).notify(key, 0, n.build())
        summary(ctx, kind, key)
    }

    /** Несколько уведомлений одного вида — под общей сводкой (без звука: звучит само уведомление). */
    private fun summary(ctx: Context, kind: String, key: String) {
        val nm = ctx.getSystemService(NotificationManager::class.java)
        val others = nm.activeNotifications.count { it.id == 0 && it.notification.group == kind && it.tag != key }
        if (others == 0) return
        val open = PendingIntent.getActivity(
            ctx, 0, Intent(ctx, MainActivity::class.java).addFlags(Intent.FLAG_ACTIVITY_SINGLE_TOP or Intent.FLAG_ACTIVITY_CLEAR_TOP),
            PendingIntent.FLAG_IMMUTABLE,
        )
        nm.notify(
            "group:$kind", SUMMARY_ID,
            NotificationCompat.Builder(ctx, kind)
                .setSmallIcon(R.drawable.ic_notification)
                .setContentTitle(ctx.getString(channelName(kind)))
                .setContentText(ctx.getString(R.string.notifications_count, others + 1))
                .setContentIntent(open)
                .setGroup(kind)
                .setGroupSummary(true)
                .setSilent(true)
                .setAutoCancel(true)
                .build(),
        )
    }

    /** Не старше последнего показанного с тем же ключом? Заодно запоминает время (не больше [SHOWN_MAX] ключей). */
    private fun isNewest(ctx: Context, key: String, sent: Long): Boolean {
        val p = ctx.getSharedPreferences("shown", Context.MODE_PRIVATE)
        if (isOutdated(sent, p.getLong(key, 0))) return false
        if (sent > 0) p.edit {
            if (p.all.size >= SHOWN_MAX) p.all.entries.sortedBy { it.value as Long }.take(SHOWN_MAX / 2).forEach { remove(it.key) }
            putLong(key, sent)
        }
        return true
    }

    /** Убрать уведомление (кнопка «Отложить»). */
    fun cancel(ctx: Context, key: String) {
        ctx.getSystemService(NotificationManager::class.java).cancel(key, 0)
    }

    private fun firebaseReady(ctx: Context) = FirebaseApp.getApps(ctx).isNotEmpty()

    /** Сообщить боту FCM-токен этого телефона (при запуске и при смене токена). Без Firebase — ничего.
     *  Push выключены — наоборот, просим бота не слать (null). Не дошло (нет связи) — помечаем и досылаем
     *  при открытии приложения ([retry]). */
    suspend fun register(ctx: Context) {
        val conn = Store.load(ctx) ?: return
        val on = enabled(ctx)
        if (on && !firebaseReady(ctx)) return
        prefs(ctx).edit { putBoolean("unsent", true) }
        val token = if (!on) null else suspendCancellableCoroutine<String?> { cont ->
            FirebaseMessaging.getInstance().token
                .addOnSuccessListener { if (cont.isActive) cont.resume(it) }
                .addOnFailureListener { if (cont.isActive) cont.resume(null) }
        } ?: return
        try {
            Api(conn).registerPush(token)
            prefs(ctx).edit { putBoolean("unsent", false) }
        } catch (e: CancellationException) {
            throw e
        } catch (e: Exception) {
            if (e is ApiException && e.code == 401) Store.reject(ctx, conn)
        }
    }

    /** Дослать токен (или отказ от push), если в прошлый раз бот был недоступен. */
    suspend fun retry(ctx: Context) {
        if (prefs(ctx).getBoolean("unsent", false)) register(ctx)
    }

    /** При отключении телефона: удалить FCM-токен — даже если бот сейчас недоступен, следующий push на этот
     *  токен FCM отклонит (UNREGISTERED), и бот сам его забудет. */
    suspend fun forget(ctx: Context) {
        if (!firebaseReady(ctx)) return
        suspendCancellableCoroutine<Unit> { cont ->
            FirebaseMessaging.getInstance().deleteToken()
                .addOnCompleteListener { if (cont.isActive) cont.resume(Unit) }
        }
    }
}

class PushService : FirebaseMessagingService() {
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.IO)

    override fun onMessageReceived(message: RemoteMessage) {
        PushProbe.arrived(this, message.data["probe"])
        Push.show(this, message.data)
        Live.pushed()
    }

    override fun onNewToken(token: String) {
        scope.launch {
            Push.register(applicationContext)
            delay(20_000)
            Push.retry(applicationContext)  // связь могла пропасть на минуту; дальше — при открытии приложения
        }
    }
}
