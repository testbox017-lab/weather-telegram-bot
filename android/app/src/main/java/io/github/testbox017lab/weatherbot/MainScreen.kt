package io.github.testbox017lab.weatherbot

import android.Manifest
import android.content.pm.PackageManager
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
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.DateRange
import androidx.compose.material.icons.filled.Email
import androidx.compose.material.icons.filled.Home
import androidx.compose.material.icons.filled.Notifications
import androidx.compose.material.icons.filled.Settings
import androidx.compose.material.icons.filled.Warning
import androidx.compose.material3.Icon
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
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.style.TextOverflow

private enum class Tab(val title: Int, val icon: ImageVector) {
    WEATHER(R.string.tab_weather, Icons.Filled.Home),
    FEED(R.string.tab_feed, Icons.Filled.Email),
    ALERTS(R.string.tab_alerts, Icons.Filled.Warning),
    SUBS(R.string.tab_subs, Icons.Filled.Notifications),
    TRIPS(R.string.tab_trips, Icons.Filled.DateRange),
    SETTINGS(R.string.tab_settings, Icons.Filled.Settings),
}

/** Что нужно вкладкам для изменений: запуск действия (null — телефону разрешён только просмотр) и счётчик,
 *  который растёт после каждого изменения, чтобы списки перезагрузились. */
class Editing(val runner: ActionRunner?, val version: Int)

@Composable
fun MainScreen(conn: Connection, onLogout: () -> Unit, opened: PushMessage? = null, onOpened: () -> Unit = {}) {
    val api = remember(conn) { Api(conn) }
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
    var showUpdates by remember { mutableStateOf(false) }          // «Обновить» на карточке: раздел «Обновления»
    LaunchedEffect(resumes) {
        if (resumes > 1) Push.retry(ctx)  // первый раз токен отправляет register выше
        Updater.dailyCheck(ctx)?.let { update = it }
    }
    LifecycleResumeEffect(Unit) {
        resumes++
        onPauseOrDispose {}
    }
    val editing = Editing(if (canEdit) runner else null, version)
    Scaffold(
        snackbarHost = { SnackbarHost(snackbar) },
        bottomBar = {
            NavigationBar {
                Tab.entries.forEach { t ->
                    NavigationBarItem(
                        selected = tab == t.ordinal,
                        onClick = { tab = t.ordinal },
                        alwaysShowLabel = false,  // шесть вкладок: подпись только у выбранной, иначе не влезает
                        icon = { Icon(t.icon, contentDescription = null) },
                        label = { Text(stringResource(t.title), maxLines = 1, overflow = TextOverflow.Ellipsis) },
                    )
                }
            }
        },
    ) { inner ->
        Column(Modifier.padding(inner).consumeWindowInsets(inner)) {
            update?.let { v ->
                UpdateCard(v, onOpen = { update = null; showUpdates = true; tab = Tab.SETTINGS.ordinal }, onLater = { update = null })
            }
            val m = Modifier.weight(1f)
            when (Tab.entries[tab]) {
                Tab.WEATHER -> WeatherTab(api, editing, m, target) { target = null }
                Tab.FEED -> FeedTab(api, feedVersion, m, openItem)
                Tab.ALERTS -> AlertsTab(api, editing, m)
                Tab.SUBS -> SubsTab(api, editing, m)
                Tab.TRIPS -> TripsTab(api, m)
                Tab.SETTINGS -> SettingsTab(api, conn, onLogout, m, showUpdates) { showUpdates = false }
            }
        }
    }
    message?.let { msg -> MessageDialog(msg) { message = null } }
}

@Composable
private fun UpdateCard(version: String, onOpen: () -> Unit, onLater: () -> Unit) {
    Card(Modifier.fillMaxWidth().padding(horizontal = 16.dp, vertical = 8.dp)) {
        Column(Modifier.padding(start = 16.dp, top = 12.dp, end = 8.dp)) {
            Text(stringResource(R.string.update_found, BuildConfig.VERSION_NAME, version))
            Row(Modifier.align(Alignment.End)) {
                TextButton(onClick = onLater) { Text(stringResource(R.string.later)) }
                TextButton(onClick = onOpen) { Text(stringResource(R.string.update_open)) }
            }
        }
    }
}

private fun mutableTabState() = androidx.compose.runtime.mutableIntStateOf(Tab.WEATHER.ordinal)
