package io.github.testbox017lab.weatherbot

import android.Manifest
import android.content.pm.PackageManager
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.layout.padding
import androidx.compose.ui.platform.LocalContext
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.DateRange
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
    ALERTS(R.string.tab_alerts, Icons.Filled.Warning),
    SUBS(R.string.tab_subs, Icons.Filled.Notifications),
    TRIPS(R.string.tab_trips, Icons.Filled.DateRange),
    SETTINGS(R.string.tab_settings, Icons.Filled.Settings),
}

/** Что нужно вкладкам для изменений: запуск действия (null — телефону разрешён только просмотр) и счётчик,
 *  который растёт после каждого изменения, чтобы списки перезагрузились. */
class Editing(val runner: ActionRunner?, val version: Int)

@Composable
fun MainScreen(conn: Connection, onLogout: () -> Unit) {
    val api = remember(conn) { Api(conn) }
    var tab by rememberSaveable { mutableTabState() }
    val snackbar = remember { SnackbarHostState() }
    var version by remember { mutableIntStateOf(0) }
    var canEdit by remember { mutableStateOf(false) }
    LaunchedEffect(conn, version) {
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
        Push.register(ctx)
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
                        icon = { Icon(t.icon, contentDescription = null) },
                        label = { Text(stringResource(t.title), maxLines = 1, overflow = TextOverflow.Ellipsis) },
                    )
                }
            }
        },
    ) { inner ->
        val m = Modifier.padding(inner)
        when (Tab.entries[tab]) {
            Tab.WEATHER -> WeatherTab(api, editing, m)
            Tab.ALERTS -> AlertsTab(api, editing, m)
            Tab.SUBS -> SubsTab(api, editing, m)
            Tab.TRIPS -> TripsTab(api, m)
            Tab.SETTINGS -> SettingsTab(api, conn, onLogout, m)
        }
    }
}

private fun mutableTabState() = androidx.compose.runtime.mutableIntStateOf(Tab.WEATHER.ordinal)
