package io.github.testbox017lab.weatherbot

import android.content.ClipboardManager
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.PickVisualMediaRequest
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.safeDrawingPadding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.Button
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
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
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.dp
import com.journeyapps.barcodescanner.ScanContract
import com.journeyapps.barcodescanner.ScanOptions
import kotlinx.coroutines.launch

/**
 * Первый запуск: QR-код или ссылка из /app add → обмен токена на постоянный (/link) → сохранить.
 * Способы: камера; «📋 Вставить ссылку» (ссылка под QR, если бот прислал его на этот же телефон);
 * «🖼 QR из фото» (снимок экрана); нажатие на ссылку weatherbot://link (приходит как [pending]).
 * [rejected] — бот перестал узнавать телефон: показываем причину. Все идут через одну функцию connect — проверки одинаковые.
 */
@Composable
fun ConnectScreen(
    rejected: Boolean = false, pending: String? = null, onPendingUsed: () -> Unit = {}, onConnected: (Connection) -> Unit,
) {
    val ctx = LocalContext.current
    val res = LocalResources.current
    val scope = rememberCoroutineScope()
    var busy by remember { mutableStateOf(false) }
    var error by remember { mutableStateOf(if (rejected) res.getString(R.string.err_unauthorized) else null) }
    val prompt = stringResource(R.string.connect_scan_prompt)

    fun connect(raw: String) {
        val c = Connection.parse(raw)
        if (c == null) {
            error = res.getString(
                if (BuildConfig.FUNNEL && Connection.qrWithoutFunnel(raw)) R.string.connect_no_funnel
                else R.string.connect_bad_qr
            )
            return
        }
        busy = true
        error = null
        scope.launch {
            try {
                // токен из QR — сразу на постоянный, QR в чате удаляется; удачный обмен уже проверил связь
                val linked = Api(c).link()
                if (linked.token == c.token) Api(c).me()   // старый бот без /link — проверяем как раньше
                onConnected(linked)
            } catch (e: kotlinx.coroutines.CancellationException) {
                throw e
            } catch (e: Exception) {
                error = errorText(res, e)
            } finally {
                busy = false
            }
        }
    }

    LaunchedEffect(pending) {
        if (pending != null) {
            onPendingUsed()
            connect(pending)
        }
    }

    val scanner = rememberLauncherForActivityResult(ScanContract()) { result ->
        result.contents?.let { connect(it) }
    }

    val picker = rememberLauncherForActivityResult(ActivityResultContracts.PickVisualMedia()) { uri ->
        if (uri == null) return@rememberLauncherForActivityResult
        busy = true
        error = null
        scope.launch {
            val text = QrImage.decode(ctx, uri)
            busy = false
            if (text == null) error = res.getString(R.string.connect_no_qr_in_photo) else connect(text)
        }
    }

    fun paste() {
        val clip = ctx.getSystemService(ClipboardManager::class.java)?.primaryClip
        val text = (0 until (clip?.itemCount ?: 0))
            .joinToString("\n") { clip!!.getItemAt(it).coerceToText(ctx).toString() }
        if (Connection.linkParams(text) == null) error = res.getString(R.string.connect_no_link) else connect(text)
    }

    Surface(Modifier.fillMaxSize()) {
        Column(
            Modifier.safeDrawingPadding().verticalScroll(rememberScrollState()).padding(24.dp),
            verticalArrangement = Arrangement.spacedBy(16.dp, Alignment.CenterVertically),
            horizontalAlignment = Alignment.CenterHorizontally,
        ) {
            Text(stringResource(R.string.connect_title), style = MaterialTheme.typography.headlineSmall)
            Text(stringResource(R.string.connect_text), style = MaterialTheme.typography.bodyLarge)
            if (busy) {
                CircularProgressIndicator()
                Text(stringResource(R.string.connecting))
            } else {
                Button(modifier = Modifier.fillMaxWidth(), onClick = {
                    scanner.launch(
                        ScanOptions()
                            .setDesiredBarcodeFormats(ScanOptions.QR_CODE)
                            .setOrientationLocked(true)
                            .setBeepEnabled(false)
                            .setPrompt(prompt)
                    )
                }) { Text(stringResource(R.string.connect_scan)) }
                Text(
                    stringResource(R.string.connect_same_phone),
                    style = MaterialTheme.typography.bodyMedium,
                    textAlign = TextAlign.Center,
                )
                OutlinedButton(onClick = { paste() }, modifier = Modifier.fillMaxWidth()) { Text(stringResource(R.string.connect_paste)) }
                OutlinedButton(modifier = Modifier.fillMaxWidth(), onClick = {
                    picker.launch(PickVisualMediaRequest(ActivityResultContracts.PickVisualMedia.ImageOnly))
                }) { Text(stringResource(R.string.connect_photo)) }
            }
            error?.let { Text(it, color = MaterialTheme.colorScheme.error) }
        }
    }
}
