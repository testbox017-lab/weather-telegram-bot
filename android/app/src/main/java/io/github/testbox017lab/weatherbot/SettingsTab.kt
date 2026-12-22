package io.github.testbox017lab.weatherbot

import android.app.LocaleManager
import android.os.LocaleList
import androidx.activity.compose.LocalActivity
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.relocation.BringIntoViewRequester
import androidx.compose.foundation.relocation.bringIntoViewRequester
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.selection.selectable
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.RadioButton
import androidx.compose.material3.Switch
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.runtime.withFrameNanos
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalResources
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.unit.dp
import kotlinx.coroutines.launch

@Composable
fun SettingsTab(
    api: Api, conn: Connection, onLogout: () -> Unit, modifier: Modifier,
    showUpdates: Boolean = false, onUpdatesShown: () -> Unit = {},
) {
    var confirmLogout by remember { mutableStateOf(false) }
    val activity = LocalActivity.current
    Column(
        modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(16.dp),
        verticalArrangement = Arrangement.spacedBy(12.dp),
    ) {
        ConnectionSection(api, conn)
        AuthSwitch()
        HorizontalDivider()
        NotificationsSection()
        HorizontalDivider()
        LanguageSection()
        HorizontalDivider()
        UpdateSection(showUpdates, onUpdatesShown)
        HorizontalDivider()
        Text(stringResource(R.string.settings_exit), style = MaterialTheme.typography.titleMedium)
        // Закрыть: приложение уходит и из списка недавних, телефон остаётся подключённым (push приходят).
        Button(onClick = { activity?.finishAndRemoveTask() }, modifier = Modifier.fillMaxWidth()) {
            Text(stringResource(R.string.exit_close))
        }
        OutlinedButton(onClick = { confirmLogout = true }, modifier = Modifier.fillMaxWidth()) {
            Text(stringResource(R.string.settings_logout))
        }
        Text(stringResource(R.string.exit_hint), style = MaterialTheme.typography.bodySmall)
    }
    if (confirmLogout) {
        AlertDialog(
            onDismissRequest = { confirmLogout = false },
            title = { Text(stringResource(R.string.logout_confirm_title)) },
            text = { Text(stringResource(R.string.logout_confirm_text)) },
            confirmButton = {
                TextButton(onClick = { confirmLogout = false; onLogout() }) { Text(stringResource(R.string.logout_yes)) }
            },
            dismissButton = {
                TextButton(onClick = { confirmLogout = false }) { Text(stringResource(R.string.cancel)) }
            },
        )
    }
}

@Composable
private fun ConnectionSection(api: Api, conn: Connection) {
    val res = LocalResources.current
    var me by remember { mutableStateOf<Me?>(null) }
    var error by remember { mutableStateOf<String?>(null) }
    LaunchedEffect(conn) {
        try {
            me = api.me()
        } catch (e: kotlinx.coroutines.CancellationException) {
            throw e
        } catch (e: Exception) {
            error = errorText(res, e)
        }
    }
    Text(stringResource(R.string.settings_connection), style = MaterialTheme.typography.titleMedium)
    Text(stringResource(R.string.settings_server, conn.url.substringAfter("://")))
    me?.let {
        Text(stringResource(R.string.settings_device, it.device))
        Text(stringResource(if (it.level == "full") R.string.settings_level_full else R.string.settings_level_read))
        if (it.level != "full") Text(stringResource(R.string.settings_level_hint), style = MaterialTheme.typography.bodySmall)
        Text(stringResource(R.string.settings_bot_version, it.botVersion))
        Text(stringResource(if (it.push) R.string.settings_push_on else R.string.settings_push_off))
    }
    error?.let { Text(it, color = MaterialTheme.colorScheme.error) }
}

/** Уведомления: общий выключатель (бот перестаёт слать push) и виды; каналы со звуком — в настройках Android. */
@Composable
private fun NotificationsSection() {
    val ctx = LocalContext.current
    val scope = rememberCoroutineScope()
    var on by remember { mutableStateOf(Push.enabled(ctx)) }
    Text(stringResource(R.string.settings_notifications), style = MaterialTheme.typography.titleMedium)
    Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
        Text(stringResource(R.string.settings_push_enabled), Modifier.weight(1f))
        Switch(checked = on, onCheckedChange = { v -> on = v; scope.launch { Push.setEnabled(ctx, v) } })
    }
    if (on) {
        Push.KINDS.filter { it != "test" }.forEach { kind -> KindSwitch(kind) }
    } else {
        Text(stringResource(R.string.settings_push_disabled_hint), style = MaterialTheme.typography.bodySmall)
    }
    TextButton(onClick = {
        ctx.startActivity(
            android.content.Intent(android.provider.Settings.ACTION_APP_NOTIFICATION_SETTINGS)
                .putExtra(android.provider.Settings.EXTRA_APP_PACKAGE, ctx.packageName),
        )
    }) { Text(stringResource(R.string.settings_android_notifications)) }
}

@Composable
private fun KindSwitch(kind: String) {
    val ctx = LocalContext.current
    var on by remember(kind) { mutableStateOf(Push.kindEnabled(ctx, kind)) }
    Row(Modifier.fillMaxWidth().padding(start = 16.dp), verticalAlignment = Alignment.CenterVertically) {
        Text(stringResource(Push.channelName(kind)), Modifier.weight(1f))
        Switch(checked = on, onCheckedChange = { on = it; Push.setKindEnabled(ctx, kind, it) })
    }
}

