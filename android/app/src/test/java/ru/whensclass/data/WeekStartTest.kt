package ru.whensclass.data

import java.time.LocalDate
import org.junit.Assert.assertEquals
import org.junit.Test

/** Даже в воскресенье запрашивается текущая неделя, чтобы не потерять расписание за прошедшие дни. */
class WeekStartTest {

    // 7 сентября 2026 — понедельник.
    private val monday = LocalDate.of(2026, 9, 7)

    @Test
    fun `неделя всегда начинается с понедельника`() {
        for (shift in 0..6) {
            val day = monday.plusDays(shift.toLong())
            assertEquals("день $day", monday, weekStart(day))
        }
    }

    @Test
    fun `воскресенье не выбрасывает прожитую неделю`() {
        val sunday = monday.plusDays(6)

        assertEquals(monday, weekStart(sunday))
    }

    @Test
    fun `в выходные окно захватывает всю следующую неделю`() {
        val sunday = monday.plusDays(6)
        val last = weekStart(sunday).plusDays((DAYS - 1).toLong())

        // До воскресенья следующей недели: в выходные она уже нужна.
        assertEquals(monday.plusDays(13), last)
    }

    @Test
    fun `отметка окна меняется вместе с его размером`() {
        // Новая отметка включает длину окна, поэтому старый снимок будет обновлён.
        assertEquals("$monday/14", windowMark(monday))
    }

    @Test
    fun `следующая неделя начинается в понедельник, а не раньше`() {
        assertEquals(monday.plusDays(7), weekStart(monday.plusDays(7)))
    }
}
