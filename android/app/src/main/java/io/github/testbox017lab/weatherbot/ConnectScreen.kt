package io.github.testbox017lab.weatherbot

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.safeDrawingPadding
import androidx.compose.material3.Button
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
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
import com.journeyapps.barcodescanner.ScanContract
import com.journeyapps.barcodescanner.ScanOptions
import kotlinx.coroutines.launch

/** Первый запуск: QR-код из /app add → обмен токена на постоянный (/link) → проверка через /api/v1/me → сохранить. */
@Composable
fun ConnectScreen(onConnected: (Connection) -> Unit) {
    val res = LocalResources.current
    val scope = rememberCoroutineScope()
    var busy by remember { mutableStateOf(false) }
    var error by remember { mutableStateOf<String?>(null) }
    val prompt = stringResource(R.string.connect_scan_prompt)

    val scanner = androidx.activity.compose.rememberLauncherForActivityResult(ScanContract()) { result ->
        val text = result.contents ?: return@rememberLauncherForActivityResult
        val c = Connection.fromQr(text)
        if (c == null) {
            error = res.getString(
                if (BuildConfig.FUNNEL && Connection.qrWithoutFunnel(text)) R.string.connect_no_funnel
                else R.string.connect_bad_qr
            )
            return@rememberLauncherForActivityResult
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

    Surface(Modifier.fillMaxSize()) {
        Column(
            Modifier.safeDrawingPadding().padding(24.dp),
            verticalArrangement = Arrangement.spacedBy(20.dp, Alignment.CenterVertically),
            horizontalAlignment = Alignment.CenterHorizontally,
        ) {
            Text(stringResource(R.string.connect_title), style = MaterialTheme.typography.headlineSmall)
            Text(stringResource(R.string.connect_text), style = MaterialTheme.typography.bodyLarge)
            if (busy) {
                CircularProgressIndicator()
                Text(stringResource(R.string.connecting))
            } else {
                Button(onClick = {
                    scanner.launch(
                        ScanOptions()
                            .setDesiredBarcodeFormats(ScanOptions.QR_CODE)
                            .setOrientationLocked(true)
                            .setBeepEnabled(false)
                            .setPrompt(prompt)
                    )
                }) { Text(stringResource(R.string.connect_scan)) }
            }
            error?.let { Text(it, color = MaterialTheme.colorScheme.error) }
        }
    }
}
