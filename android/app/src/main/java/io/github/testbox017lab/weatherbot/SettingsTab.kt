package io.github.testbox017lab.weatherbot

import android.Manifest
import android.app.LocaleManager
import android.content.Intent
import android.content.pm.PackageManager
import android.os.LocaleList
import android.provider.Settings
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Switch
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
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
import androidx.lifecycle.compose.LifecycleResumeEffect
import kotlinx.coroutines.launch

/**
 * «⚙️ Ещё». Порядок разделов единый для приложений всех ботов (образец — «Монитор»): разделы бота,
 * подключение, push, отпечаток, язык, обновление приложения, выход.
 */
@Composable
fun SettingsTab(api: Api, conn: Connection, modifier: Modifier, onExit: () -> Unit) {
    val res = LocalResources.current
    var me by remember { mutableStateOf<Me?>(null) }
    var error by remember { mutableStateOf<String?>(null) }
    var tries by remember { mutableIntStateOf(0) }
    var askLang by remember { mutableStateOf(false) }
    // Без общей загрузки: уведомления, язык и обновление приложения нужны и без связи с ботом
    LaunchedEffect(conn, tries) {
        error = null
        try {
            me = api.me()
        } catch (e: kotlinx.coroutines.CancellationException) {
            throw e
        } catch (e: Exception) {
            error = errorText(res, e)
        }
    }
    Column(
        modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(12.dp),
        verticalArrangement = Arrangement.spacedBy(10.dp),
    ) {
        Text(stringResource(R.string.settings_server, conn.url))
        me?.let {
            Text(stringResource(R.string.settings_device, it.device))
            Text(stringResource(if (it.level == "full") R.string.settings_level_full else R.string.settings_level_read))
            if (it.level != "full") Text(stringResource(R.string.settings_level_hint), style = MaterialTheme.typography.bodySmall)
            Text(stringResource(R.string.settings_bot_version, it.botVersion))
        }
        error?.let {
            Text(it, color = MaterialTheme.colorScheme.error)
            OutlinedButton(onClick = { tries++ }) { Text(stringResource(R.string.conn_retry)) }
        }
        PushSection(me)
        AuthSwitch()
        OutlinedButton(onClick = { askLang = true }, modifier = Modifier.fillMaxWidth()) {
            Text(stringResource(R.string.settings_language))
        }
        UpdateCard(ready = me != null || error != null)
        Button(onClick = onExit, modifier = Modifier.fillMaxWidth()) { Text(stringResource(R.string.exit)) }
    }
    if (askLang) LanguageDialog { askLang = false }
}

