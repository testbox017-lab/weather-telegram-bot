package io.github.testbox017lab.weatherbot

import android.util.Base64
import okhttp3.HttpUrl.Companion.toHttpUrlOrNull
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.Request
import okhttp3.RequestBody.Companion.toRequestBody
import org.json.JSONArray
import org.json.JSONObject
import java.io.IOException
import java.net.URLEncoder

/** Ответ бота с кодом ошибки (401 — телефон не узнан, 400 — неверный запрос, 500 — ошибка в боте). */
class ApiException(val code: Int, message: String) : Exception(message)

data class Place(val name: String, val lat: Double, val lon: Double)

data class Places(val saved: List<Place>, val recent: List<Place>, val last: Place?)

data class Weather(val text: String, val charts: List<ByteArray>)

data class Me(val device: String, val level: String, val lang: String, val botVersion: String, val push: Boolean)

data class AlertKind(val code: String, val label: String, val on: Boolean)

data class AlertPlace(val id: Int, val name: String, val lat: Double, val lon: Double, val kinds: List<AlertKind>)

data class Sub(val id: Int, val name: String, val schedule: String, val short: Boolean, val condition: String?, val next: String?)

data class Trip(val title: String, val start: String, val end: String, val now: Boolean)

/** Сообщение из ленты: то, что бот присылал сам. [place] — место, погоду которого открыть по нажатию. */
data class FeedItem(val id: Int, val kind: String, val title: String, val text: String, val sent: Long, val place: Place?)

/** Короткая сводка для виджета (GET /api/v1/widget). Числа могут отсутствовать — тогда null. */
data class WidgetData(
    val place: Place, val emoji: String, val text: String, val temp: Int?, val min: Int?, val max: Int?,
    val rain: Int?, val updated: String,
)

fun parseWidget(o: JSONObject): WidgetData {
    fun int(key: String): Int? = if (o.isNull(key) || !o.has(key)) null else o.optInt(key)
    return WidgetData(
        o.getJSONObject("place").place(), o.optString("emoji"), o.optString("text"),
        int("temp"), int("min"), int("max"), int("rain"), o.optString("updated"),
    )
}

data class Feed(val items: List<FeedItem>, val more: Boolean)

/** Ответ GET /api/v1/feed. Вид, которого приложение не знает, считаем предупреждением (как в push). */
fun parseFeed(o: JSONObject): Feed = Feed(
    o.optJSONArray("items").objects().map {
        FeedItem(
            it.optInt("id"), it.optString("kind").takeIf { k -> k in Push.KINDS } ?: "alert",
            it.optString("title"), it.optString("text"), it.optLong("sent"),
            it.optJSONObject("place")?.place(),
        )
    },
    o.optBoolean("more"),
)

/**
 * Данные из QR-кода команды /app add: {"v":1,"url":"http://…:8085","f":"https://….ts.net","token":"…"}.
 * url — адрес в Tailscale (обычное приложение), f — адрес через Funnel (только https; «Погода · Funnel»).
 */
data class Connection(val url: String, val token: String) {
    companion object {
        fun fromQr(text: String, funnel: Boolean = BuildConfig.FUNNEL): Connection? = runCatching {
            val o = JSONObject(text)
            val url = o.optString(if (funnel) "f" else "url").trimEnd('/')
            val token = o.getString("token")
            if (o.optInt("v") != 1 || token.isBlank() || !validUrl(url, funnel)) null
            else Connection(url, token)
        }.getOrNull()

        /** QR из бота, но без адреса Funnel: в боте не задан API_FUNNEL_URL. */
        fun qrWithoutFunnel(text: String): Boolean = runCatching {
            linkParams(text)?.let { return@runCatching it["t"].orEmpty().isNotBlank() && it["f"].isNullOrBlank() }
            val o = JSONObject(text)
            o.optInt("v") == 1 && o.optString("token").isNotBlank() && o.optString("f").isBlank()
        }.getOrDefault(false)

        /** Funnel — только https; испорченный адрес (например, порт больше 65535) не принимаем. */
        private fun validUrl(url: String, funnel: Boolean) =
            url.toHttpUrlOrNull()?.let { it.isHttps || !funnel } ?: false

        private val LINK = Regex("""weatherbot://link\?[A-Za-z0-9%._~&=+\-]+""")

        /** Параметры ссылки weatherbot://link?u=…&f=…&t=… из любого текста (могут скопировать всё сообщение). */
        fun linkParams(text: String): Map<String, String>? {
            val m = LINK.find(text.replace("&amp;", "&")) ?: return null
            return m.value.substringAfter('?').split('&').mapNotNull { kv ->
                val (k, v) = kv.split('=', limit = 2).takeIf { it.size == 2 } ?: return@mapNotNull null
                k to java.net.URLDecoder.decode(v, "UTF-8")
            }.toMap()
        }

        /** Ссылка из бота (под QR) → подключение: тот же выбор адреса, что у QR. */
        fun fromLink(text: String, funnel: Boolean = BuildConfig.FUNNEL): Connection? {
            val p = linkParams(text) ?: return null
            val url = p[if (funnel) "f" else "u"].orEmpty().trimEnd('/')
            val token = p["t"].orEmpty()
            return if (token.isBlank() || !validUrl(url, funnel)) null else Connection(url, token)
        }

        /** QR-код (JSON) или ссылка из бота — что угодно, чем бот выдаёт подключение. */
        fun parse(text: String, funnel: Boolean = BuildConfig.FUNNEL): Connection? =
            fromQr(text.trim(), funnel) ?: fromLink(text, funnel)
    }
}

