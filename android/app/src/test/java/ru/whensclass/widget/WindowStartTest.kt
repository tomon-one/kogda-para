package ru.whensclass.widget

import java.time.LocalDate
import org.junit.Assert.assertEquals
import org.junit.Test
import ru.whensclass.data.LessonDto

/** На сегодня виджет показывает ближайшую незавершённую пару, на будущее — начало дня, на прошлое — конец. */
class WindowStartTest {

    private val now = LocalDate.of(2026, 9, 14).atTime(12, 0)
    private val today = now.toLocalDate()

    private fun lessons(count: Int) =
        (1..count).map { LessonDto(number = it, subject = "Пара $it") }

    /** К полудню все пары закончились. */
    private fun allPassed(count: Int) =
        (1..count).associate { it.toString() to listOf("08:00", "09:00") }

    /** В полдень ни одна пара ещё не закончилась. */
    private fun noneStarted(count: Int) =
        (1..count).associate { it.toString() to listOf("08:00", "20:00") }

    @Test
    fun `будущий день показываем с начала`() {
        val start = windowStart(lessons(6), allPassed(6), today.plusDays(1), fits = 2, now = now)

        assertEquals("завтра ничего не прошло, начинать надо с первой пары", 0, start)
    }

    @Test
    fun `прожитый день показываем с конца`() {
        // Для прошедшего дня важны последние пары.
        val start = windowStart(lessons(4), allPassed(4), today.minusDays(1), fits = 2, now = now)

        assertEquals(2, start)
    }

    @Test
    fun `сегодня, все пары кончились — окно в конце дня`() {
        val start = windowStart(lessons(4), allPassed(4), today, fits = 2, now = now)

        assertEquals(2, start)
    }

    @Test
    fun `сегодня, ни одна не кончилась — окно в начале`() {
        val start = windowStart(lessons(4), noneStarted(4), today, fits = 2, now = now)

        assertEquals(0, start)
    }

    @Test
    fun `окно не уезжает за последнюю пару`() {
        // Когда все пары закончились, список смещается к концу без пустых строк внизу.
        val start = windowStart(lessons(3), allPassed(3), today, fits = 5, now = now)

        assertEquals(0, start)
    }

    @Test
    fun `без сетки звонков окно остаётся в начале`() {
        // Без времени звонков нельзя определить, какие пары уже закончились.
        val start = windowStart(lessons(4), emptyMap(), today, fits = 2, now = now)

        assertEquals(0, start)
    }

    /** Две пары до полудня и четыре после. */
    private val realDay = mapOf(
        "1" to listOf("08:00", "09:00"),
        "2" to listOf("09:10", "10:10"),
        "3" to listOf("12:30", "13:30"),
        "4" to listOf("13:40", "14:40"),
        "5" to listOf("14:50", "15:50"),
        "6" to listOf("16:00", "17:00"),
    )

    @Test
    fun `сегодня в середине дня — окно с первой некончившейся`() {
        // В полдень список начинается с третьей пары при обеих высотах виджета.
        assertEquals(2, windowStart(lessons(6), realDay, today, fits = 2, now = now))
        assertEquals(2, windowStart(lessons(6), realDay, today, fits = 3, now = now))
    }

    @Test
    fun `сегодня под вечер — окно упирается в последнюю пару, без пустоты снизу`() {
        val evening = today.atTime(16, 30)
        // К вечеру последняя пара остаётся внизу, над ней видны две предыдущие.
        assertEquals(3, windowStart(lessons(6), realDay, today, fits = 3, now = evening))
    }

    @Test
    fun `окно не режет две пары одного номера`() {
        fun l(n: Int) = ru.whensclass.data.LessonDto(number = n, subject = "П$n")
        val day = listOf(l(1), l(2), l(3), l(4), l(4), l(5))
        // Если четвёртая пара помещается лишь частично, обе её строки остаются за нижней границей.
        org.junit.Assert.assertEquals(1 until 3, windowRange(day, 1, 3))
        // При начале со второй строки четвёртая пара целиком скрыта сверху.
        org.junit.Assert.assertEquals(5 until 6, windowRange(day, 4, 2))
        // Если для двух строк пары доступна лишь одна, границы окна не меняются.
        org.junit.Assert.assertEquals(3 until 4, windowRange(day, 3, 1))
        // При подсчёте скрытых пар учитываются номера, а не число строк.
        org.junit.Assert.assertEquals(3 to 2, hiddenNumbers(day, 3 until 4))
        // Полностью видимая пара в число скрытых не входит.
        org.junit.Assert.assertEquals(1 to 2, hiddenNumbers(day, 1 until 3))
    }
}

