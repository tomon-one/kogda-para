package ru.whensclass.notify

import java.time.LocalDateTime
import org.junit.Assert.assertEquals
import org.junit.Test
import ru.whensclass.data.DayDto
import ru.whensclass.data.LessonDto
import ru.whensclass.data.ScheduleDto

/** Напоминание нужно перед первой парой и после окна, но не во время предыдущей пары. */
class LessonPlanTest {

    // При перемене в 20 минут напоминание за 20 минут совпадает с концом предыдущей пары.
    private val bells = mapOf(
        "1" to listOf("09:00", "10:30"),
        "2" to listOf("10:40", "12:10"),
        "3" to listOf("12:30", "14:00"),
        "4" to listOf("14:20", "15:50"),
    )

    private val night = LocalDateTime.of(2026, 9, 8, 6, 0)

    private fun lesson(number: Int, cancelled: Boolean = false) =
        LessonDto(number = number, subject = "Пара $number", cancelled = if (cancelled) 1 else 0)

    private fun day(vararg lessons: LessonDto) = ScheduleDto(
        groupId = "isp-924-1",
        groupName = "ИСП-924/1",
        generatedAt = "2026-09-08T00:00:00Z",
        bells = bells,
        days = listOf(DayDto(date = "2026-09-08", lessons = lessons.toList())),
    )

    @Test
    fun `подряд идущие пары дают одно напоминание`() {
        val plan = LessonAlarms.plan(day(lesson(1), lesson(2), lesson(3)), minutes = 20, now = night)

        assertEquals(listOf(1), plan.map { it.lesson.number })
    }

    @Test
    fun `пара после окна напоминает о себе отдельно`() {
        // Окно вместо второй пары оставляет время на напоминание перед третьей.
        val plan = LessonAlarms.plan(day(lesson(1), lesson(3), lesson(4)), minutes = 20, now = night)

        assertEquals(listOf(1, 3), plan.map { it.lesson.number })
    }

    @Test
    fun `отменённая пара делает окно, а не тишину`() {
        val plan = LessonAlarms.plan(
            day(lesson(1), lesson(2, cancelled = true), lesson(3)),
            minutes = 20,
            now = night,
        )

        // Отмена второй пары тоже создаёт окно перед третьей.
        assertEquals(listOf(1, 3), plan.map { it.lesson.number })
    }

    @Test
    fun `короткое напоминание попадает в перемену и остаётся`() {
        // Напоминание за пять минут попадает в десятиминутную перемену.
        val plan = LessonAlarms.plan(day(lesson(1), lesson(2)), minutes = 5, now = night)

        assertEquals(listOf(1, 2), plan.map { it.lesson.number })
    }

    @Test
    fun `день, начинающийся не с первой пары`() {
        val plan = LessonAlarms.plan(day(lesson(3), lesson(4)), minutes = 20, now = night)

        assertEquals(listOf(3), plan.map { it.lesson.number })
    }

    @Test
    fun `без времени окончания напоминание остаётся`() {
        // Если время окончания предыдущей пары неизвестно, напоминание сохраняется.
        val half = mapOf("1" to listOf("09:00"), "2" to listOf("10:40", "12:10"))
        val schedule = ScheduleDto(
            groupId = "isp-924-1",
            groupName = "ИСП-924/1",
            generatedAt = "2026-09-08T00:00:00Z",
            bells = half,
            days = listOf(DayDto(date = "2026-09-08", lessons = listOf(lesson(1), lesson(2)))),
        )

        val plan = LessonAlarms.plan(schedule, minutes = 20, now = night)

        assertEquals(listOf(1, 2), plan.map { it.lesson.number })
    }

    // Соседняя подгруппа

    private fun neighbour(number: Int) =
        LessonDto(number = number, subject = "Соседская $number", groups = "ИСП-924/2")

    @Test
    fun `пара соседки не глушит напоминание о своей первой и сама не напоминает`() {
        // Первая пара своей группы стоит третьей, первые две относятся к другой подгруппе.
        val plan = LessonAlarms.plan(
            day(neighbour(1), neighbour(2), lesson(3)), minutes = 20, now = night,
        )
        assertEquals(listOf(3), plan.map { it.lesson.number })
    }

    @Test
    fun `своя пара на общем номере подписана своим именем — и напоминает`() {
        // При совпадении номеров у своей пары тоже может быть подпись группы.
        val own = LessonDto(number = 1, subject = "Физика", groups = "ИСП-924/1")
        val plan = LessonAlarms.plan(day(own, neighbour(1), lesson(2)), minutes = 20, now = night)
        assertEquals(listOf("Физика"), plan.map { it.lesson.subject })
    }

    @Test
    fun `у преподавателя подпись группы у каждой пары — все свои`() {
        val teacher = day(
            LessonDto(number = 1, subject = "Физика", groups = "ИСП-924/1"),
            LessonDto(number = 3, subject = "Физика", groups = "ИСП-924/2"),
        ).copy(kind = "teacher")
        assertEquals(listOf(1, 3), LessonAlarms.plan(teacher, minutes = 20, now = night).map { it.lesson.number })
    }

