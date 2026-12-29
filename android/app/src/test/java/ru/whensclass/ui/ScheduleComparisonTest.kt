package ru.whensclass.ui

import java.time.LocalDate
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import ru.whensclass.data.DayDto
import ru.whensclass.data.ExtraGroup
import ru.whensclass.data.LessonDto
import ru.whensclass.data.ScheduleDto

class ScheduleComparisonTest {
    private val monday = LocalDate.parse("2026-12-14")
    private val first = LessonDto(1, "Рисунок", room = "312")
    private val group = ExtraGroup("other", "Другая")

    @Test
    fun `гимн возможен только на очной первой паре в главном корпусе в 08 20`() {
        assertTrue(possibleAnthem(first, "08:20"))
        assertTrue(possibleAnthem(first.copy(room = " 403А "), "08:20"))
        assertFalse(possibleAnthem(first, "09:00"))
        assertFalse(possibleAnthem(first, null))
        assertFalse(possibleAnthem(first.copy(number = 2), "08:20"))
        assertFalse(possibleAnthem(first.copy(online = 1), "08:20"))
        assertFalse(possibleAnthem(first.copy(cancelled = 1), "08:20"))
        for (room in listOf(null, "55", "55/1", "Восход 222")) {
            assertFalse(possibleAnthem(first.copy(room = room), "08:20"))
        }
    }

    @Test
    fun `зачёт из короткого имени принадлежит только своей колонке`() {
        val graded = first.copy(shortSubject = "Рис. (зачёт)")
        assertNull(comparisonRows(listOf(first), listOf(graded)).single().common)
        assertEquals("каб. 312 · Зачёт", comparisonDetails(graded, shared = false))
        assertEquals("каб. 312", comparisonDetails(first, shared = false))
    }

    @Test
    fun `совпадение занимает обе колонки только при одинаковых данных`() {
        assertEquals(first, comparisonRows(listOf(first), listOf(first)).single().common)
        assertNull(comparisonRows(listOf(first), listOf(first.copy(room = "201"))).single().common)
        assertNull(comparisonRows(listOf(first), listOf(first, first.copy(room = "201"))).single().common)
        assertEquals(listOf(1, 7), comparisonRows(listOf(first), listOf(first.copy(number = 7))).map { it.number })
    }

    @Test
    fun `даты и пометки выбранной группы независимы от основной`() {
        val own = ScheduleDto("own", "Своя", "", days = listOf(DayDto(date = "2026-12-14", lessons = listOf(first))))
        val extra = ScheduleDto("other", "Другая", "", days = listOf(
            DayDto(date = "2026-12-14", stateMark = "practice"),
            DayDto(date = "2026-12-15", unreadMark = "missing", lessons = listOf(first)),
        ))
        val compare = ScheduleComparison(own, group, extra, monday)
        assertEquals(listOf("2026-12-14", "2026-12-15"), compare.days.map { it.date })
        assertEquals("Практика", compare.status("2026-12-14", 1))
        assertTrue(compare.allDay("2026-12-14", 1))
        assertEquals("Ещё не опубликовано", compare.status("2026-12-15", 0))
        assertEquals("Не прочитан", compare.status("2026-12-15", 1))
        assertFalse(compare.allDay("2026-12-15", 1))
        assertEquals(emptyList<LessonDto>(), compare.lessons("2026-12-15", 1))
        assertEquals("Расписание не загружено", ScheduleComparison(own, group, null, monday).status("2026-12-14", 1))
    }

    @Test
    fun `свободный день занимает колонку и сохраняет фразу`() {
        val own = ScheduleDto("own", "Своя", "", days = listOf(DayDto(date = "2026-12-14")))
        val extra = ScheduleDto("other", "Другая", "", days = listOf(DayDto(date = "2026-12-14", lessons = listOf(first))))
        val compare = ScheduleComparison(own, group, extra, monday)
        assertTrue(compare.allDay("2026-12-14", 0))
        assertFalse(compare.allDay("2026-12-14", 1))
        assertEquals(freeDay("2026-12-14", now = monday.atTime(9, 0)),
            compare.status("2026-12-14", 0, monday.atTime(9, 0)))
    }

    @Test
    fun `группы берут время из своего расписания`() {
        val ownBells = mapOf("1" to listOf("09:00", "10:30"))
        val extraBells = mapOf("1" to listOf("08:20", "09:50"))
        val shortened = mapOf("1" to listOf("09:00", "10:00"))
        val own = ScheduleDto("own", "Своя", "", bells = ownBells)
        val extra = ScheduleDto("other", "Другая", "", bells = extraBells,
            days = listOf(DayDto(date = "2026-12-14", ownBells = shortened)))
        val compare = ScheduleComparison(own, group, extra, monday)

        assertEquals(ownBells, compare.bells("2026-12-14", 0))
        assertEquals(shortened, compare.bells("2026-12-14", 1))
        assertEquals(extraBells, compare.bells("2026-12-15", 1))
    }
}
