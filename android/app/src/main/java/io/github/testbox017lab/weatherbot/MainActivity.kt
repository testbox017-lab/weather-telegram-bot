package io.github.testbox017lab.weatherbot

import android.content.Intent
import android.os.Bundle
import android.widget.Toast
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.text.selection.SelectionContainer
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.ui.Modifier
import androidx.compose.ui.res.stringResource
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
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import kotlinx.coroutines.launch
import androidx.compose.runtime.setValue
import androidx.compose.ui.platform.LocalContext

class MainActivity : ComponentActivity() {
    /** Сообщение из нажатого уведомления — MainScreen откроет для него свой экран. */
    private val opened = mutableStateOf<PushMessage?>(null)
    /** Нажатая ссылка weatherbot://link из бота — экран подключения возьмёт из неё свой адрес. */
    private val link = mutableStateOf<String?>(null)

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        enableEdgeToEdge()
        if (savedInstanceState == null) {
            readPush(intent)
            readLink(intent)
        }
        setContent {
            AppTheme {
                App(opened.value, { opened.value = null }, link.value, { link.value = null })
            }
        }
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        readPush(intent)
        readLink(intent)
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
fun MessageDialog(msg: PushMessage, onClose: () -> Unit) {
    AlertDialog(
        onDismissRequest = onClose,
        title = { Text(msg.title) },
        text = {
            SelectionContainer {
                Text(msg.body, Modifier.verticalScroll(rememberScrollState()))
            }
        },
        confirmButton = { TextButton(onClick = onClose) { Text(stringResource(R.string.close)) } },
    )
}

@Composable
fun AppTheme(content: @Composable () -> Unit) {
    val ctx = LocalContext.current
    // Android 13+ (minSdk 33): цвета из обоев телефона (Material You).
    val scheme = if (isSystemInDarkTheme()) dynamicDarkColorScheme(ctx) else dynamicLightColorScheme(ctx)
    MaterialTheme(colorScheme = scheme, content = content)
}

/** [opened] — сообщение из нажатого уведомления; [onOpened] — экран для него уже показан.
 *  [link] — нажатая ссылка подключения из бота; [onLinkUsed] — её уже взяли. */
@Composable
fun App(opened: PushMessage? = null, onOpened: () -> Unit = {}, link: String? = null, onLinkUsed: () -> Unit = {}) {
    val ctx = LocalContext.current
    var conn by remember { mutableStateOf(Store.load(ctx)) }
    val current = conn
    if (current != null && link != null) {
        LaunchedEffect(link) {
            onLinkUsed()
            Toast.makeText(ctx, R.string.connect_already, Toast.LENGTH_LONG).show()
        }
    }
    if (current == null) {
        ConnectScreen(pending = link, onPendingUsed = onLinkUsed, onConnected = { c ->
            Store.save(ctx, c)
            conn = c
        })
    } else {
        val scope = rememberCoroutineScope()
        MainScreen(
            conn = current,
            opened = opened,
            onOpened = onOpened,
            onLogout = {
                scope.launch {
                    // бот отзывает токен (как /app revoke) и перестаёт слать push; нет связи — подскажем /app revoke
                    val revoked = runCatching { Api(current).logout() }.isSuccess
                    Store.clear(ctx)  // до forget: новый FCM-токен после удаления не должен уйти боту
                    runCatching { Push.forget(ctx) }
                    WeatherWidget.updateAll(ctx)  // виджет покажет «подключите телефон»
                    conn = null
                    Toast.makeText(ctx, if (revoked) R.string.logout_done else R.string.logout_offline, Toast.LENGTH_LONG).show()
                }
            },
        )
    }
}
