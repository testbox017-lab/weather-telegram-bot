package io.github.testbox017lab.weatherbot

import android.graphics.BitmapFactory
import androidx.activity.compose.BackHandler
import androidx.compose.foundation.Image
import androidx.compose.foundation.clickable
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.text.selection.SelectionContainer
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.ArrowBack
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.ListItem
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.SegmentedButton
import androidx.compose.material3.SegmentedButtonDefaults
import androidx.compose.material3.SingleChoiceSegmentedButtonRow
import androidx.compose.material3.Text
import androidx.compose.material3.TopAppBar
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableDoubleStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import java.time.OffsetDateTime
import java.time.ZoneId
import java.time.format.DateTimeFormatter

/** Вкладка «Погода»: список мест → сводка (сегодня / неделя / таблица), как в боте. */
@Composable
fun WeatherTab(api: Api, modifier: Modifier) {
    var openName by rememberSaveable { mutableStateOf<String?>(null) }
    var openLat by rememberSaveable { mutableDoubleStateOf(0.0) }
    var openLon by rememberSaveable { mutableDoubleStateOf(0.0) }
    val name = openName
    if (name != null) {
        BackHandler { openName = null }
        PlaceScreen(api, Place(name, openLat, openLon), onBack = { openName = null }, modifier)
        return
    }
    Box(modifier) {
        Loader(key = Unit, load = { api.places() }) { places ->
            PlaceList(places) { p -> openName = p.name; openLat = p.lat; openLon = p.lon }
        }
    }
}

@Composable
private fun PlaceList(places: Places, onOpen: (Place) -> Unit) {
    val saved = places.saved
    // «Недавние» без тех, что уже есть в «Моих местах»; последнее место — первым.
    val recent = (listOfNotNull(places.last) + places.recent)
        .filter { r -> saved.none { it.near(r) } }
        .distinctBy { "%.3f,%.3f".format(it.lat, it.lon) }
    if (saved.isEmpty() && recent.isEmpty()) {
        EmptyText(stringResource(R.string.places_empty))
        return
    }
    LazyColumn(Modifier.fillMaxSize()) {
        if (saved.isNotEmpty()) {
            item { Header(stringResource(R.string.places_saved)) }
            items(saved) { p -> PlaceRow(p, onOpen) }
        }
        if (recent.isNotEmpty()) {
            item { Header(stringResource(R.string.places_recent)) }
            items(recent) { p -> PlaceRow(p, onOpen) }
        }
    }
}

private fun Place.near(o: Place) = kotlin.math.abs(lat - o.lat) < 0.001 && kotlin.math.abs(lon - o.lon) < 0.001

@Composable
fun Header(text: String) {
    Text(
        text,
        style = MaterialTheme.typography.titleSmall,
        color = MaterialTheme.colorScheme.primary,
        modifier = Modifier.padding(start = 16.dp, top = 16.dp, bottom = 4.dp),
    )
}

@Composable
private fun PlaceRow(p: Place, onOpen: (Place) -> Unit) {
    ListItem(
        headlineContent = { Text(p.name) },
        supportingContent = { Text("%.4f, %.4f".format(p.lat, p.lon)) },
        modifier = Modifier.clickable { onOpen(p) },
    )
    HorizontalDivider()
}

private enum class Mode(val title: Int) { TODAY(R.string.mode_today), WEEK(R.string.mode_week), TABLE(R.string.mode_table) }

@OptIn(ExperimentalMaterial3Api::class)
@Composable
private fun PlaceScreen(api: Api, place: Place, onBack: () -> Unit, modifier: Modifier) {
    var mode by rememberSaveable { mutableStateOf(Mode.TODAY) }
    Column(modifier.fillMaxSize()) {
        TopAppBar(
            title = { Text(place.name) },
            navigationIcon = {
                IconButton(onClick = onBack) {
                    Icon(Icons.AutoMirrored.Filled.ArrowBack, contentDescription = stringResource(R.string.back))
                }
            },
        )
        SingleChoiceSegmentedButtonRow(Modifier.fillMaxWidth().padding(horizontal = 16.dp)) {
            Mode.entries.forEachIndexed { i, m ->
                SegmentedButton(
                    selected = mode == m,
                    onClick = { mode = m },
                    shape = SegmentedButtonDefaults.itemShape(i, Mode.entries.size),
                ) { Text(stringResource(m.title)) }
            }
        }
        Box(Modifier.weight(1f)) {
            when (mode) {
                Mode.TABLE -> Loader(key = place to mode, load = { api.table(place) }) { text -> TableView(text) }
                else -> Loader(key = place to mode, load = { api.weather(place, mode == Mode.WEEK) }) { w ->
                    WeatherView(w)
                }
            }
        }
    }
}

@Composable
private fun WeatherView(w: Weather) {
    val bitmaps = remember(w) { w.charts.mapNotNull { BitmapFactory.decodeByteArray(it, 0, it.size)?.asImageBitmap() } }
    Column(
        Modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(16.dp),
        verticalArrangement = Arrangement.spacedBy(12.dp),
    ) {
        SelectionContainer { Text(botHtml(w.text), style = MaterialTheme.typography.bodyLarge) }
        bitmaps.forEach { b ->
            Image(b, contentDescription = null, contentScale = ContentScale.FillWidth, modifier = Modifier.fillMaxWidth())
        }
        localTime(w.updated)?.let {
            Text(stringResource(R.string.updated_at, it), style = MaterialTheme.typography.bodySmall)
        }
    }
}

@Composable
private fun TableView(text: String) {
    Column(Modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(16.dp)) {
        Box(Modifier.horizontalScroll(rememberScrollState())) {
            SelectionContainer {
                Text(preText(text), fontFamily = FontFamily.Monospace, fontSize = 13.sp, softWrap = false)
            }
        }
    }
}

private fun localTime(iso: String): String? = runCatching {
    OffsetDateTime.parse(iso).atZoneSameInstant(ZoneId.systemDefault()).format(DateTimeFormatter.ofPattern("HH:mm"))
}.getOrNull()
