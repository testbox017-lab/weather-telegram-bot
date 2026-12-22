package io.github.testbox017lab.weatherbot

import androidx.compose.foundation.clickable
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.foundation.rememberScrollState
import androidx.compose.material3.Card
import androidx.compose.material3.FilterChip
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import kotlinx.coroutines.launch
import java.time.Instant
import java.time.LocalDate
import java.time.ZoneId
import java.time.format.DateTimeFormatter
import java.time.format.FormatStyle

/** Фильтр ленты по виду сообщения. */
enum class FeedFilter(val title: Int) {
    ALL(R.string.filter_all), ALERTS(R.string.filter_alerts), SUBS(R.string.filter_subs), OTHER(R.string.filter_other);

    fun accepts(kind: String) = when (this) {
        ALL -> true
        ALERTS -> kind == "alert"
        SUBS -> kind == "sub"
        OTHER -> kind != "alert" && kind != "sub"
    }
}

/**
 * Вкладка «Сообщения»: всё, что бот присылал сам (до 300 последних), как чат в Telegram: новые снизу, старые —
 * листать вверх; с фильтром по виду. Нажатие: есть место — погода там, нет — полный текст. [version] растёт, когда нажали
 * уведомление, — лента перечитывается; новый push тоже сразу её обновляет.
 */
@Composable
fun FeedTab(api: Api, version: Int, modifier: Modifier, onOpen: (FeedItem) -> Unit) {
    var filter by rememberSaveable { mutableStateOf(FeedFilter.ALL) }
    Column(modifier) {
        Row(
            Modifier.fillMaxWidth().horizontalScroll(rememberScrollState()).padding(horizontal = 16.dp),
            horizontalArrangement = Arrangement.spacedBy(8.dp),
        ) {
            FeedFilter.entries.forEach { f ->
                FilterChip(selected = filter == f, onClick = { filter = f }, label = { Text(stringResource(f.title)) })
            }
        }
        Box(Modifier.fillMaxSize()) {
            Loader(api, key = version, load = { it.feed() }, live = true) { first ->
                FeedList(api, first, filter, onOpen)
            }
        }
    }
}

@Composable
private fun FeedList(api: Api, first: Feed, filter: FeedFilter, onOpen: (FeedItem) -> Unit) {
    var items by remember(first) { mutableStateOf(first.items) }
    var more by remember(first) { mutableStateOf(first.more) }
    var loading by remember(first) { mutableStateOf(false) }
    val scope = rememberCoroutineScope()
    val shown = items.filter { filter.accepts(it.kind) }
    if (shown.isEmpty() && !more) {
        EmptyText(stringResource(if (items.isEmpty()) R.string.feed_empty else R.string.feed_empty_filter))
        return
    }
    val today = LocalDate.now()
    val list = rememberLazyListState()
    LaunchedEffect(shown.firstOrNull()?.id) {
        if (list.firstVisibleItemIndex <= 1) list.scrollToItem(0)  // читаем последние — показать и новое
    }
    LazyColumn(
        Modifier.fillMaxSize(),
        state = list,
        reverseLayout = true,
        contentPadding = PaddingValues(16.dp),
        verticalArrangement = Arrangement.spacedBy(12.dp),
    ) {
        items(shown, key = { it.id }) { item -> FeedCard(item, today) { onOpen(item) } }
        if (more) item {
            Box(Modifier.fillMaxWidth(), contentAlignment = Alignment.Center) {
                TextButton(enabled = !loading, onClick = {
                    loading = true
                    scope.launch {
                        runCatching { api.feed(before = items.lastOrNull()?.id) }.onSuccess { page ->
                            items = items + page.items
                            more = page.more
                        }
                        loading = false
                    }
                }) { Text(stringResource(R.string.feed_more)) }
            }
        }
    }
}

@Composable
private fun FeedCard(item: FeedItem, today: LocalDate, onClick: () -> Unit) {
    Card(Modifier.fillMaxWidth().clickable(onClick = onClick)) {
        Column(Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Text(item.title, style = MaterialTheme.typography.titleSmall, modifier = Modifier.weight(1f))
                Text(feedTime(item.sent, today), style = MaterialTheme.typography.labelMedium,
                    color = MaterialTheme.colorScheme.onSurfaceVariant)
            }
            Text(item.text, maxLines = 8, overflow = TextOverflow.Ellipsis)
            if (item.place != null) {
                Text(stringResource(R.string.feed_tap_weather), style = MaterialTheme.typography.labelMedium,
                    color = MaterialTheme.colorScheme.primary)
            }
        }
    }
}

/** Сегодня — только время, раньше — дата и время (часовой пояс телефона). */
fun feedTime(sent: Long, today: LocalDate, zone: ZoneId = ZoneId.systemDefault()): String {
    val at = Instant.ofEpochSecond(sent).atZone(zone)
    val style = if (at.toLocalDate() == today) DateTimeFormatter.ofLocalizedTime(FormatStyle.SHORT)
    else DateTimeFormatter.ofLocalizedDateTime(FormatStyle.SHORT)
    return at.format(style)
}
