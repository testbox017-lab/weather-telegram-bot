package io.github.testbox017lab.weatherbot

import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.selection.selectable
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Checkbox
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.ListItem
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.RadioButton
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalResources
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.unit.dp
import kotlinx.coroutines.launch

/** Поиск города тем же геокодером, что у бота; выбор — [onPick]. */
@Composable
fun SearchDialog(api: Api, onDismiss: () -> Unit, onPick: (Place) -> Unit) {
    val res = LocalResources.current
    val scope = rememberCoroutineScope()
    var query by remember { mutableStateOf("") }
    var busy by remember { mutableStateOf(false) }
    var found by remember { mutableStateOf<List<Place>?>(null) }
    var error by remember { mutableStateOf<String?>(null) }
    fun search() {
        if (query.trim().length < 2) return
        busy = true
        error = null
        scope.launch {
            try {
                found = api.search(query.trim())
            } catch (e: kotlinx.coroutines.CancellationException) {
                throw e
            } catch (e: Exception) {
                error = actionError(res, e)
            } finally {
                busy = false
            }
        }
    }
    AlertDialog(
        onDismissRequest = onDismiss,
        title = { Text(stringResource(R.string.add_place)) },
        text = {
            Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                OutlinedTextField(
                    value = query, onValueChange = { query = it }, singleLine = true,
                    label = { Text(stringResource(R.string.search_hint)) }, modifier = Modifier.fillMaxWidth(),
                )
                if (busy) CircularProgressIndicator(Modifier.align(Alignment.CenterHorizontally))
                error?.let { Text(it, color = MaterialTheme.colorScheme.error) }
                found?.let { list ->
                    if (list.isEmpty()) Text(stringResource(R.string.search_empty))
                    LazyColumn(Modifier.heightIn(max = 320.dp)) {
                        items(list) { p ->
                            ListItem(
                                headlineContent = { Text(p.name) },
                                supportingContent = { Text("%.4f, %.4f".format(p.lat, p.lon)) },
                                modifier = Modifier.clickable { onPick(p) },
                            )
                        }
                    }
                }
            }
        },
        confirmButton = { TextButton(onClick = { search() }) { Text(stringResource(R.string.search)) } },
        dismissButton = { TextButton(onClick = onDismiss) { Text(stringResource(R.string.cancel)) } },
    )
}

@Composable
fun RenameDialog(place: Place, onDismiss: () -> Unit, onRename: (String) -> Unit) {
    var name by remember { mutableStateOf(place.name) }
    AlertDialog(
        onDismissRequest = onDismiss,
        title = { Text(stringResource(R.string.rename)) },
        text = {
            OutlinedTextField(value = name, onValueChange = { name = it.take(40) }, singleLine = true,
                label = { Text(stringResource(R.string.rename_hint)) })
        },
        confirmButton = {
            TextButton(onClick = { onRename(name.trim()) }, enabled = name.isNotBlank()) { Text(stringResource(R.string.save)) }
        },
        dismissButton = { TextButton(onClick = onDismiss) { Text(stringResource(R.string.cancel)) } },
    )
}

/** Новая рассылка. [place] == null — место выбирается из «Моих мест» и недавних. */
@Composable
fun SubDialog(api: Api, place: Place?, onDismiss: () -> Unit, onCreate: (Place, String, Boolean, String) -> Unit) {
    var chosen by remember { mutableStateOf(place) }
    var options by remember { mutableStateOf<List<Place>?>(null) }
    var schedule by remember { mutableStateOf("08:00") }
    var condition by remember { mutableStateOf("") }
    var short by remember { mutableStateOf(false) }
    if (place == null) {
        LaunchedEffect(Unit) {
            options = runCatching { api.places().let { it.saved + listOfNotNull(it.last) + it.recent } }
                .getOrDefault(emptyList()).distinctBy { "%.3f,%.3f".format(it.lat, it.lon) }
        }
    }
    AlertDialog(
        onDismissRequest = onDismiss,
        title = { Text(stringResource(R.string.new_sub)) },
        text = {
            Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                if (place != null) {
                    Text(place.name, style = MaterialTheme.typography.titleMedium)
                } else {
                    val list = options
                    if (list == null) CircularProgressIndicator()
                    else if (list.isEmpty()) Text(stringResource(R.string.places_empty))
                    else LazyColumn(Modifier.heightIn(max = 200.dp)) {
                        items(list) { p ->
                            Row(
                                Modifier.fillMaxWidth().selectable(selected = chosen == p, onClick = { chosen = p }),
                                verticalAlignment = Alignment.CenterVertically,
                            ) {
                                RadioButton(selected = chosen == p, onClick = null)
                                Text(p.name, Modifier.padding(start = 8.dp))
                            }
                        }
                    }
                }
                OutlinedTextField(value = schedule, onValueChange = { schedule = it }, singleLine = true,
                    label = { Text(stringResource(R.string.sub_schedule)) },
                    supportingText = { Text(stringResource(R.string.sub_schedule_hint)) })
                OutlinedTextField(value = condition, onValueChange = { condition = it }, singleLine = true,
                    label = { Text(stringResource(R.string.sub_condition)) },
                    supportingText = { Text(stringResource(R.string.sub_condition_hint)) })
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Checkbox(checked = short, onCheckedChange = { short = it })
                    Text(stringResource(R.string.subs_short))
                }
            }
        },
        confirmButton = {
            TextButton(
                onClick = { chosen?.let { onCreate(it, schedule.trim(), short, condition.trim()) } },
                enabled = chosen != null && schedule.isNotBlank(),
            ) { Text(stringResource(R.string.save)) }
        },
        dismissButton = { TextButton(onClick = onDismiss) { Text(stringResource(R.string.cancel)) } },
    )
}
