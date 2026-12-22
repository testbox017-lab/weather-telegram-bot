package io.github.testbox017lab.weatherbot

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.Button
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.material3.pulltorefresh.PullToRefreshBox
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableLongStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalResources
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.dp
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.compose.LifecycleResumeEffect
import androidx.lifecycle.compose.LocalLifecycleOwner
import android.content.res.Resources
import android.os.SystemClock
import kotlinx.coroutines.flow.drop
import java.io.IOException
import java.time.Instant
import java.time.LocalDate
import java.time.ZoneId
import java.time.format.DateTimeFormatter
import java.time.format.FormatStyle

/** Понятный текст ошибки: телефон не узнан / лимит Funnel / Funnel выключен / нет связи / прочее. */
fun errorText(res: Resources, e: Throwable): String = when {
    e is ApiException && e.code == 401 -> res.getString(R.string.err_unauthorized)
    e is ApiException && e.code == 429 -> res.getString(R.string.err_too_many)
    e is ApiException && e.code == 403 && e.message == "funnel disabled" -> res.getString(R.string.err_funnel_off)
    e is IOException -> res.getString(R.string.err_network)
    else -> res.getString(R.string.err_other, e.message ?: e.javaClass.simpleName)
}

private sealed interface Load<out T> {
    data object Loading : Load<Nothing>
    data class Ok<T>(val value: T, val at: Long) : Load<T>
    data class Failed(val error: Throwable) : Load<Nothing>
}

/** Данные старше этого перечитываются при возврате в приложение и по push. */
private const val STALE_MS = 60_000L

/**
 * Загрузка с экраном ожидания, ошибкой с кнопкой «Повторить», обновлением жестом вниз и строкой «Обновлено в …».
 * [key] — при его смене данные грузятся заново. При возврате в приложение и по push данные старше минуты
 * перечитываются сами; [live] — по push сразу (лента). Не удалось обновить — остаются прежние с пометкой, а на
 * только что открытом экране — последний ответ бота, сохранённый на телефоне.
 */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun <T> Loader(
    api: Api,
    key: Any?,
    load: suspend (Api) -> T,
    live: Boolean = false,
    content: @Composable (T) -> Unit,
) {
    val res = LocalResources.current
    val lifecycle = LocalLifecycleOwner.current.lifecycle
    var state by remember(key) { mutableStateOf<Load<T>>(Load.Loading) }
    var refreshing by remember(key) { mutableStateOf(false) }
    var attempt by remember(key) { mutableIntStateOf(0) }
    var loadedAt by remember(key) { mutableLongStateOf(0L) }          // elapsedRealtime, 0 — перечитать
    var failure by remember(key) { mutableStateOf<Throwable?>(null) }  // последнее обновление не удалось
    LaunchedEffect(key, attempt) {
        if (state is Load.Loading) {
            val phone = api.saved()
            try {
                state = Load.Ok(load(phone), phone.savedAt)
                refreshing = true       // показали сохранённое, спрашиваем бота
            } catch (e: kotlinx.coroutines.CancellationException) {
                throw e
            } catch (_: Exception) {    // ещё не сохраняли или формат уже другой — ждём бота
            }
        }
        try {
            state = Load.Ok(load(api), System.currentTimeMillis())
            loadedAt = SystemClock.elapsedRealtime()
            failure = null
        } catch (e: kotlinx.coroutines.CancellationException) {
            throw e
        } catch (e: Exception) {
            if (state is Load.Ok) failure = e else state = Load.Failed(e)
        }
        refreshing = false
    }
    fun stale() = loadedAt == 0L || SystemClock.elapsedRealtime() - loadedAt > STALE_MS
    LifecycleResumeEffect(key) {
        if (state !is Load.Loading && stale()) attempt++
        onPauseOrDispose {}
    }
    LaunchedEffect(key) {
        Live.pushes.drop(1).collect {
            // в фоне сеть не трогаем: перечитаем при возврате
            if (!lifecycle.currentState.isAtLeast(Lifecycle.State.RESUMED)) loadedAt = 0L
            else if (live || stale()) attempt++
        }
    }
    PullToRefreshBox(
        isRefreshing = refreshing,
        onRefresh = { refreshing = true; attempt++ },
        modifier = Modifier.fillMaxSize(),
    ) {
        when (val s = state) {
            is Load.Loading -> Box(Modifier.fillMaxSize(), contentAlignment = Alignment.Center) {
                CircularProgressIndicator()
            }
            is Load.Failed -> Column(
                Modifier.fillMaxSize().padding(24.dp),
                verticalArrangement = Arrangement.spacedBy(16.dp, Alignment.CenterVertically),
                horizontalAlignment = Alignment.CenterHorizontally,
            ) {
                Text(errorText(res, s.error), textAlign = TextAlign.Center)
                Button(onClick = { state = Load.Loading; attempt++ }) { Text(stringResource(R.string.retry)) }
            }
            is Load.Ok -> Column(Modifier.fillMaxSize()) {
                val at = stringResource(R.string.updated_at, timeText(s.at))
                Text(
                    failure?.let { "⚠️ $at · " + errorText(res, it) } ?: at,
                    Modifier.padding(horizontal = 16.dp, vertical = 4.dp),
                    style = MaterialTheme.typography.bodySmall,
                    color = if (failure != null) MaterialTheme.colorScheme.error else MaterialTheme.colorScheme.onSurfaceVariant,
                )
                Box(Modifier.weight(1f)) { content(s.value) }
            }
        }
    }
}

/** «14:30», не сегодня — ещё и с датой: сохранённые данные могут быть вчерашними. */
private fun timeText(at: Long): String {
    val t = Instant.ofEpochMilli(at).atZone(ZoneId.systemDefault())
    return t.format(
        if (t.toLocalDate() == LocalDate.now()) DateTimeFormatter.ofLocalizedTime(FormatStyle.SHORT)
        else DateTimeFormatter.ofLocalizedDateTime(FormatStyle.SHORT)
    )
}

@Composable
fun EmptyText(text: String) {
    // Прокрутка нужна, чтобы и пустой экран обновлялся жестом вниз.
    Column(
        Modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(24.dp),
        verticalArrangement = Arrangement.Center,
        horizontalAlignment = Alignment.CenterHorizontally,
    ) {
        Text(text, textAlign = TextAlign.Center, style = MaterialTheme.typography.bodyLarge)
    }
}
