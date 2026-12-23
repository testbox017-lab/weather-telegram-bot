package io.github.testbox017lab.weatherbot

import android.content.Context
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.Button
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.RadioButton
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.unit.dp
import org.json.JSONObject

/** Место, выбранное для виджета; null — первое из «Моих мест» (так и без настройки). */
fun widgetPlace(setup: String): Place? = runCatching {
    val o = JSONObject(setup)
    Place(o.optString("name"), o.getDouble("lat"), o.getDouble("lon"))
}.getOrNull()

fun widgetSetup(p: Place?): String =
    if (p == null) "" else JSONObject().put("name", p.name).put("lat", p.lat).put("lon", p.lon).toString()

/** Места на выбор: «Мои места», недавние и уже выбранное, даже если в боте его больше нет. Одна точка — один раз. */
fun widgetChoices(places: Places, chosen: Place?): List<Place> =
    (places.saved + places.recent + listOfNotNull(chosen)).distinctBy { it.lat to it.lon }

/** Своё для общего WidgetCard: какой виджет у этого приложения и что в нём выбирают. */
object WidgetSource {
    val provider = WeatherWidget::class.java

    fun linked(ctx: Context): Boolean = Store.load(ctx) != null

    /** Подпись виджета в списке: место. */
    fun title(ctx: Context, setup: String): String = widgetPlace(setup)?.name ?: ctx.getString(R.string.widget_first_place)

    fun changed(ctx: Context) = WeatherWidget.updateAll(ctx)

    @Composable
    fun Settings(setup: String, onSave: (String) -> Unit) {
        val ctx = LocalContext.current
        val api = remember {
            val conn = Store.load(ctx) ?: Connection("", "")
            Api(conn, Offline(Offline.dir(ctx.applicationContext.filesDir), conn.token))
        }
        var picked by rememberSaveable { mutableStateOf(setup) }
        val now = widgetPlace(picked)
        Loader(api, Unit, { it.places() }) { places ->
            Column(Modifier.fillMaxSize().verticalScroll(rememberScrollState()), verticalArrangement = Arrangement.spacedBy(4.dp)) {
                Text(stringResource(R.string.widget_place), style = MaterialTheme.typography.titleSmall)
                Choice(stringResource(R.string.widget_first_place), now == null) { picked = "" }
                widgetChoices(places, widgetPlace(setup)).forEach { p ->
                    Choice(p.name, now?.lat == p.lat && now.lon == p.lon) { picked = widgetSetup(p) }
                }
                Button(onClick = { onSave(picked) }, modifier = Modifier.fillMaxWidth()) { Text(stringResource(R.string.save)) }
            }
        }
    }

    @Composable
    private fun Choice(text: String, on: Boolean, onClick: () -> Unit) = Row(
        Modifier.fillMaxWidth().clickable(onClick = onClick), verticalAlignment = Alignment.CenterVertically,
    ) {
        RadioButton(selected = on, onClick = onClick)
        Text(text)
    }
}
