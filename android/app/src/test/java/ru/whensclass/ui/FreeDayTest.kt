package ru.whensclass.ui

import java.time.LocalDate
import java.time.LocalDateTime
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test
import ru.whensclass.data.DayDto
import ru.whensclass.data.LessonDto

/** Студенческие подписи свободного дня у преподавателя не показываются. */
class FreeDayTest {

    private val tuesday = "2026-09-29"

    @Test
    fun `следующий будний тоже пуст — студенту одно, преподавателю прежнее`() {
        assertEquals("Пар нет. Повезло дважды", freeDay(tuesday, freePairStart = true))
        assertTrue(freeDay(tuesday, teacher = true, freePairStart = true) != "Пар нет. Повезло дважды")
    }

    @Test
    fun `сегодня до полудня — про шторы, после — по дате`() {
        val morning = LocalDateTime.of(2026, 9, 29, 9, 0)
        assertEquals("Пар нет. Можно открыть шторы", freeDay(tuesday, now = morning))
        assertTrue(freeDay(tuesday, now = morning.withHour(13)) != "Пар нет. Можно открыть шторы")
        assertTrue(freeDay(tuesday, teacher = true, now = morning) != "Пар нет. Можно открыть шторы")
    }

    @Test
    fun `воскресенье — выходной всегда`() {
        assertEquals("Выходной", freeDay("2026-10-04", freePairStart = true))
    }

    @Test
    fun `свободный следующий — будний, пришедший и без своих пар`() {
        val empty = DayDto(date = "2026-09-30")
        assertTrue(freeOwnDay(empty, emptyList()))
        assertFalse(freeOwnDay(empty.copy(absent = true), emptyList()))
        assertFalse(freeOwnDay(DayDto(date = "2026-10-04"), emptyList()))
        val foreign = DayDto(date = "2026-09-30", lessons = listOf(LessonDto(number = 1, subject = "Физика", slots = listOf(1))))
        assertTrue(freeOwnDay(foreign, listOf("ИСП-924/1", "ИСП-924/2")))
        assertFalse(freeOwnDay(foreign.copy(lessons = foreign.lessons.map { it.copy(slots = listOf(0)) }), listOf("ИСП-924/1", "ИСП-924/2")))
        assertEquals(LocalDate.parse("2026-09-30").dayOfWeek.value, 3)
    }

    @Test
    fun `непрочитанный день свободен только когда пары прежние`() {
        val kept = DayDto(date = "2026-09-30", unreadMark = "kept")
        val missing = DayDto(date = "2026-09-30", unreadMark = "missing")
        assertTrue(freeOwnDay(kept, emptyList()))
        assertFalse(freeOwnDay(missing, emptyList()))
        val day = DayDto(date = tuesday)
        assertTrue(startsFreePair(tuesday, listOf(day, kept)))
        assertFalse(startsFreePair(tuesday, listOf(day, missing)))
    }

    @Test
    fun `дважды только в первый из двух свободных дней`() {
        val days = listOf(DayDto(date = "2026-11-30")) + (1..5).map { DayDto(date = "2026-12-0$it") }
        val pair = days.take(2)
        assertTrue(startsFreePair(pair[0].date, pair))
        assertFalse(startsFreePair(pair[1].date, pair))
        assertTrue(days.none { startsFreePair(it.date, days) })
        assertFalse(startsFreePair(days[0].date, listOf(days[0], days[2])))
        for (state in listOf("practice", "session", "holidays")) {
            val marked = days[1].copy(stateMark = state)
            assertFalse(startsFreePair(days[0].date, listOf(days[0], marked)))
        }
    }

    @Test
    fun `экран давно не трогали — в пустой сегодняшний день другая строка, только студенту`() {
        val now = LocalDateTime.of(2026, 9, 29, 15, 0)
        val idle = "Непросто решить, чем занять свободный день, да?"
        assertEquals(idle, freeDay(tuesday, now = now, idle = true))
        assertEquals(idle, freeDay(tuesday, freePairStart = true, now = now, idle = true))
        assertTrue(freeDay(tuesday, teacher = true, now = now, idle = true) != idle)
        assertTrue(freeDay("2026-09-30", now = now, idle = true) != idle)
        assertTrue(freeDay(tuesday, now = now) != idle)
    }

    @Test
    fun `сводка дня — свои неотменённые пары по номерам и конец последней`() {
        val bells = mapOf("1" to listOf("09:00", "10:30"), "2" to listOf("10:40", "12:10"), "5" to listOf("16:00", "17:30"))
        fun lesson(n: Int, x: Int = 0, slots: List<Int> = emptyList()) =
            LessonDto(number = n, subject = "П", cancelled = x, slots = slots)
        assertEquals("2 пары · до 12:10", daySummary(listOf(lesson(1), lesson(2)), emptyList(), bells))
        assertEquals("1 пара · до 10:30", daySummary(listOf(lesson(1), lesson(1), lesson(2, x = 1)), emptyList(), bells))
        assertEquals(
            "1 пара · до 10:30",
            daySummary(listOf(lesson(1, slots = listOf(0)), lesson(5, slots = listOf(1))), listOf("А", "Б"), bells),
        )
        assertEquals("1 пара", daySummary(listOf(lesson(3)), emptyList(), bells))
        assertEquals(null, daySummary(listOf(lesson(1, x = 1)), emptyList(), bells))
        assertEquals("Пары только у /2", daySummary(listOf(lesson(1, slots = listOf(1))), listOf("ИСП-924/1", "ИСП-924/2"), bells))
    }

    @Test
    fun `открыть список — сегодня, после последнего звонка завтра`() {
        val bells = mapOf("1" to listOf("09:00", "10:30"), "6" to listOf("17:40", "19:10"))
        val day = LocalDate.of(2026, 10, 29)
        assertEquals(day, openingDay(bells, day.atTime(19, 9)))
        assertEquals(day.plusDays(1), openingDay(bells, day.atTime(19, 10)))
        assertEquals(day, openingDay(emptyMap(), day.atTime(23, 0)))
    }

    @Test
    fun `поздравление только в праздник`() {
        org.junit.Assert.assertEquals("🎄 С Новым годом!", holidayNote(1, 8))
        org.junit.Assert.assertEquals("⭐ С Рождеством!", holidayNote(1, 7))
        org.junit.Assert.assertEquals("🤝 С Днём народного единства!", holidayNote(11, 4))
        org.junit.Assert.assertNull(holidayNote(1, 9))
        org.junit.Assert.assertNull(holidayNote(11, 5))
    }
}
