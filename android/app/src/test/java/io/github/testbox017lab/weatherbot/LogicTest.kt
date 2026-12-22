package io.github.testbox017lab.weatherbot

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class LogicTest {
    @Test
    fun qrFromBot() {
        val c = Connection.fromQr("""{"v":1,"url":"http://vps.example.ts.net:8085/","token":"abc"}""", funnel = false)
        assertEquals(Connection("http://vps.example.ts.net:8085", "abc"), c)
    }

    @Test
    fun qrRejectsForeignCodes() {
        for (funnel in listOf(false, true)) {
            assertNull(Connection.fromQr("https://example.com", funnel))
            assertNull(Connection.fromQr("""{"v":2,"url":"http://a.ts.net:1","f":"https://a.ts.net","token":"t"}""", funnel))
            assertNull(Connection.fromQr("""{"v":1,"url":"ftp://a","f":"ftp://a","token":"t"}""", funnel))
            assertNull(Connection.fromQr("""{"v":1,"url":"http://a.ts.net:1","f":"https://a.ts.net","token":""}""", funnel))
        }
    }

    @Test
    fun brokenAddressIsRejected() {
        for (url in listOf("http://a.ts.net:99999", "http://", "http://a b", "")) {
            assertNull(Connection.fromQr("""{"v":1,"url":"$url","f":"$url","token":"t"}""", funnel = false))
        }
        assertNull(Connection.parse("weatherbot://link?u=http%3A%2F%2Fa.ts.net%3A99999&t=abc", funnel = false))
    }

    @Test
    fun lateNotificationDoesNotReplaceNewer() {
        assertTrue(isOutdated(sent = 100, last = 200))
        assertFalse(isOutdated(sent = 200, last = 200))   // «Отложить на час» показывает то же самое ещё раз
        assertFalse(isOutdated(sent = 300, last = 200))
        assertFalse(isOutdated(sent = 0, last = 200))     // без времени — показываем
    }

    @Test
    fun oneQrForBothApps() {
        val qr = """{"v":1,"url":"http://vps.t.ts.net:8085","f":"https://vps.t.ts.net/","token":"abc"}"""
        assertEquals(Connection("http://vps.t.ts.net:8085", "abc"), Connection.fromQr(qr, funnel = false))
        assertEquals(Connection("https://vps.t.ts.net", "abc"), Connection.fromQr(qr, funnel = true))
        assertFalse(Connection.qrWithoutFunnel(qr))
    }

    @Test
    fun funnelNeedsHttpsAddress() {
        val old = """{"v":1,"url":"http://vps.t.ts.net:8085","token":"abc"}"""
        assertNull(Connection.fromQr(old, funnel = true))
        assertTrue(Connection.qrWithoutFunnel(old))
        assertNull(Connection.fromQr("""{"v":1,"url":"","f":"http://vps.t.ts.net","token":"abc"}""", funnel = true))
        assertFalse(Connection.qrWithoutFunnel("https://example.com"))
    }

    @Test
    fun linkFromBotForBothApps() {
        val link = "weatherbot://link?u=http%3A%2F%2Fvps.t.ts.net%3A8085&f=https%3A%2F%2Fvps.t.ts.net&t=tok-_1"
        assertEquals(Connection("http://vps.t.ts.net:8085", "tok-_1"), Connection.parse(link, funnel = false))
        assertEquals(Connection("https://vps.t.ts.net", "tok-_1"), Connection.parse(link, funnel = true))
        // скопировали всё сообщение бота (в HTML-виде &amp;) — ссылка всё равно находится
        val message = "📱 Отсканируйте код…\n" + link.replace("&", "&amp;") + "\nещё текст"
        assertEquals(Connection("https://vps.t.ts.net", "tok-_1"), Connection.parse(message, funnel = true))
        // QR-код тоже идёт через parse
        assertEquals(Connection("http://a.ts.net:1", "t"),
            Connection.parse("""{"v":1,"url":"http://a.ts.net:1","token":"t"}""", funnel = false))
    }

    @Test
    fun linkWithoutFunnelOrToken() {
        val noFunnel = "weatherbot://link?u=http%3A%2F%2Fvps.t.ts.net%3A8085&t=abc"
        assertNull(Connection.parse(noFunnel, funnel = true))
        assertTrue(Connection.qrWithoutFunnel(noFunnel))
        assertNull(Connection.parse("weatherbot://link?u=http%3A%2F%2Fx", funnel = false))
        assertNull(Connection.parse("просто текст", funnel = false))
        assertNull(Connection.linkParams("https://example.com/link?t=1"))
    }

    @Test
    fun versionsCompareByNumbers() {
        assertTrue(AppUpdate.newer("1.0.10", "1.0.9"))
        assertTrue(AppUpdate.newer("1.1.0", "1.0.99"))
        assertTrue(AppUpdate.newer("1.0.1", "0.0.1-debug"))
        assertFalse(AppUpdate.newer("1.0.0", "1.0.0"))
        assertFalse(AppUpdate.newer("1.0.0", "1.0.1"))
    }

    @Test
    fun tableTextKeepsSpacesAndUnescapes() {
        val html = "<b>Киев &amp; область</b>\n<pre>  утро  -2°\n&lt;5 м/с</pre>"
        assertEquals("Киев & область\n  утро  -2°\n<5 м/с", preText(html))
    }

    @Test
    fun feedParsedWithPlaceAndUnknownKind() {
        val feed = parseFeed(org.json.JSONObject("""{"items":[
            {"id":7,"kind":"alert","title":"⚠️","text":"Заморозок","sent":1766070000,"place":{"name":"Дача","lat":51.18,"lon":32.83}},
            {"id":6,"kind":"newkind","title":"?","text":"x","sent":1766060000}],"more":true}"""))
        assertTrue(feed.more)
        assertEquals(Place("Дача", 51.18, 32.83), feed.items[0].place)
        assertEquals("alert", feed.items[1].kind)
        assertNull(feed.items[1].place)
    }

    @Test
    fun placeFromPush() {
        assertEquals(Place("Бахмач", 51.18, 32.83), pushPlace(mapOf("lat" to "51.18", "lon" to "32.83", "name" to "Бахмач")))
        assertNull(pushPlace(mapOf("kind" to "backup")))
        assertNull(pushPlace(mapOf("lat" to "95", "lon" to "0")))
    }

    @Test
    fun feedFilterByKind() {
        assertTrue(FeedFilter.ALERTS.accepts("alert"))
        assertFalse(FeedFilter.ALERTS.accepts("sub"))
        assertTrue(FeedFilter.OTHER.accepts("backup"))
        assertFalse(FeedFilter.OTHER.accepts("sub"))
        assertTrue(FeedFilter.ALL.accepts("trip"))
    }

    @Test
    fun feedTimeTodayIsShort() {
        val zone = java.time.ZoneId.of("Europe/Kyiv")
        val sent = java.time.ZonedDateTime.of(2026, 12, 18, 9, 5, 0, 0, zone).toEpochSecond()
        assertFalse(feedTime(sent, java.time.LocalDate.of(2026, 12, 18), zone).contains("2026"))
        assertTrue(feedTime(sent, java.time.LocalDate.of(2026, 12, 19), zone).length >
            feedTime(sent, java.time.LocalDate.of(2026, 12, 18), zone).length)
    }

    @Test
    fun widgetParsedWithMissingNumbers() {
        val w = parseWidget(org.json.JSONObject("""{"place":{"name":"Бахмач","lat":51.18,"lon":32.83},"emoji":"🌨",
            "text":"Снег","temp":-4,"min":-7,"max":null,"rain":60,"updated":"2026-12-18T16:00:00+00:00"}"""))
        assertEquals(Place("Бахмач", 51.18, 32.83), w.place)
        assertEquals(-4, w.temp)
        assertNull(w.max)
        assertEquals(60, w.rain)
    }

    @Test
    fun pushShownByMasterSwitchAndKind() {
        assertTrue(shouldShow(true, true, "sub"))
        assertFalse(shouldShow(true, false, "sub"))
        assertTrue(shouldShow(true, false, "test"))  // пробный push — при любом выборе видов
        assertFalse(shouldShow(false, true, "alert"))
    }
}
