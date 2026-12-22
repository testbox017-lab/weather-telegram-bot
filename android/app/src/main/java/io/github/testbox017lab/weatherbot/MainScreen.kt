package io.github.testbox017lab.weatherbot

import android.Manifest
import android.content.pm.PackageManager
import androidx.activity.compose.LocalActivity
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.text.selection.SelectionContainer
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.CardDefaults
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.TopAppBar
import androidx.compose.ui.text.font.FontWeight
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.consumeWindowInsets
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.material3.Card
import androidx.compose.material3.TextButton
import androidx.compose.ui.Alignment
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.LifecycleResumeEffect
import androidx.compose.ui.platform.LocalContext
import androidx.compose.material3.NavigationBar
import androidx.compose.material3.NavigationBarItem
import androidx.compose.material3.Scaffold
import androidx.compose.material3.SnackbarHost
import androidx.compose.material3.SnackbarHostState
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.style.TextOverflow

private enum class Tab(val title: Int, val icon: String) {
    WEATHER(R.string.tab_weather, "🌤"),
    FEED(R.string.tab_feed, "📜"),
    ALERTS(R.string.tab_alerts, "🚨"),
    SUBS(R.string.tab_subs, "📬"),
    TRIPS(R.string.tab_trips, "🧳"),
    SETTINGS(R.string.tab_settings, "⚙️"),
}

/** Что нужно вкладкам для изменений: запуск действия (null — телефону разрешён только просмотр) и счётчик,
 *  который растёт после каждого изменения, чтобы списки перезагрузились. */
class Editing(val runner: ActionRunner?, val version: Int)

@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun MainScreen(
    conn: Connection, onLogout: () -> Unit, opened: PushMessage? = null, onOpened: () -> Unit = {},
    screen: String? = null, onScreen: () -> Unit = {},
) {
    val app = LocalContext.current.applicationContext
    val api = remember(conn) { Api(conn, Offline(Offline.dir(app.filesDir), conn.token)) }
    var tab by rememberSaveable { mutableTabState() }
    var target by remember { mutableStateOf<Place?>(null) }        // открыть погоду этого места
    var message by remember { mutableStateOf<PushMessage?>(null) }  // показать текст сообщения
    var feedVersion by remember { mutableIntStateOf(0) }
    // Нажатое уведомление: есть место — погода там, нет — вкладка «Сообщения» и текст сообщения.
    LaunchedEffect(opened) {
        val msg = opened ?: return@LaunchedEffect
        if (msg.place != null) {
            target = msg.place
            tab = Tab.WEATHER.ordinal
        } else {
            tab = Tab.FEED.ordinal
            message = msg
        }
        feedVersion++
        onOpened()
    }
    // ярлык на значке приложения или плитка: id — имя вкладки
    LaunchedEffect(screen) {
        val id = screen ?: return@LaunchedEffect
        Tab.entries.firstOrNull { it.name.equals(id, ignoreCase = true) }?.let { tab = it.ordinal }
        onScreen()
    }
    val openItem: (FeedItem) -> Unit = { item ->
        if (item.place != null) {
            target = item.place
            tab = Tab.WEATHER.ordinal
        } else {
            message = PushMessage(item.title, item.text)
        }
    }
    val snackbar = remember { SnackbarHostState() }
    var version by remember { mutableIntStateOf(0) }
    var canEdit by remember { mutableStateOf(false) }
    var resumes by remember { mutableIntStateOf(0) }  // права могли поменять в боте, пока приложение было свёрнуто
    LaunchedEffect(conn, version, resumes) {
        canEdit = runCatching { api.me().level == "full" }.getOrDefault(canEdit)
    }
    val runner = rememberActionRunner(snackbar) { version++ }
    val ctx = LocalContext.current
    // Android 13+: разрешение на уведомления спрашиваем один раз, токен для push отдаём боту при каждом запуске
    val askNotifications = rememberLauncherForActivityResult(ActivityResultContracts.RequestPermission()) {}
    LaunchedEffect(conn) {
        if (ctx.checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS) != PackageManager.PERMISSION_GRANTED) {
            askNotifications.launch(Manifest.permission.POST_NOTIFICATIONS)
        }
        Push.createChannels(ctx)
        WeatherWidget.updateAll(ctx)  // виджет — свежая сводка при каждом запуске приложения
        Push.register(ctx)
    }
    var update by remember { mutableStateOf<String?>(null) }       // вышла новая версия — карточка раз в сутки
    var exit by remember { mutableStateOf(false) }
    LaunchedEffect(resumes) {
        if (resumes > 1) Push.retry(ctx)  // первый раз токен отправляет register выше
        AppUpdate.daily(ctx)?.let { update = it }
    }
    LifecycleResumeEffect(Unit) {
        resumes++
        onPauseOrDispose {}
    }
    val editing = Editing(if (canEdit) runner else null, version)
    if (exit) ExitDialog(onClose = { exit = false }, onLogout = { exit = false; onLogout() })
    Scaffold(
        topBar = {
            TopAppBar(
                title = { Text(stringResource(Tab.entries[tab].title)) },
                actions = { TextButton(onClick = { exit = true }) { Text(stringResource(R.string.exit)) } },
            )
        },
        snackbarHost = { SnackbarHost(snackbar) },
        bottomBar = {
            NavigationBar {
                Tab.entries.forEach { t ->
                    NavigationBarItem(
                        selected = tab == t.ordinal,
                        onClick = { tab = t.ordinal },
                        alwaysShowLabel = false,  // шесть вкладок: подпись только у выбранной, иначе не влезает
                        icon = { Text(t.icon) },
                        label = { Text(stringResource(t.title), maxLines = 1, overflow = TextOverflow.Ellipsis) },
                    )
                }
            }
        },
    ) { inner ->
        Column(Modifier.padding(inner).consumeWindowInsets(inner)) {
            update?.let { v ->
                UpdateBanner(v, onOpen = { update = null; tab = Tab.SETTINGS.ordinal }, onClose = { update = null })
            }
            message?.let { msg -> MessageCard(msg) { message = null } }
            val m = Modifier.weight(1f)
            when (Tab.entries[tab]) {
                Tab.WEATHER -> WeatherTab(api, editing, m, target) { target = null }
                Tab.FEED -> FeedTab(api, feedVersion, m, openItem)
                Tab.ALERTS -> AlertsTab(api, editing, m)
                Tab.SUBS -> SubsTab(api, editing, m)
                Tab.TRIPS -> TripsTab(api, m)
                Tab.SETTINGS -> SettingsTab(api, conn, m) { exit = true }
            }
        }
    }
}