private val JSON = "application/json; charset=utf-8".toMediaType()

/** Сводка с графиками: первая норма для нового места считается несколько секунд. */
private const val CHARTS_TIMEOUT = 60L

/** Клиент HTTP API бота (api.py). Все пути — под /api/v1/, токен — в заголовке Authorization. */
class Api(
    private val conn: Connection,
    private val offline: Offline? = null,       // куда складывать последние ответы для показа без связи
    private val fromPhone: Boolean = false,     // отвечать только из них, без сети
) {
    /** Для [saved]: время самого старого из прочитанных ответов. */
    var savedAt = Long.MAX_VALUE
        private set

    /** Тот же бот, но ответы — последние сохранённые на телефоне (нет такого — [NotSaved]). */
    fun saved() = Api(conn, offline, fromPhone = true)

    private suspend fun get(path: String, timeout: Long = 20): JSONObject {
        if (fromPhone) {
            val r = offline?.get(path) ?: throw NotSaved()
            savedAt = minOf(savedAt, r.at)
            return JSONObject(String(r.body))
        }
        val o = request(path, null, timeout)
        offline?.put(path, o.toString().toByteArray())
        return o
    }

    /** Изменение (только для телефона с /app full). Ответ бота: {"ok": true, "message": "…"}. */
    private suspend fun post(path: String, body: JSONObject): String {
        val message = request(path, body).optString("message")
        offline?.clear()        // списки изменились: прежние ответы не показываем
        return message
    }

    /** [body] == null — GET. 401 — телефон отключён в боте: сообщаем приложению ([Live.rejected]). */
    private suspend fun request(path: String, body: JSONObject?, timeout: Long = 20): JSONObject {
        val request = Request.Builder().url(conn.url + "/api/v1/" + path)
            .header("Authorization", "Bearer " + conn.token)
            .header("Accept", "application/json")
        if (body != null) request.post(body.toString().toRequestBody(JSON))
        return Http.call(request.build(), timeout) { response ->
            val text = response.body.string()
            if (!response.isSuccessful) {
                val msg = runCatching { JSONObject(text).optString("error") }.getOrNull()?.ifBlank { null }
                if (response.code == 401 && msg == "unauthorized") Live.rejected.value = conn
                throw ApiException(response.code, msg ?: "HTTP ${response.code}")
            }
            JSONObject(text)
        }
    }

    private fun coords(p: Place) =
        "lat=" + URLEncoder.encode(p.lat.toString(), "UTF-8") + "&lon=" + URLEncoder.encode(p.lon.toString(), "UTF-8")

    suspend fun me(): Me {
        val o = get("me")
        return Me(o.optString("device"), o.optString("level", "read"), o.optString("lang"), o.optString("version"),
            o.optBoolean("push"))
    }

    suspend fun places(): Places {
        val o = get("places")
        return Places(
            saved = o.optJSONArray("places").places(),
            recent = o.optJSONArray("recent").places(),
            last = o.optJSONObject("last")?.place(),
        )
    }

    suspend fun weather(p: Place, week: Boolean): Weather {
        val o = get("weather?" + coords(p) + "&days=" + (if (week) 7 else 1), CHARTS_TIMEOUT)
        val charts = o.optJSONArray("charts").strings().map { Base64.decode(it, Base64.DEFAULT) }
        return Weather(o.optString("text"), charts)
    }

    suspend fun table(p: Place): String = get("table?" + coords(p), CHARTS_TIMEOUT).optString("text")

    suspend fun alerts(): List<AlertPlace> = get("alerts").optJSONArray("alerts").objects().map { a ->
        val kinds = a.optJSONArray("kinds").objects().map {
            AlertKind(it.optString("code"), it.optString("label"), it.optBoolean("on"))
        }
        AlertPlace(a.optInt("id"), a.optString("name"), a.optDouble("lat"), a.optDouble("lon"), kinds)
    }

    suspend fun subs(): List<Sub> = get("subs").optJSONArray("subs").objects().map {
        Sub(it.optInt("id"), it.optString("name"), it.optString("schedule"), it.optBoolean("short"),
            it.optStringOrNull("condition"), it.optStringOrNull("next"))
    }

    suspend fun trips(): List<Trip> {
        val o = get("trips")
        val today = o.optString("today")
        return o.optJSONArray("trips").objects().map {
            val start = it.optString("start")
            val end = it.optString("end")
            Trip(it.optString("title"), start, end, today.isNotEmpty() && start <= today && today <= end)
        }
    }

    /** Лента сообщений бота, сначала новые; [before] — более старые, чем это сообщение. */
    suspend fun feed(before: Int? = null): Feed = parseFeed(get(if (before == null) "feed" else "feed?before=$before"))

    /** Сводка для виджета: первое из «Моих мест» (иначе последнее). 404 — мест ещё нет. */
    suspend fun widget(place: Place? = null): WidgetData = parseWidget(widgetRaw(place))

    /** Тот же ответ как JSON — виджет хранит последний удачный, чтобы показать его без связи.
     *  Без [place] бот берёт первое из «Моих мест». */
    suspend fun widgetRaw(place: Place? = null): JSONObject = get(if (place == null) "widget" else "widget?" + coords(place))

    /** Обменять токен из QR на постоянный (POST /api/v1/link): токен из QR перестаёт работать, а сообщение с QR
     *  бот сразу удаляет. Старый бот без /link (404) — оставляем токен как есть. Ответ потерялся — повторяем один
     *  раз: бот минуту отдаёт на тот же токен из QR тот же постоянный. */
    suspend fun link(): Connection = try {
        val answer = try {
            request("link", JSONObject())
        } catch (_: IOException) {
            request("link", JSONObject())
        }
        val token = answer.optString("token")
        if (token.isBlank()) conn else conn.copy(token = token)
    } catch (e: ApiException) {
        if (e.code == 404) conn else throw e
    }

    /** Отключить этот телефон в боте (как /app revoke): токен перестаёт действовать. */
    suspend fun logout() {
        request("logout", JSONObject())
    }

    /** FCM-токен телефона для push (null — больше не присылать). Можно и телефону «только просмотр». */
    suspend fun registerPush(token: String?) {
        request("push", JSONObject().put("token", token ?: JSONObject.NULL))
    }

    /** Пробный push с меткой [id] только на этот телефон. Возвращает код ответа, 0 — нет связи. */
    suspend fun pushTest(id: String, delaySec: Int): Int = try {
        request("push/test", JSONObject().put("id", id).put("delay", delaySec))
        200
    } catch (e: ApiException) {
        e.code
    } catch (_: IOException) {
        0
    }

    suspend fun search(query: String): List<Place> =
        request("search?q=" + URLEncoder.encode(query, "UTF-8"), null).optJSONArray("places").places()

    private fun placeBody(p: Place) = JSONObject().put("name", p.name).put("lat", p.lat).put("lon", p.lon)

    suspend fun addPlace(p: Place) = post("places", placeBody(p))
    suspend fun renamePlace(p: Place, newName: String) = post("places/rename", placeBody(p).put("new_name", newName))
    suspend fun deletePlace(p: Place) = post("places/delete", placeBody(p))

    suspend fun addAlerts(p: Place) = post("alerts", placeBody(p))
    suspend fun toggleAlert(id: Int, kind: String) = post("alerts/toggle", JSONObject().put("id", id).put("kind", kind))
    suspend fun deleteAlerts(id: Int) = post("alerts/delete", JSONObject().put("id", id))

    /** schedule и condition — текстом, как в боте: «по будням 07:30», «каждые 3 ч»; «дождь», «ниже -5». */
    suspend fun addSub(p: Place, schedule: String, short: Boolean, condition: String) =
        post("subs", placeBody(p).put("schedule", schedule).put("short", short).put("condition", condition))
    suspend fun toggleSubShort(id: Int) = post("subs/short", JSONObject().put("id", id))
    suspend fun deleteSub(id: Int) = post("subs/delete", JSONObject().put("id", id))
}

private fun JSONObject.place() = Place(optString("name"), optDouble("lat"), optDouble("lon"))

private fun JSONObject.optStringOrNull(key: String): String? =
    if (isNull(key)) null else optString(key).ifBlank { null }

private fun JSONArray?.objects(): List<JSONObject> =
    if (this == null) emptyList() else (0 until length()).mapNotNull { optJSONObject(it) }

private fun JSONArray?.strings(): List<String> =
    if (this == null) emptyList() else (0 until length()).map { optString(it) }

private fun JSONArray?.places(): List<Place> = objects().map { it.place() }
