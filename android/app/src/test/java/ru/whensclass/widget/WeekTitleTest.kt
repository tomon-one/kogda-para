package ru.whensclass.widget

import java.time.LocalDate
import org.junit.Assert.assertEquals
import org.junit.Test
import ru.whensclass.data.DayDto

/**
 * Заголовок недельного виджета называет те дни, что и правда показаны, — а не
 * «Неделя 7–12» над списком, который начинается со вторника.
 */
class WeekTitleTest {

    private val today = LocalDate.now()

    private fun days(vararg shifts: Long) =
        shifts.map { DayDto(date = today.plusDays(it).toString()) }

    @Test
    fun `один оставшийся день не превращается в диапазон`() {
        // «12–12 сент.» читается как опечатка. В субботу и в последний день
        // листа виден ровно один день.
        val title = weekTitle(weekDays(days(0), today))

        assertEquals(formatWeekRange(today, today), title)
        assertEquals(true, title.contains("Неделя, "))
    }

    @Test
    fun `прожитые дни в заголовок не попадают`() {
        // Виджет прожитое не показывает, значит и считать по нему нельзя.
        val title = weekTitle(weekDays(days(-3, -1, 0, 2), today))

        assertEquals(formatWeekRange(today, today.plusDays(2)), title)
    }

    @Test
    fun `без дат остаётся просто Неделя`() {
        assertEquals("Неделя", weekTitle(weekDays(emptyList(), today)))
        assertEquals("Неделя", weekTitle(weekDays(listOf(DayDto(date = "не дата")), today)))
    }

    @Test
    fun `вся неделя позади — тоже просто Неделя`() {
        assertEquals("Неделя", weekTitle(weekDays(days(-5, -2), today)))
    }

    @Test
    fun `месяц называется один раз, пока он один`() {
        val from = LocalDate.of(2026, 9, 7)
        val to = LocalDate.of(2026, 9, 12)

        assertEquals("Неделя 7–12 сент.", formatWeekRange(from, to))
    }

    @Test
    fun `через границу месяца называются оба`() {
        val from = LocalDate.of(2026, 9, 28)
        val to = LocalDate.of(2026, 10, 3)

        assertEquals("Неделя 28 сент. – 3 окт.", formatWeekRange(from, to))
    }

    @Test
    fun `на телефоне две недели, а в заголовке — неделя вперёд`() {
        // Окно — 14 дней; виджет показывает сегодня и шесть дней
        // вперёд, заголовок — по ним же.
        assertEquals(weekTitle(weekDays(days(0, 6), today)), weekTitle(weekDays(days(0, 3, 6, 7, 10, 13), today)))
    }
}
