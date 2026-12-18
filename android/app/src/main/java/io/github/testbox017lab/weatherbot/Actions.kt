package io.github.testbox017lab.weatherbot

import android.content.Context
import android.content.res.Resources
import android.hardware.biometrics.BiometricManager
import android.hardware.biometrics.BiometricManager.Authenticators.BIOMETRIC_STRONG
import android.hardware.biometrics.BiometricManager.Authenticators.DEVICE_CREDENTIAL
import android.hardware.biometrics.BiometricPrompt
import android.os.CancellationSignal
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.SnackbarHostState
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalResources
import androidx.compose.ui.res.stringResource
import androidx.core.content.edit
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.launch
import kotlinx.coroutines.suspendCancellableCoroutine
import kotlin.coroutines.resume

/** Переключатель «подтверждать изменения отпечатком или PIN» (по умолчанию включён). */
object Security {
    private const val FILE = "settings"

    fun authRequired(ctx: Context) = ctx.getSharedPreferences(FILE, Context.MODE_PRIVATE).getBoolean("auth", true)

    fun setAuthRequired(ctx: Context, on: Boolean) =
        ctx.getSharedPreferences(FILE, Context.MODE_PRIVATE).edit { putBoolean("auth", on) }

    /** Отпечаток / лицо / PIN телефона. Без блокировки экрана проверять нечем — пропускаем. */
    suspend fun authenticate(ctx: Context, title: String): Boolean {
        val authenticators = BIOMETRIC_STRONG or DEVICE_CREDENTIAL
        val bm = ctx.getSystemService(BiometricManager::class.java)
        if (bm.canAuthenticate(authenticators) != BiometricManager.BIOMETRIC_SUCCESS) return true
        return suspendCancellableCoroutine { cont ->
            val cancel = CancellationSignal()
            cont.invokeOnCancellation { cancel.cancel() }
            BiometricPrompt.Builder(ctx)
                .setTitle(title)
                .setAllowedAuthenticators(authenticators)
                .build()
                .authenticate(cancel, ctx.mainExecutor, object : BiometricPrompt.AuthenticationCallback() {
                    override fun onAuthenticationSucceeded(result: BiometricPrompt.AuthenticationResult) {
                        if (cont.isActive) cont.resume(true)
                    }

                    override fun onAuthenticationError(code: Int, msg: CharSequence) {
                        if (cont.isActive) cont.resume(false)
                    }
                })
        }
    }
}

/** Ошибки изменений: текст для человека по коду из api.py. */
fun actionError(res: Resources, e: Throwable): String {
    if (e !is ApiException) return errorText(res, e)
    return when (e.message) {
        "read only" -> res.getString(R.string.err_read_only)
        "limit" -> res.getString(R.string.err_limit)
        "name taken" -> res.getString(R.string.err_name_taken)
        "bad name" -> res.getString(R.string.err_bad_name)
        "bad schedule" -> res.getString(R.string.err_bad_schedule)
        "bad condition" -> res.getString(R.string.err_bad_condition)
        "not found" -> res.getString(R.string.err_not_found)
        "timezone unavailable" -> res.getString(R.string.err_timezone)
        else -> errorText(res, e)
    }
}

internal class Pending(val question: String, val dangerous: Boolean, val action: suspend () -> String)

/**
 * Запуск изменения: подтверждение (опасное — дважды) → отпечаток/PIN, если включено → запрос к боту →
 * ответ бота в снекбаре → [onDone] (перезагрузить список). Возвращает функцию «спросить и сделать».
 */
class ActionRunner internal constructor(
    private val ask: (Pending) -> Unit,
) {
    fun run(question: String, dangerous: Boolean = false, action: suspend () -> String) =
        ask(Pending(question, dangerous, action))
}

@Composable
fun rememberActionRunner(snackbar: SnackbarHostState, onDone: () -> Unit): ActionRunner {
    val ctx = LocalContext.current
    val res = LocalResources.current
    val scope = rememberCoroutineScope()
    var pending by remember { mutableStateOf<Pending?>(null) }
    var secondStep by remember { mutableStateOf(false) }
    val runner = remember { ActionRunner { p -> secondStep = false; pending = p } }
    val authTitle = stringResource(R.string.auth_title)

    pending?.let { p ->
        AlertDialog(
            onDismissRequest = { pending = null },
            title = { Text(if (secondStep) stringResource(R.string.confirm_again) else p.question) },
            text = if (secondStep) ({ Text(p.question) }) else null,
            confirmButton = {
                TextButton(onClick = {
                    if (p.dangerous && !secondStep) {
                        secondStep = true
                    } else {
                        pending = null
                        execute(ctx, res, scope, snackbar, authTitle, p, onDone)
                    }
                }) { Text(stringResource(R.string.confirm_yes)) }
            },
            dismissButton = { TextButton(onClick = { pending = null }) { Text(stringResource(R.string.cancel)) } },
        )
    }
    return runner
}

private fun execute(
    ctx: Context, res: Resources, scope: CoroutineScope, snackbar: SnackbarHostState, authTitle: String,
    p: Pending, onDone: () -> Unit,
) {
    scope.launch {
        if (Security.authRequired(ctx) && !Security.authenticate(ctx, authTitle)) return@launch
        val text = try {
            p.action().replaceFirstChar { it.uppercase() }.also { onDone() }
        } catch (e: kotlinx.coroutines.CancellationException) {
            throw e
        } catch (e: Exception) {
            actionError(res, e)
        }
        snackbar.showSnackbar(text)
    }
}
