package ru.whensclass.ui

import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test
import ru.whensclass.data.DayDto
import ru.whensclass.data.LessonDto
import ru.whensclass.data.ScheduleDto

/** Подпись к картинке дня: строки для чата — то же, что видно в карточке дня. */
class DayShareTextTest {

    private val bells = mapOf(
        "1" to listOf("09:00", "10:30"),
        "3" to listOf("12:10", "13:40"),
    )

    @Test
    fun `суббота с парами только у второй группы делится её расписанием`() {
        val schedule = ScheduleDto("isp-1", "ИСП-924/1", "", groupIds = listOf("isp-1", "isp-2"))
        val day = DayDto(date = "2026-11-28", lessons = listOf(LessonDto(3, "Физика", slots = listOf(1))))
        assertEquals(1, dayShareSlot(schedule, day))
        assertEquals("Пары с 12:10 до 13:40", dayShareText(day, bells, slot = 1))
        assertEquals(0, dayShareSlot(schedule, day.copy(lessons = day.lessons + LessonDto(1, "История", slots = listOf(0)))))
        assertNull(dayShareSlot(schedule, day.copy(lessons = day.lessons.map { it.copy(cancelled = 1) })))
    }

    @Test
    fun `первая строка — звонки дня, дальше пары со ссылкой`() {
        val day = DayDto(
            date = "2026-11-18",
            lessons = listOf(
                LessonDto(number = 1, subject = "Математика"),
                LessonDto(number = 3, subject = "Управление проектами", url = "https://example.test/p"),
            ),
        )
        assertEquals(
            "Пары с 09:00 до 13:40\n3 Пара: Управление проектами, https://example.test/p",
            dayShareText(day, bells),
        )
    }

    @Test
    fun `название — короткое из словаря службы, как на картинке`() {
        val day = DayDto(
            date = "2026-11-18",
            lessons = listOf(
                LessonDto(
                    number = 3,
                    subject = "Управление проектами",
                    shortSubject = "проекты",
                    url = "https://example.test/p",
                ),
            ),
        )
        assertEquals(
            "Пары с 12:10 до 13:40\n3 Пара: Проекты, https://example.test/p",
            dayShareText(day, bells),
        )
    }

    @Test
    fun `подгруппы сохраняют разные ссылки и не дублируют одинаковые`() {
        val one = LessonDto(1, "Физика", url = "https://example.test/one")
        val two = one.copy(url = "https://example.test/two")
        val day = DayDto(date = "2026-11-18", lessons = listOf(one, two, one))
        assertEquals(
            "Пары с 09:00 до 10:30\n1 Пара: Физика, https://example.test/one\n1 Пара: Физика, https://example.test/two",
            dayShareText(day, bells),
        )
    }

    @Test
    fun `без ссылок — только звонки, без пар — подписи нет`() {
        val one = DayDto(date = "2026-11-18", lessons = listOf(LessonDto(number = 1, subject = "Физика")))
        assertEquals("Пары с 09:00 до 10:30", dayShareText(one, bells))
        assertNull(dayShareText(DayDto(date = "2026-11-18"), bells))
        // Всё отменили — пар нет, и подписи тоже.
        assertNull(dayShareText(DayDto(date = "2026-11-18", lessons = listOf(LessonDto(1, "Физика", cancelled = 1))), bells))
    }
}
