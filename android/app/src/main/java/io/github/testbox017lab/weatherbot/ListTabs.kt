package io.github.testbox017lab.weatherbot

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.height
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.Add
import androidx.compose.material3.FilterChip
import androidx.compose.material3.FloatingActionButton
import androidx.compose.material3.Icon
import androidx.compose.material3.TextButton
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.platform.LocalResources
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.material3.Card
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Modifier
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.unit.dp
import java.time.LocalDate
import java.time.OffsetDateTime
import java.time.ZoneId
import java.time.format.DateTimeFormatter
import java.time.format.FormatStyle

@Composable
private fun CardList(content: androidx.compose.foundation.lazy.LazyListScope.() -> Unit) {
    LazyColumn(
        Modifier.fillMaxSize(),
        contentPadding = PaddingValues(16.dp),
        verticalArrangement = Arrangement.spacedBy(12.dp),
        content = content,
    )
}

@Composable
private fun InfoCard(title: String, body: @Composable () -> Unit) {
    Card(Modifier.fillMaxWidth()) {
        Column(Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
            Text(title, style = MaterialTheme.typography.titleMedium)
            body()
        }
    }
}

/** Вкладка «Предупреждения»: места и виды (заморозок, гроза…). С /app full виды переключаются нажатием. */
@OptIn(ExperimentalLayoutApi::class)
@Composable
fun AlertsTab(api: Api, editing: Editing, modifier: Modifier) {
    val res = LocalResources.current
    val runner = editing.runner
    Box(modifier) {
        Loader(api, key = editing.version, load = { it.alerts() }) { list ->
            if (list.isEmpty()) EmptyText(stringResource(R.string.alerts_empty))
            else CardList {
                items(list) { a ->
                    InfoCard(a.name) {
                        FlowRow(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                            a.kinds.filter { runner != null || it.on }.forEach { k ->
                                FilterChip(
                                    selected = k.on,
                                    enabled = runner != null,
                                    onClick = {
                                        val q = if (k.on) R.string.q_alert_off else R.string.q_alert_on
                                        runner?.run(res.getString(q, k.label, a.name)) { api.toggleAlert(a.id, k.code) }
                                    },
                                    label = { Text(k.label) },
                                )
                            }
                        }
                        if (runner != null) {
                            TextButton(onClick = {
                                runner.run(res.getString(R.string.q_delete_alerts, a.name), dangerous = true) {
                                    api.deleteAlerts(a.id)
                                }
                            }) { Text(stringResource(R.string.disable_alerts)) }
                        }
                    }
                }
            }
        }
    }
}

/** Вкладка «Рассылки»: расписание, условие, следующая отправка. С /app full — «+», краткая/полная, отключить. */
@Composable
fun SubsTab(api: Api, editing: Editing, modifier: Modifier) {
    val res = LocalResources.current
    val runner = editing.runner
    var creating by remember { mutableStateOf(false) }
    Box(modifier) {
        Loader(api, key = editing.version, load = { it.subs() }) { list ->
            if (list.isEmpty()) EmptyText(stringResource(R.string.subs_empty))
            else CardList {
                items(list) { s ->
                    InfoCard(s.name) {
                        Text(if (s.short) s.schedule + " · " + stringResource(R.string.subs_short) else s.schedule)
                        s.condition?.let { Text(stringResource(R.string.subs_condition, it)) }
                        s.next?.let { iso -> localDateTime(iso)?.let { Text(stringResource(R.string.subs_next, it)) } }
                        if (runner != null) {
                            Row {
                                TextButton(onClick = {
                                    val q = if (s.short) R.string.q_sub_full else R.string.q_sub_short
                                    runner.run(res.getString(q, s.name)) { api.toggleSubShort(s.id) }
                                }) { Text(stringResource(if (s.short) R.string.make_full else R.string.make_short)) }
                                TextButton(onClick = {
                                    runner.run(res.getString(R.string.q_delete_sub, s.name), dangerous = true) {
                                        api.deleteSub(s.id)
                                    }
                                }) { Text(stringResource(R.string.disable_sub)) }
                            }
                        }
                    }
                }
                item { Spacer(Modifier.height(72.dp)) }
            }
        }
        if (runner != null) {
            FloatingActionButton(onClick = { creating = true }, modifier = Modifier.align(Alignment.BottomEnd).padding(16.dp)) {
                Icon(Icons.Filled.Add, contentDescription = stringResource(R.string.new_sub))
            }
        }
    }
    if (creating && runner != null) {
        SubDialog(api, null, onDismiss = { creating = false }) { place, schedule, short, cond ->
            creating = false
            runner.run(res.getString(R.string.q_add_sub, place.name, schedule)) { api.addSub(place, schedule, short, cond) }
        }
    }
}

/** Вкладка «Поездки»: название и даты; идущая сейчас помечена. */
@Composable
fun TripsTab(api: Api, modifier: Modifier) {
    Box(modifier) {
        Loader(api, key = Unit, load = { it.trips() }) { list ->
            if (list.isEmpty()) EmptyText(stringResource(R.string.trips_empty))
            else CardList {
                items(list) { t ->
                    InfoCard(t.title) {
                        Text(localDate(t.start) + " – " + localDate(t.end))
                        if (t.now) Text(stringResource(R.string.trip_now), color = MaterialTheme.colorScheme.primary)
                    }
                }
            }
        }
    }
}

private fun localDate(iso: String): String = runCatching {
    LocalDate.parse(iso).format(DateTimeFormatter.ofLocalizedDate(FormatStyle.MEDIUM))
}.getOrDefault(iso)

private fun localDateTime(iso: String): String? = runCatching {
    OffsetDateTime.parse(iso).atZoneSameInstant(ZoneId.systemDefault())
        .format(DateTimeFormatter.ofLocalizedDateTime(FormatStyle.SHORT))
}.getOrNull()
