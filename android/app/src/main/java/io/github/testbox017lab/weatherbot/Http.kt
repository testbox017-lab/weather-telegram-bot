package io.github.testbox017lab.weatherbot

import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.suspendCancellableCoroutine
import okhttp3.Call
import okhttp3.Callback
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.Response
import java.io.IOException
import java.util.concurrent.TimeUnit

/**
 * Сеть приложения. Запрос идёт через enqueue и по-настоящему прерывается при отмене корутины (ушли с экрана,
 * withTimeout в виджете). Общий срок у каждого запроса свой. POST сам не повторяется: OkHttp иначе пробует другие
 * адреса сервера и мог бы сделать одно изменение дважды.
 */
object Http {
    private val client = OkHttpClient.Builder().connectTimeout(10, TimeUnit.SECONDS).readTimeout(60, TimeUnit.SECONDS).build()

    /** Выполнить запрос; [read] читает ответ в сетевом потоке. [timeout] — секунд на всё вместе с чтением. */
    suspend fun <T> call(request: Request, timeout: Long, redirects: Boolean = true, read: (Response) -> T): T {
        val call = client.newBuilder()
            .callTimeout(timeout, TimeUnit.SECONDS)
            .followRedirects(redirects)
            .retryOnConnectionFailure(request.method != "POST")
            .build()
            .newCall(request)
        return suspendCancellableCoroutine { cont ->
            cont.invokeOnCancellation { call.cancel() }
            call.enqueue(object : Callback {
                override fun onFailure(call: Call, e: IOException) = cont.resumeWith(Result.failure(e))
                override fun onResponse(call: Call, response: Response) =
                    cont.resumeWith(runCatching { response.use(read) })
            })
        }
    }
}

/** События для открытого экрана, которые приходят не от нажатий. */
object Live {
    /** Подключение, которое бот больше не узнаёт (401): приложение показывает экран подключения. */
    val rejected = MutableStateFlow<Connection?>(null)

    /** Растёт с каждым push — открытый экран перечитывает данные. */
    val pushes = MutableStateFlow(0)

    fun pushed() = pushes.update { it + 1 }
}
