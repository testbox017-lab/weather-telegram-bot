package io.github.testbox017lab.weatherbot

import org.junit.Assert.assertEquals
import org.junit.Test
import java.time.ZoneId

class TileTest {
    @Test fun text() {
        fun w(temp: Int?) = WidgetData(Place("Київ", 50.4, 30.5), "🌧", "", temp, null, null, null, "")
        assertEquals("🌧 +3° Київ", tileText(w(3)))
        assertEquals("🌧 -3° Київ", tileText(w(-3)))
        assertEquals("🌧 0° Київ", tileText(w(0)))
        assertEquals("🌧 Київ", tileText(w(null)))
    }

    @Test fun time() {
        val z = ZoneId.of("GMT+2")
        assertEquals("02:00", tileTime(0, 3600_000, z))
        assertEquals("01.01 02:00", tileTime(0, 3 * 86400_000L, z))
    }
}
