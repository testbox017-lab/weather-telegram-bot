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
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.material.icons.filled.Add
import androidx.compose.material.icons.filled.MoreVert
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.FloatingActionButton
import androidx.compose.ui.Alignment
import androidx.compose.ui.platform.LocalResources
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
import androidx.compose.runtime.LaunchedEffect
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

/** Вкладка «Погода»: список мест → сводка (сегодня / неделя / таблица), как в боте.
 *  С /app full — ещё «+» (найти и добавить место) и меню ⋮ у каждого места.
 *  [target] — сразу открыть это место (из уведомления или ленты), затем вызывается [onTargetShown]. */
@Composable
fun WeatherTab(api: Api, editing: Editing, modifier: Modifier, target: Place? = null, onTargetShown: () -> Unit = {}) {
    var openName by rememberSaveable { mutableStateOf<String?>(null) }
    var openLat by rememberSaveable { mutableDoubleStateOf(0.0) }
    var openLon by rememberSaveable { mutableDoubleStateOf(0.0) }
    LaunchedEffect(target) {
        val t = target ?: return@LaunchedEffect
        openName = t.name.ifBlank { "%.3f, %.3f".format(java.util.Locale.ROOT, t.lat, t.lon) }
        openLat = t.lat
        openLon = t.lon
        onTargetShown()
    }
    var searching by remember { mutableStateOf(false) }
    var renaming by remember { mutableStateOf<Place?>(null) }
    var subFor by remember { mutableStateOf<Place?>(null) }
    val res = LocalResources.current
    val name = openName
    if (name != null) {
        BackHandler { openName = null }
        PlaceScreen(api, Place(name, openLat, openLon), onBack = { openName = null }, modifier)
        return
    }
    val runner = editing.runner
    val actions = runner?.let { r ->
        PlaceActions(
            add = { p -> r.run(res.getString(R.string.q_add_place, p.name)) { api.addPlace(p) } },
            rename = { p -> renaming = p },
            delete = { p -> r.run(res.getString(R.string.q_delete_place, p.name), dangerous = true) { api.deletePlace(p) } },
            alerts = { p -> r.run(res.getString(R.string.q_add_alerts, p.name)) { api.addAlerts(p) } },
            sub = { p -> subFor = p },
        )
    }
    Box(modifier) {
        Loader(key = editing.version, load = { api.places() }) { places ->
            PlaceList(places, actions) { p -> openName = p.name; openLat = p.lat; openLon = p.lon }
        }
        if (runner != null) {
            FloatingActionButton(onClick = { searching = true }, modifier = Modifier.align(Alignment.BottomEnd).padding(16.dp)) {
                Icon(Icons.Filled.Add, contentDescription = stringResource(R.string.add_place))
            }
        }
    }
    if (searching && runner != null) {
        SearchDialog(api, onDismiss = { searching = false }) { p ->
            searching = false
            runner.run(res.getString(R.string.q_add_place, p.name)) { api.addPlace(p) }
        }
    }
    renaming?.let { p ->
        RenameDialog(p, onDismiss = { renaming = null }) { new ->
            renaming = null
            runner?.run(res.getString(R.string.q_rename_place, p.name, new)) { api.renamePlace(p, new) }
        }
    }
    subFor?.let { p ->
        SubDialog(api, p, onDismiss = { subFor = null }) { place, schedule, short, cond ->
            subFor = null
            runner?.run(res.getString(R.string.q_add_sub, place.name, schedule)) { api.addSub(place, schedule, short, cond) }
        }
    }
}

/** Действия с местом из меню ⋮ (только для телефона с /app full). */
class PlaceActions(
    val add: (Place) -> Unit,
    val rename: (Place) -> Unit,
    val delete: (Place) -> Unit,
    val alerts: (Place) -> Unit,
    val sub: (Place) -> Unit,
)

@Composable
private fun PlaceList(places: Places, actions: PlaceActions?, onOpen: (Place) -> Unit) {
    val saved = places.saved
    // «Недавние» без тех, что уже есть в «Моих местах»; последнее место — первым.
    val recent = (listOfNotNull(places.last) + places.recent)
        .filter { r -> saved.none { it.near(r) } }
        .distinctBy { "%.3f,%.3f".format(it.lat, it.lon) }
    if (saved.isEmpty() && recent.isEmpty()) {
        EmptyText(stringResource(R.string.places_empty))
        return
    }
    LazyColumn(Modifier.fillMaxSize(), contentPadding = PaddingValues(bottom = 88.dp)) {
        if (saved.isNotEmpty()) {
            item { Header(stringResource(R.string.places_saved)) }
            items(saved) { p -> PlaceRow(p, actions, isSaved = true, onOpen) }
        }
        if (recent.isNotEmpty()) {
            item { Header(stringResource(R.string.places_recent)) }
            items(recent) { p -> PlaceRow(p, actions, isSaved = false, onOpen) }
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
private fun PlaceRow(p: Place, actions: PlaceActions?, isSaved: Boolean, onOpen: (Place) -> Unit) {
    var menu by remember { mutableStateOf(false) }
    ListItem(
        headlineContent = { Text(p.name) },
        supportingContent = { Text("%.4f, %.4f".format(p.lat, p.lon)) },
        trailingContent = actions?.let { a ->
            {
                Box {
                    IconButton(onClick = { menu = true }) {
                        Icon(Icons.Filled.MoreVert, contentDescription = stringResource(R.string.actions))
                    }
                    DropdownMenu(expanded = menu, onDismissRequest = { menu = false }) {
                        val entries = buildList {
                            if (isSaved) add(R.string.rename to a.rename) else add(R.string.add_to_saved to a.add)
                            add(R.string.enable_alerts to a.alerts)
                            add(R.string.new_sub to a.sub)
                            if (isSaved) add(R.string.delete to a.delete)
                        }
                        entries.forEach { (text, act) ->
                            DropdownMenuItem(text = { Text(stringResource(text)) }, onClick = { menu = false; act(p) })
                        }
                    }
                }
            }
        },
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