    @Test
    fun `посреди дня прошедшее не напоминает, а пара после окна — да`() {
        // На момент расчёта вторая пара уже началась.
        val noon = LocalDateTime.of(2026, 9, 8, 11, 0)
        // Время первых двух напоминаний прошло. После окна остаётся напоминание в 14:00.
        val plan = LessonAlarms.plan(day(lesson(1), lesson(2), lesson(4)), minutes = 20, now = noon)
        assertEquals(listOf(4), plan.map { it.lesson.number })
        // Занятость нужно учесть до отсева прошедших напоминаний.
        // Иначе появится напоминание о третьей паре в момент окончания второй.
        val during = LessonAlarms.plan(day(lesson(1), lesson(2), lesson(3)), minutes = 20, now = noon)
        assertEquals(emptyList<Int>(), during.map { it.lesson.number })
    }

    @Test
    fun `напоминание о паре, которую отменили, снимается, о прежней — нет`() {
        // Отмена пары снимает и напоминание о ней.
        val key = "2026-09-08T10:40|Пара 2"
        assertEquals(true, LessonAlarms.stillOn(day(lesson(1), lesson(2)), key))
        assertEquals(false, LessonAlarms.stillOn(day(lesson(1), lesson(2, cancelled = true)), key))
        assertEquals(false, LessonAlarms.stillOn(day(lesson(1)), key))
        val other = day(neighbour(2).copy(subject = "Пара 2"))
        assertEquals(false, LessonAlarms.stillOn(other, key))
        assertEquals(true, LessonAlarms.stillOn(other.copy(kind = "teacher"), key))
    }

    @Test
    fun `кнопка «Войти» — только по ссылке известного сервиса вебинаров`() {
        val online = LessonDto(number = 2, subject = "Пара 2", url = "https://my.mts-link.ru/j/1/2")
        assertEquals("https://my.mts-link.ru/j/1/2", LessonAlarms.joinUrl(listOf(online)))
        // Ссылки на посторонние домены нельзя открывать из уведомления в одно касание.
        assertEquals(null, LessonAlarms.joinUrl(listOf(online.copy(url = "https://example.com/x"))))
        assertEquals(null, LessonAlarms.joinUrl(listOf(lesson(2))))
        // По ключу напоминания можно найти ссылку, добавленную после его отправки.
        val key = "2026-09-08T10:40|Пара 2"
        assertEquals("https://my.mts-link.ru/j/1/2", LessonAlarms.joinUrl(LessonAlarms.lessonsOf(day(lesson(1), online), key)))
    }

    @Test
    fun `блок пополам — одно напоминание об обеих парах номера`() {
        val german = LessonDto(number = 4, subject = "Немецкий", room = "55/1")
        val english = LessonDto(number = 4, subject = "Английский", room = "467")
        val plan = LessonAlarms.plan(day(german, english), minutes = 15, now = night)

        assertEquals(1, plan.size)
        assertEquals(listOf("Немецкий", "Английский"), plan.single().lessons.map { it.subject })
        assertEquals("Немецкий / Английский", plan.single().subject)
        // Общий префикс пишется один раз, чтобы в заголовке поместились оба языка.
        assertEquals("Иностранный язык: немецкий / английский",
            ru.whensclass.widget.joinSubjects(listOf("Иностранный язык, немецкий", "Иностранный язык, английский")))
        assertEquals("Физика", ru.whensclass.widget.joinSubjects(listOf("Физика")))
        // Если одну из двух пар отменили, напоминание о второй остаётся.
        val key = "2026-09-08T14:20|Немецкий\u001fАнглийский"
        assertEquals(true, LessonAlarms.stillOn(day(german.copy(cancelled = 1), english), key))
        assertEquals(false, LessonAlarms.stillOn(day(german.copy(cancelled = 1), english.copy(cancelled = 1)), key))
    }

    @Test
    fun `замена половины меняет заголовок, ссылку и ключ напоминания`() {
        val physics = LessonDto(1, "Физика")
        val history = LessonDto(1, "История")
        val maths = LessonDto(1, "Математика", url = "https://webinar.ru/example", note = "вместо: Физика")
        val previous = LessonAlarms.plan(day(physics, history), 20, night).single()
        val next = requireNotNull(LessonAlarms.currentAlarm(day(maths, history), previous.key, 20, previous.names))
        assertEquals("Математика / История", next.subject)
        assertEquals(maths.url, LessonAlarms.joinUrl(next.lessons))
        assertEquals("Математика", LessonAlarms.currentAlarm(day(maths), next.key, 20, next.names)?.subject)
        assertEquals(null, LessonAlarms.currentAlarm(day(physics.copy(cancelled = 1)), previous.key, 20, previous.names))
    }

    @Test
    fun `отменённая половинка названа в напоминании о другой`() {
        val german = LessonDto(number = 4, subject = "Немецкий", room = "55/1", teachers = listOf("Миллер Д. Х."), cancelled = 1)
        val english = LessonDto(number = 4, subject = "Английский", room = "467", teachers = listOf("Уэллс Д. Р."))
        val alarm = LessonAlarms.plan(day(german, english), minutes = 15, now = night).single()

        assertEquals("Английский", alarm.subject)
        assertEquals("4 пара\nКаб. 467 — Английский. Уэллс Д. Р.\nОтменена — Немецкий. Миллер Д. Х.", LessonAlarms.text(alarm))
    }
}
