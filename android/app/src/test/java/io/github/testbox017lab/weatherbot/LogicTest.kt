package io.github.testbox017lab.weatherbot

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class LogicTest {
    @Test
    fun qrFromBot() {
        val c = Connection.fromQr("""{"v":1,"url":"http://vps.example.ts.net:8085/","token":"abc"}""")
        assertEquals(Connection("http://vps.example.ts.net:8085", "abc"), c)
    }

    @Test
    fun qrRejectsForeignCodes() {
        assertNull(Connection.fromQr("https://example.com"))
        assertNull(Connection.fromQr("""{"v":2,"url":"http://a.ts.net:1","token":"t"}"""))
        assertNull(Connection.fromQr("""{"v":1,"url":"ftp://a","token":"t"}"""))
        assertNull(Connection.fromQr("""{"v":1,"url":"http://a.ts.net:1","token":""}"""))
    }

    @Test
    fun versionsCompareByNumbers() {
        assertTrue(Updater.isNewer("1.0.10", "1.0.9"))
        assertTrue(Updater.isNewer("1.1.0", "1.0.99"))
        assertTrue(Updater.isNewer("1.0.1", "0.0.1-debug"))
        assertFalse(Updater.isNewer("1.0.0", "1.0.0"))
        assertFalse(Updater.isNewer("1.0.0", "1.0.1"))
    }

    @Test
    fun tableTextKeepsSpacesAndUnescapes() {
        val html = "<b>Киев &amp; область</b>\n<pre>  утро  -2°\n&lt;5 м/с</pre>"
        assertEquals("Киев & область\n  утро  -2°\n<5 м/с", preText(html))
    }
}