/** Текст нажатого уведомления или сообщения ленты — карточкой над экраном, ✕ убирает. */
@Composable
private fun MessageCard(msg: PushMessage, onClose: () -> Unit) {
    Card(
        Modifier.fillMaxWidth().padding(horizontal = 12.dp, vertical = 6.dp),
        colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.secondaryContainer),
    ) {
        Row(Modifier.padding(start = 12.dp, top = 8.dp, bottom = 8.dp), verticalAlignment = Alignment.Top) {
            Column(Modifier.weight(1f).heightIn(max = 320.dp).verticalScroll(rememberScrollState())) {
                Text(msg.title, fontWeight = FontWeight.Bold)
                SelectionContainer { Text(msg.body) }
            }
            TextButton(onClick = onClose) { Text("✕") }
        }
    }
}

/** «🚪 Выход»: закрыть приложение (push приходят дальше) или отключить телефон от бота. */
@Composable
private fun ExitDialog(onClose: () -> Unit, onLogout: () -> Unit) {
    val activity = LocalActivity.current
    var sure by remember { mutableStateOf(false) }
    AlertDialog(
        onDismissRequest = onClose,
        title = { Text(stringResource(if (sure) R.string.logout_confirm_title else R.string.exit_title)) },
        text = { Text(stringResource(if (sure) R.string.logout_confirm_text else R.string.exit_text)) },
        confirmButton = {
            if (sure) TextButton(onClick = onLogout) { Text(stringResource(R.string.logout_yes)) }
            else TextButton(onClick = { onClose(); activity?.finishAndRemoveTask() }) { Text(stringResource(R.string.exit_close)) }
        },
        dismissButton = {
            if (sure) TextButton(onClick = onClose) { Text(stringResource(R.string.cancel)) }
            else TextButton(onClick = { sure = true }) { Text(stringResource(R.string.exit_logout)) }
        },
    )
}

private fun mutableTabState() = androidx.compose.runtime.mutableIntStateOf(Tab.WEATHER.ordinal)
