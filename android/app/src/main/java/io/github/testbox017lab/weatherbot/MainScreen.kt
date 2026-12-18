package io.github.testbox017lab.weatherbot

import androidx.compose.foundation.layout.padding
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
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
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

@Composable
fun MainScreen(conn: Connection, onLogout: () -> Unit) {
    val api = remember(conn) { Api(conn) }
    var tab by rememberSaveable { mutableTabState() }
    Scaffold(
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
            Tab.WEATHER -> WeatherTab(api, m)
            Tab.ALERTS -> AlertsTab(api, m)
            Tab.SUBS -> SubsTab(api, m)
            Tab.TRIPS -> TripsTab(api, m)
            Tab.SETTINGS -> SettingsTab(api, conn, onLogout, m)
        }
    }
}

private fun mutableTabState() = androidx.compose.runtime.mutableIntStateOf(Tab.WEATHER.ordinal)
