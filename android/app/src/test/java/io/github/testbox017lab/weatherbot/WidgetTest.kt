package io.github.testbox017lab.weatherbot

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class WidgetTest {
    private val home = Place("Дом «у моря»", 51.1838, 32.8307)
    private val kyiv = Place("Київ", 50.45, 30.52)

    @Test
    fun placeSurvivesSaving() {
        assertEquals(home, widgetPlace(widgetSetup(home)))
        assertEquals("", widgetSetup(null))
    }

    @Test
    fun withoutSetupBotChoosesPlace() {
        for (text in listOf("", "не JSON", "{}")) assertNull(widgetPlace(text))
    }

    @Test
    fun choicesWithoutRepeats() {
        val places = Places(saved = listOf(home), recent = listOf(kyiv, home.copy(name = "Бахмач")), last = null)
        assertEquals(listOf(home, kyiv), widgetChoices(places, null))
        // выбранное место удалили из бота — в настройке оно остаётся
        val old = Place("Дача", 50.0, 31.0)
        assertEquals(listOf(home, kyiv, old), widgetChoices(places, old))
    }

    @Test
    fun pushRefreshIsThrottled() {
        assertTrue(WeatherWidget.refreshAfterPush("alert", last = 1_000, now = 1_001))      // предупреждение — сразу
        assertFalse(WeatherWidget.refreshAfterPush("sub", last = 1_000, now = 300_999))
        assertTrue(WeatherWidget.refreshAfterPush("sub", last = 1_000, now = 301_000))
        assertTrue(WeatherWidget.refreshAfterPush("sub", last = 5_000, now = 10))           // часы перевели назад
    }

    @Test
    fun lockAfterMinuteInBackground() {
        AppLock.unlock()
        AppLock.onStop(now = 1_000)
        AppLock.shown(now = 1_000 + AppLock.GRACE_MS)       // звонок или выбор фото: ещё открыто
        assertTrue(AppLock.open)
        AppLock.onStop(now = 100_000)
        AppLock.shown(now = 100_001 + AppLock.GRACE_MS)
        assertFalse(AppLock.open)
    }
}
