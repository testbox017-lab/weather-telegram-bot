package io.github.testbox017lab.weatherbot

import android.content.Intent
import android.content.res.Configuration
import android.os.Bundle
import android.widget.Toast
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import androidx.compose.foundation.isSystemInDarkTheme
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.dynamicDarkColorScheme
import androidx.compose.material3.dynamicLightColorScheme
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.key
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.saveable.rememberSaveableStateHolder
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.launch
import androidx.compose.runtime.setValue
import androidx.compose.ui.platform.LocalContext

class MainActivity : ComponentActivity() {
    /** Сообщение из нажатого уведомления — MainScreen откроет для него свой экран. */
    private val opened = mutableStateOf<PushMessage?>(null)
    /** Нажатая ссылка weatherbot://link из бота — экран подключения возьмёт из неё свой адрес. */
    private val link = mutableStateOf<String?>(null)
    /** Экран из ярлыка на значке приложения или плитки в шторке (QuickAccess). */
    private val screen = mutableStateOf<String?>(null)

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        enableEdgeToEdge()
        // пересоздание и запуск из «недавних» приносят прежний intent — ссылку и уведомление обрабатываем один раз
        if (savedInstanceState == null && intent.flags and Intent.FLAG_ACTIVITY_LAUNCHED_FROM_HISTORY == 0) {
            readPush(intent)
            readLink(intent)
            screen.value = QuickAccess.screen(intent)
        }
        QuickAccess.publish(this)
        setContent {
            AppTheme {
                App(opened.value, { opened.value = null }, link.value, { link.value = null }, screen.value, { screen.value = null })
            }
        }
    }

    override fun onStart() {
        super.onStart()
        AppLock.onStart(this)
    }

    override fun onStop() {
        super.onStop()
        AppLock.onStop()
    }

    /** Поворот и смена темы не пересоздают экран (configChanges) — обновляем только цвет системных панелей. */
    override fun onConfigurationChanged(newConfig: Configuration) {
        super.onConfigurationChanged(newConfig)
        enableEdgeToEdge()
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        readPush(intent)
        readLink(intent)
        QuickAccess.screen(intent)?.let { screen.value = it }
    }

    private fun readLink(intent: Intent?) {
        val data = intent?.data ?: return
        if (intent.action == Intent.ACTION_VIEW && data.scheme == "weatherbot" && data.host == "link") {
            link.value = data.toString()
        }
    }

    private fun readPush(intent: Intent?) {
        val body = intent?.getStringExtra(Push.EXTRA_BODY) ?: return
        val place = if (intent.hasExtra(Push.EXTRA_LAT) && intent.hasExtra(Push.EXTRA_LON)) Place(
            intent.getStringExtra(Push.EXTRA_NAME).orEmpty(),
            intent.getDoubleExtra(Push.EXTRA_LAT, 0.0), intent.getDoubleExtra(Push.EXTRA_LON, 0.0),
        ) else null
        opened.value = PushMessage(intent.getStringExtra(Push.EXTRA_TITLE).orEmpty(), body, place)
    }
}

@Composable
fun AppTheme(content: @Composable () -> Unit) {
    val ctx = LocalContext.current
    // Android 13+ (minSdk 33): цвета из обоев телефона (Material You).
    val scheme = if (isSystemInDarkTheme()) dynamicDarkColorScheme(ctx) else dynamicLightColorScheme(ctx)
    MaterialTheme(colorScheme = scheme, content = content)
}

/** [opened] — сообщение из нажатого уведомления; [onOpened] — экран для него уже показан.
 *  [link] — нажатая ссылка подключения из бота; [onLinkUsed] — её уже взяли; [screen] — экран из ярлыка или плитки. */
@Composable
fun App(
    opened: PushMessage? = null, onOpened: () -> Unit = {}, link: String? = null, onLinkUsed: () -> Unit = {},
    screen: String? = null, onScreen: () -> Unit = {},
) {
    val ctx = LocalContext.current
    var conn by remember { mutableStateOf(Store.load(ctx)) }
    var rejected by remember { mutableStateOf(Store.rejected(ctx)) }
    val scope = rememberCoroutineScope()
    val current = conn
    val screens = rememberSaveableStateHolder()     // после отпечатка — то же место, что и до него
    // Бот больше не узнаёт телефон (401): сразу экран подключения с причиной, запросов больше не шлём.
    LaunchedEffect(current) {
        if (current == null) return@LaunchedEffect
        Live.rejected.collect { lost ->
            if (lost == current) {
                Store.reject(ctx, current)
                WeatherWidget.updateAll(ctx)
                rejected = true
                conn = null
            }
        }
    }
    if (current != null && link != null) {
        LaunchedEffect(link) {
            onLinkUsed()
            Toast.makeText(ctx, R.string.connect_already, Toast.LENGTH_LONG).show()
        }
    }
    if (current == null) {
        ConnectScreen(rejected = rejected, pending = link, onPendingUsed = onLinkUsed, onConnected = { c ->
            Store.save(ctx, c)
            AppLock.unlock()    // подключили только что: владелец у экрана, отпечаток спросим в следующий раз
            rejected = false
            conn = c
        })
    } else if (AppLock.closed(ctx)) {
        AppLockScreen()
    } else key(current) { screens.SaveableStateProvider(current.hashCode()) {  // другое подключение — экран с нуля (и push регистрируется заново)
        MainScreen(
            conn = current,
            opened = opened,
            onOpened = onOpened,
            screen = screen,
            onScreen = onScreen,
            onLogout = {
                scope.launch {
                    // бот отзывает токен (как /app revoke) и перестаёт слать push; нет связи — подскажем /app revoke
                    val revoked = try {
                        Api(current).logout()
                        true
                    } catch (e: CancellationException) {
                        throw e
                    } catch (e: Exception) {
                        e is ApiException && e.code == 401  // уже отозван
                    }
                    Store.clear(ctx)  // до forget: новый FCM-токен после удаления не должен уйти боту
                    runCatching { Push.forget(ctx) }
                    Widgets.wipe(ctx)
                    WeatherWidget.updateAll(ctx)  // виджет покажет «подключите телефон»
                    conn = null
                    Toast.makeText(ctx, if (revoked) R.string.logout_done else R.string.logout_offline, Toast.LENGTH_LONG).show()
                }
            },
        )
    } }
}