@Composable
private fun AuthSwitch() {
    val ctx = LocalContext.current
    val scope = rememberCoroutineScope()
    val title = stringResource(R.string.auth_title)
    var on by remember { mutableStateOf(Security.authRequired(ctx)) }
    Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
        Text(stringResource(R.string.settings_auth), Modifier.weight(1f))
        Switch(checked = on, onCheckedChange = { v ->
            scope.launch {
                // выключить защиту можно только по отпечатку или PIN
                if (v || Security.authenticate(ctx, title)) {
                    on = v
                    Security.setAuthRequired(ctx, v)
                }
            }
        })
    }
}

/** Язык самого приложения (Android 13+: LocaleManager). Язык прогнозов — в боте, /language. */
@Composable
private fun LanguageSection() {
    val ctx = LocalContext.current
    val lm = remember { ctx.getSystemService(LocaleManager::class.java) }
    val current = remember { lm.applicationLocales.toLanguageTags().substringBefore('-') }
    val options = listOf(
        "" to stringResource(R.string.lang_system),
        "ru" to "Русский",
        "uk" to "Українська",
        "en" to "English",
    )
    Text(stringResource(R.string.settings_language), style = MaterialTheme.typography.titleMedium)
    options.forEach { (tag, label) ->
        Row(
            Modifier.fillMaxWidth().selectable(selected = current == tag, onClick = {
                lm.applicationLocales = if (tag.isEmpty()) LocaleList.getEmptyLocaleList() else LocaleList.forLanguageTags(tag)
            }).padding(vertical = 4.dp),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            RadioButton(selected = current == tag, onClick = null)
            Text(label, Modifier.padding(start = 12.dp))
        }
    }
    Text(stringResource(R.string.settings_language_note), style = MaterialTheme.typography.bodySmall)
}

/** Проверка и установка новой версии. [start] — открыли с карточки «доступна версия»: показать раздел и проверить. */
@Composable
private fun UpdateSection(start: Boolean, onStarted: () -> Unit) {
    val ctx = LocalContext.current
    val res = LocalResources.current
    val scope = rememberCoroutineScope()
    val view = remember { BringIntoViewRequester() }
    var busy by remember { mutableStateOf(false) }
    var status by remember { mutableStateOf<String?>(null) }
    var found by remember { mutableStateOf<String?>(null) }
    var progress by remember { mutableStateOf<Pair<Long, Long>?>(null) }  // скачано и всего, байт

    /** Шаг с «занято», текстом итога и понятной ошибкой. */
    fun step(text: Int, action: suspend () -> String?) {
        busy = true
        status = res.getString(text)
        scope.launch {
            status = try {
                action()
            } catch (e: kotlinx.coroutines.CancellationException) {
                throw e
            } catch (_: Updater.NotReady) {
                res.getString(R.string.update_building)
            } catch (_: Updater.BadHash) {
                res.getString(R.string.update_bad_hash)
            } catch (e: Exception) {
                updateError(res, e)
            } finally {
                busy = false
                progress = null
            }
        }
    }

    fun check() = step(R.string.update_checking) {
        val latest = Updater.latest()
        if (latest != null && Updater.isNewer(latest, BuildConfig.VERSION_NAME)) {
            found = latest
            res.getString(R.string.update_found, BuildConfig.VERSION_NAME, latest)
        } else {
            res.getString(R.string.update_latest)
        }
    }

    LaunchedEffect(start) {
        if (start) {
            check()
            withFrameNanos {}  // раздел ещё не размещён на экране — прокручивать некуда
            view.bringIntoView()
            onStarted()
        }
    }
    LaunchedEffect(found) {  // появилась кнопка «Скачать и установить» — показать и её
        if (found != null) {
            withFrameNanos {}
            view.bringIntoView()
        }
    }

    Column(Modifier.bringIntoViewRequester(view), verticalArrangement = Arrangement.spacedBy(12.dp)) {
        Text(stringResource(R.string.settings_updates), style = MaterialTheme.typography.titleMedium)
        Text(stringResource(R.string.app_version, BuildConfig.VERSION_NAME))
        val p = progress
        if (p != null && p.second > 0) {
            LinearProgressIndicator(progress = { p.first.toFloat() / p.second }, modifier = Modifier.fillMaxWidth())
            Text(stringResource(R.string.update_progress, p.first / 1e6, p.second / 1e6, (100 * p.first / p.second).toInt()))
        } else if (busy) {
            CircularProgressIndicator()
        }
        val version = found
        if (version != null) {
            Button(enabled = !busy, onClick = {
                if (!Updater.ensureCanInstall(ctx)) {
                    status = res.getString(R.string.update_allow)
                } else step(R.string.update_downloading) {
                    Updater.install(ctx, Updater.download(ctx, version) { done, total -> progress = done to total })
                    res.getString(R.string.update_confirm)
                }
            }) { Text(stringResource(R.string.update_install)) }
        } else {
            Button(enabled = !busy, onClick = { check() }) { Text(stringResource(R.string.check_updates)) }
        }
        status?.let { Text(it) }
    }
}

/** GitHub недоступен — это не «нет связи с ботом». */
private fun updateError(res: android.content.res.Resources, e: Exception) =
    if (e is java.io.IOException) res.getString(R.string.update_no_network) else errorText(res, e)
