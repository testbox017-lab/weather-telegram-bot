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
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.material3.AssistChip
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

/** Вкладка «Предупреждения»: места и включённые виды (заморозок, гроза…). Меняются пока в боте. */
@OptIn(ExperimentalLayoutApi::class)
@Composable
fun AlertsTab(api: Api, modifier: Modifier) {
    Box(modifier) {
        Loader(key = Unit, load = { api.alerts() }) { list ->
            if (list.isEmpty()) EmptyText(stringResource(R.string.alerts_empty))
            else CardList {
                items(list) { a ->
                    InfoCard(a.name) {
                        FlowRow(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                            a.kinds.forEach { k -> AssistChip(onClick = {}, label = { Text(k) }) }
                        }
                    }
                }
            }
        }
    }
}

/** Вкладка «Рассылки»: расписание, условие, следующая отправка. */
@Composable
fun SubsTab(api: Api, modifier: Modifier) {
    Box(modifier) {
        Loader(key = Unit, load = { api.subs() }) { list ->
            if (list.isEmpty()) EmptyText(stringResource(R.string.subs_empty))
            else CardList {
                items(list) { s ->
                    InfoCard(s.name) {
                        Text(if (s.short) s.schedule + " · " + stringResource(R.string.subs_short) else s.schedule)
                        s.condition?.let { Text(stringResource(R.string.subs_condition, it)) }
                        s.next?.let { iso -> localDateTime(iso)?.let { Text(stringResource(R.string.subs_next, it)) } }
                    }
                }
            }
        }
    }
}

/** Вкладка «Поездки»: название и даты; идущая сейчас помечена. */
@Composable
fun TripsTab(api: Api, modifier: Modifier) {
    Box(modifier) {
        Loader(key = Unit, load = { api.trips() }) { list ->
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
