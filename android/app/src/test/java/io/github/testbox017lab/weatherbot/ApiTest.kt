package io.github.testbox017lab.weatherbot

import kotlinx.coroutines.TimeoutCancellationException
import kotlinx.coroutines.runBlocking
import kotlinx.coroutines.withTimeout
import mockwebserver3.MockResponse
import mockwebserver3.MockWebServer
import mockwebserver3.SocketEffect
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertThrows
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test
import java.io.IOException
import java.util.concurrent.TimeUnit

/** Сеть приложения на настоящем HTTP-сервере в тесте. */
class ApiTest {
    private val server = MockWebServer()
    private lateinit var conn: Connection

    @Before
    fun start() {
        server.start()
        conn = Connection(server.url("/").toString().trimEnd('/'), "tok")
        Live.rejected.value = null
    }

    @After
    fun stop() = server.close()

    private fun answer(code: Int, body: String) = server.enqueue(MockResponse(code = code, body = body))
    private fun dropped() = server.enqueue(MockResponse.Builder().onRequestBody(SocketEffect.CloseSocket()).build())

    @Test
    fun requestCarriesToken() = runBlocking {
        answer(200, """{"places":[{"name":"Бахмач","lat":51.18,"lon":32.83}],"recent":[],"last":null}""")
        assertEquals("Бахмач", Api(conn).places().saved.single().name)
        val r = server.takeRequest()
        assertEquals("/api/v1/places", r.target)
        assertEquals("Bearer tok", r.headers["Authorization"])
    }

    @Test
    fun unknownTokenIsReported() {
        answer(401, """{"error":"unauthorized"}""")
        val e = assertThrows(ApiException::class.java) { runBlocking { Api(conn).places() } }
        assertEquals(401, e.code)
        assertEquals(conn, Live.rejected.value)
    }

    @Test
    fun otherErrorsKeepConnection() {
        answer(500, "oops")
        assertThrows(ApiException::class.java) { runBlocking { Api(conn).places() } }
        answer(401, "<html>чужая страница</html>")
        assertThrows(ApiException::class.java) { runBlocking { Api(conn).places() } }
        assertNull(Live.rejected.value)
    }

    @Test
    fun changeIsNeverSentTwice() {
        // соединение из пула, которое сервер рвёт посреди запроса: изменение не повторяется
        answer(200, "{}")
        dropped()
        answer(200, """{"ok":true,"message":"второй раз"}""")
        runBlocking { Api(conn).alerts() }
        assertThrows(IOException::class.java) { runBlocking { Api(conn).toggleAlert(1, "frost") } }
        assertEquals(2, server.requestCount)
    }

    @Test
    fun linkIsRepeatedOnceWhenAnswerIsLost() = runBlocking {
        dropped()
        answer(200, """{"ok":true,"token":"permanent"}""")
        assertEquals("permanent", Api(conn).link().token)
        assertEquals(2, server.requestCount)
    }

    @Test
    fun timeoutReallyStopsRequest() {
        server.enqueue(MockResponse.Builder().body("{}").headersDelay(8, TimeUnit.SECONDS).build())
        val started = System.nanoTime()
        assertThrows(TimeoutCancellationException::class.java) {
            runBlocking { withTimeout(500) { Api(conn).widget() } }
        }
        assertTrue((System.nanoTime() - started) / 1_000_000 < 4_000)
    }
}
