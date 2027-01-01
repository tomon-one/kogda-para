package ru.whensclass.notify

import java.time.Instant
import java.time.LocalDate
import java.time.ZoneId
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Test
import ru.whensclass.data.MAX_CHANGE_LINES
import ru.whensclass.data.mergeChanges
import ru.whensclass.data.quietHours

/** Уведомления и состояние телефона. */
class PhoneStateTest {

    private val now = Instant.parse("2026-09-26T05:00:00Z")

    @Test
    fun `пояс не колледжа и выставлен вручную — предупреждаем`() {
        assertNotNull(PhoneState.zoneWarning(false, ZoneId.of("Europe/Moscow"), now))
        // При автоматической настройке времени и часового пояса предупреждение не нужно.
        assertNull(PhoneState.zoneWarning(true, ZoneId.of("Europe/Moscow"), now))
        // Установленный вручную пояс совпадает с поясом колледжа.
        assertNull(PhoneState.zoneWarning(false, ZoneId.of("Asia/Novosibirsk"), now))
        assertNull(PhoneState.zoneWarning(false, ZoneId.of("+07:00"), now))
    }

    @Test
    fun `непрочитанная отмена не пропадает под новым изменением`() {
        val today = LocalDate.of(2026, 9, 26)
        val morning = listOf("2026-09-27" to "отменили 1 пару: Физика")
        val evening = listOf("2026-09-26" to "у 5 пары появилась ссылка")
        assertEquals(morning + evening, mergeChanges(morning, evening, today))
        // Повтор той же строки не дублируется, прошедший день уходит.
        val stale = listOf("2026-09-25" to "убрали 2 пару: Химия")
        assertEquals(morning, mergeChanges(stale + morning, morning, today))
    }

    @Test
    fun `строк не больше, чем развернёт шторка`() {
        val today = LocalDate.of(2026, 9, 26)
        val many = (1..12).map { "2026-09-26" to "изменение $it" }
        val merged = mergeChanges(many, emptyList(), today)
        assertEquals(MAX_CHANGE_LINES, merged.size)
        assertEquals("изменение 12", merged.last().second)
    }

    @Test
    fun `повтор строки встаёт на своё последнее место`() {
        // «вернули → отменили → вернули» не должно кончаться строкой «отменили».
        val today = LocalDate.of(2026, 9, 29)
        val back = "2026-09-29" to "вернули 2 пару: Физика"
        val off = "2026-09-29" to "отменили 2 пару: Физика"
        assertEquals(listOf(off, back), mergeChanges(listOf(back, off), listOf(back), today))
    }

    @Test
    fun `свежая правка длиннее шторки — сначала сегодня`() {
        // При ограничении в восемь строк изменения на сегодня важнее завтрашних.
        val today = LocalDate.of(2026, 9, 29)
        val fresh = (1..3).map { "2026-09-29" to "сегодня $it" } + (1..7).map { "2026-09-30" to "завтра $it" }
        val merged = mergeChanges(listOf("2026-09-29" to "висело"), fresh, today)
        assertEquals(MAX_CHANGE_LINES, merged.size)
        assertEquals("сегодня 1", merged.first().second)
    }

    @Test
    fun `из висящих строк сначала уходит завтрашнее, а не сегодняшнее`() {
        // Новые сообщения о завтрашних парах не должны вытеснять сегодняшнюю отмену.
        val today = LocalDate.of(2026, 9, 29)
        val pending = listOf("2026-09-29" to "отменили 1 пару") + (1..6).map { "2026-09-30" to "завтра $it" }
        val fresh = (7..8).map { "2026-09-30" to "завтра $it" }
        val merged = mergeChanges(pending, fresh, today)
        assertEquals(MAX_CHANGE_LINES, merged.size)
        assertEquals("отменили 1 пару", merged.first().second)
        assertEquals(fresh, merged.takeLast(2))
    }

    @Test
    fun `тихие часы — с 22 до 7, ночное утром уходит без вчерашнего дня`() {
        val day = LocalDate.of(2026, 10, 29)
        assertEquals(false, quietHours(day.atTime(21, 59)))
        assertEquals(true, quietHours(day.atTime(22, 0)))
        assertEquals(true, quietHours(day.plusDays(1).atTime(6, 59)))
        assertEquals(false, quietHours(day.plusDays(1).atTime(7, 0)))
        // К утру сообщения за предыдущий день теряют актуальность.
        val night = listOf("2026-10-29" to "отменили 6 пару", "2026-10-30" to "добавилась 1 пара")
        assertEquals(listOf("2026-10-30" to "добавилась 1 пара"), mergeChanges(night, emptyList(), day.plusDays(1)))
    }
}