/** «🔔 Push-уведомления»: состояние, включить/выключить, звук, «только предупреждения» и виды. */
@Composable
private fun PushSection(me: Me?) {
    val ctx = LocalContext.current
    val scope = rememberCoroutineScope()
    fun permitted() = ctx.checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS) == PackageManager.PERMISSION_GRANTED
    fun openSettings() = ctx.startActivity(
        Intent(Settings.ACTION_APP_NOTIFICATION_SETTINGS).putExtra(Settings.EXTRA_APP_PACKAGE, ctx.packageName)
    )
    val kinds = Push.KINDS.filter { it != "test" }
    var wanted by remember { mutableStateOf(Push.enabled(ctx)) }
    var permOk by remember { mutableStateOf(permitted()) }
    var off by remember { mutableStateOf(kinds.filterNot { Push.kindEnabled(ctx, it) }.toSet()) }
    LifecycleResumeEffect(Unit) {  // разрешение могли поменять в настройках Android
        permOk = permitted()
        onPauseOrDispose {}
    }
    fun set(on: Boolean) {
        wanted = on
        scope.launch { Push.setEnabled(ctx, on) }
    }
    val ask = rememberLauncherForActivityResult(ActivityResultContracts.RequestPermission()) { granted ->
        permOk = granted
        // запретили раньше — Android больше не спрашивает, разрешить можно только в настройках
        if (granted) set(true) else openSettings()
    }
    fun setOff(new: Set<String>) {
        kinds.forEach { Push.setKindEnabled(ctx, it, it !in new) }
        off = new
    }
    val state = when {
        !wanted -> R.string.push_off_user
        !permOk -> R.string.push_no_perm
        me != null && !me.push -> R.string.push_off_server
        else -> R.string.push_on
    }
    Column(Modifier.fillMaxWidth(), verticalArrangement = Arrangement.spacedBy(8.dp)) {
        Text(stringResource(R.string.push_section))
        Text(stringResource(state), style = MaterialTheme.typography.bodySmall)
        if (!wanted || !permOk) {
            Button(onClick = { if (permOk) set(true) else ask.launch(Manifest.permission.POST_NOTIFICATIONS) }) {
                Text(stringResource(R.string.push_enable))
            }
            return@Column
        }
        Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            OutlinedButton(onClick = { set(false) }) { Text(stringResource(R.string.push_disable)) }
            OutlinedButton(onClick = ::openSettings) { Text(stringResource(R.string.push_sound)) }
        }
        val quiet = (kinds - "alert").toSet()
        SwitchRow(stringResource(R.string.push_only), off == quiet, stringResource(R.string.push_only_hint)) {
            setOff(if (it) quiet else emptySet())
        }
        Text(stringResource(R.string.push_kinds), style = MaterialTheme.typography.titleSmall)
        Text(stringResource(R.string.push_kinds_hint), style = MaterialTheme.typography.bodySmall)
        kinds.forEach { kind ->
            SwitchRow("${Push.icon(kind)} ${stringResource(Push.channelName(kind))}", kind !in off) {
                setOff(if (it) off - kind else off + kind)
            }
        }
    }
}

@Composable
private fun SwitchRow(text: String, on: Boolean, hint: String? = null, onChange: (Boolean) -> Unit) {
    Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
        Column(Modifier.weight(1f)) {
            Text(text)
            hint?.let { Text(it, style = MaterialTheme.typography.bodySmall) }
        }
        Switch(checked = on, onCheckedChange = onChange)
    }
}

@Composable
private fun AuthSwitch() {
    val ctx = LocalContext.current
    val scope = rememberCoroutineScope()
    val title = stringResource(R.string.auth_title)
    var on by remember { mutableStateOf(Security.authRequired(ctx)) }
    SwitchRow(stringResource(R.string.settings_auth), on, stringResource(R.string.settings_auth_hint)) { v ->
        scope.launch {
            // выключить защиту можно только по отпечатку или PIN
            if (v || Security.authenticate(ctx, title)) {
                on = v
                Security.setAuthRequired(ctx, v)
            }
        }
    }
}

/** Язык самого приложения (Android 13+: LocaleManager). Язык прогнозов — в боте, /language. */
@Composable
private fun LanguageDialog(onDone: () -> Unit) {
    val ctx = LocalContext.current
    val lm = remember { ctx.getSystemService(LocaleManager::class.java) }
    val current = remember { lm.applicationLocales.toLanguageTags().substringBefore('-') }
    val options = listOf("" to stringResource(R.string.lang_system), "ru" to "Русский", "uk" to "Українська", "en" to "English")
    AlertDialog(
        onDismissRequest = onDone,
        title = { Text(stringResource(R.string.settings_language_title)) },
        text = {
            Column {
                options.forEach { (tag, label) ->
                    TextButton(modifier = Modifier.fillMaxWidth(), onClick = {
                        lm.applicationLocales = if (tag.isEmpty()) LocaleList.getEmptyLocaleList() else LocaleList.forLanguageTags(tag)
                        onDone()
                    }) { Text((if (current == tag) "✓ " else "") + label) }
                }
                Text(stringResource(R.string.settings_language_note), style = MaterialTheme.typography.bodySmall)
            }
        },
        confirmButton = { TextButton(onClick = onDone) { Text(stringResource(R.string.cancel)) } },
    )
}
