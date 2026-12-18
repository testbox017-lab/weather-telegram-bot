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
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.selection.selectable
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.HorizontalDivider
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
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalResources
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.unit.dp
import kotlinx.coroutines.launch

@Composable
fun SettingsTab(api: Api, conn: Connection, onLogout: () -> Unit, modifier: Modifier) {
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
        UpdateSection()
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
    var on by remember { mutableStateOf(Security.authRequired(ctx)) }
    Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
        Text(stringResource(R.string.settings_auth), Modifier.weight(1f))
        Switch(checked = on, onCheckedChange = { on = it; Security.setAuthRequired(ctx, it) })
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

@Composable
private fun UpdateSection() {
    val ctx = LocalContext.current
    val res = LocalResources.current
    val scope = rememberCoroutineScope()
    var busy by remember { mutableStateOf(false) }
    var status by remember { mutableStateOf<String?>(null) }
    var found by remember { mutableStateOf<String?>(null) }

    Text(stringResource(R.string.settings_updates), style = MaterialTheme.typography.titleMedium)
    Text(stringResource(R.string.app_version, BuildConfig.VERSION_NAME))
    if (busy) {
        CircularProgressIndicator()
    } else if (found != null) {
        Button(onClick = {
            val version = found ?: return@Button
            if (!Updater.ensureCanInstall(ctx)) {
                status = res.getString(R.string.update_allow)
                return@Button
            }
            busy = true
            status = res.getString(R.string.update_downloading)
            scope.launch {
                status = try {
                    Updater.install(ctx, Updater.download(ctx, version))
                    null
                } catch (e: kotlinx.coroutines.CancellationException) {
                    throw e
                } catch (e: Updater.NotReady) {
                    res.getString(R.string.update_building)
                } catch (e: Updater.BadHash) {
                    res.getString(R.string.update_bad_hash)
                } catch (e: Exception) {
                    errorText(res, e)
                } finally {
                    busy = false
                }
            }
        }) { Text(stringResource(R.string.update_install)) }
    } else {
        Button(onClick = {
            busy = true
            status = res.getString(R.string.update_checking)
            scope.launch {
                status = try {
                    val latest = Updater.latest()
                    if (latest != null && Updater.isNewer(latest, BuildConfig.VERSION_NAME)) {
                        found = latest
                        res.getString(R.string.update_found, latest)
                    } else {
                        res.getString(R.string.update_latest)
                    }
                } catch (e: kotlinx.coroutines.CancellationException) {
                    throw e
                } catch (e: Exception) {
                    errorText(res, e)
                } finally {
                    busy = false
                }
            }
        }) { Text(stringResource(R.string.check_updates)) }
    }
    status?.let { Text(it) }
}
