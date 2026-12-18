package io.github.testbox017lab.weatherbot

import android.content.Intent
import android.os.Bundle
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
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import kotlinx.coroutines.launch
import androidx.compose.runtime.setValue
import androidx.compose.ui.platform.LocalContext

class MainActivity : ComponentActivity() {
    /** Сообщение из нажатого уведомления — показываем поверх приложения. */
    private val opened = mutableStateOf<PushMessage?>(null)

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        enableEdgeToEdge()
        if (savedInstanceState == null) readPush(intent)
        setContent {
            AppTheme {
                App()
                opened.value?.let { msg -> MessageDialog(msg) { opened.value = null } }
            }
        }
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        readPush(intent)
    }

    private fun readPush(intent: Intent?) {
        val body = intent?.getStringExtra(Push.EXTRA_BODY) ?: return
        opened.value = PushMessage(intent.getStringExtra(Push.EXTRA_TITLE).orEmpty(), body)
    }
}

@Composable
private fun MessageDialog(msg: PushMessage, onClose: () -> Unit) {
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

@Composable
fun App() {
    val ctx = LocalContext.current
    var conn by remember { mutableStateOf(Store.load(ctx)) }
    val current = conn
    if (current == null) {
        ConnectScreen(onConnected = { c ->
            Store.save(ctx, c)
            conn = c
        })
    } else {
        val scope = rememberCoroutineScope()
        MainScreen(
            conn = current,
            onLogout = {
                scope.launch {
                    Push.unregister(ctx)  // бот перестанет слать push на этот телефон
                    Store.clear(ctx)
                    conn = null
                }
            },
        )
    }
}
