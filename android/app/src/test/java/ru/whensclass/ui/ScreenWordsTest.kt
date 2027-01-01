package ru.whensclass.ui

import java.time.LocalDate
import org.junit.Assert.assertEquals
import org.junit.Test
import ru.whensclass.data.DayDto
import ru.whensclass.data.ExamDayDto
import ru.whensclass.data.ExamEventDto
import ru.whensclass.data.ExamsDto
import ru.whensclass.data.HttpFailure
import ru.whensclass.data.RetakeDto
import ru.whensclass.data.RetakeSlotDto
import ru.whensclass.data.RetakesDto

/** Подписи и начальная позиция прокрутки расписания. */
class ScreenWordsTest {

    @Test
    fun `аудитории — при входе используем ответ предзагрузки ровно пять минут`() {
        val memory = RoomsMemory()
        val day = "сегодня 2027-01-11"
        assertEquals(true, memory.beginLoad(day, 0, false, 1000L))
        memory.loadedAt = 1500L
        memory.loadedFor = day
        memory.loadedRetry = 0
        assertEquals(false, memory.beginLoad(day, 0, true, 301499L))
        assertEquals(true, memory.beginLoad(day, 0, true, 301500L))
        assertEquals(true, memory.beginLoad("сегодня 2027-01-12", 0, false, 301501L))
    }

    @Test
    fun `сбой предзагрузки — скрытая вкладка ждёт, открытая пробует снова`() {
        val memory = RoomsMemory()
        val day = "сегодня 2027-01-11"
        assertEquals(true, memory.beginLoad(day, 0, false, 1000L))
        assertEquals(false, memory.beginLoad(day, 0, false, 2000L))
        assertEquals(true, memory.beginLoad(day, 0, true, 3000L))
        assertEquals(true, memory.beginLoad(day, 1, true, 4000L))
        assertEquals(true, memory.beginLoad(day, 1, false, 304000L))
    }

    @Test
    fun `503 — расписания ещё нет, а не «сервер занят»`() {
        assertEquals("Сервер занят, попробуйте через минуту", refreshFailure(HttpFailure(429, "/v1/meta")))
        assertEquals(
            "Сервер сейчас не отдаёт это расписание, на экране прежнее. Не пройдёт за час — " +
                "напишите автору в Telegram: @toomonn",
            refreshFailure(HttpFailure(503, "/v1/meta")),
        )
        assertEquals("Не удалось обновить: нет связи с сервером", refreshFailure(java.io.IOException()))
        assertEquals(
            "Не удалось обновить: сбой на сервере, на экране прежнее. Повторите позже",
            refreshFailure(HttpFailure(500, "/v1/meta")),
        )
    }

    @Test
    fun `счёт идёт с — в родительном падеже`() {
        val today = LocalDate.of(2026, 9, 25)
        assertEquals("с сегодняшнего дня", tallySince(today, today))
        assertEquals("со вчерашнего дня", tallySince(today.minusDays(1), today))
        assertEquals("с 23 сентября", tallySince(today.minusDays(2), today))
    }

    @Test
    fun `дня нет в окне — ближайший к нему, а не понедельник`() {
        val days = listOf("2026-09-14", "2026-09-15", "2026-09-21").map { DayDto(date = it) }
        assertEquals(1, dayIndex(days, "2026-09-15"))
        // Если воскресенья в списке нет, выбирается следующий день.
        assertEquals(2, dayIndex(days, "2026-09-20"))
        // Когда сегодня уже за пределами расписания, нужен его последний день.
        assertEquals(2, dayIndex(days, "2026-09-24"))
        assertEquals(0, dayIndex(emptyList(), "2026-09-24"))
    }

    @Test
    fun `плашки — строкой над днём, на котором список открылся`() {
        // Дни 0..4, плашки перед днём 2: строки 0, 1, плашки, 2, 3, 4.
        val rows = DayRows(2)
        assertEquals(listOf(0, 1, 3, 4, 5), (0..4).map(rows::of))
        assertEquals(listOf(0, 1, null, 2, 3, 4), (0..5).map(rows::day))
        // К дню 2 — вместе с плашками над ним, к остальным — к самому дню.
        assertEquals(2, rows.toward(2))
        assertEquals(4, rows.toward(3))
        assertEquals(1, rows.toward(1))
        // Плашек нет — строка и есть день.
        val plain = DayRows(-1)
        assertEquals(listOf(0, 1, 2), (0..2).map(plain::of))
        assertEquals(listOf(0, 1, 2), (0..2).map(plain::day))
        assertEquals(2, plain.toward(2))
    }

    @Test
    fun `название вкладки по периоду, будущие графики доступны сразу`() {
        val exams = ExamsDto(listOf(ExamDayDto("2026-12-25", "А", emptyList()), ExamDayDto("2026-12-21", "Б", emptyList())))
        val retakes = RetakesDto(rows = listOf(RetakeDto("А", slots = listOf(RetakeSlotDto("2026-12-24", "2026-12-28")))))
        fun on(day: Int) = assessment(exams, retakes, LocalDate.of(2026, 12, day))
        assertEquals(Assessment("Аттестация", Tab.EXAMS, true), on(20))
        assertEquals("Экзамены", on(21).title)
        assertEquals("Экзамены", on(23).title)
        assertEquals("Аттестация", on(24).title)
        assertEquals("Аттестация", on(25).title)
        assertEquals(Assessment("Пересдачи", Tab.RETAKES, true), on(28))
        assertEquals(false, on(29).live)
        assertEquals(Tab.RETAKES, assessment(null, retakes, LocalDate.of(2026, 12, 20)).first)
        assertEquals(false, assessment(null, null, LocalDate.of(2026, 12, 20)).live)
    }

    @Test
    fun `поиск экзаменов учитывает адресата только при запросе своего имени`() {
        val own = ExamEventDto("Алгебра", listOf("Иванов"), "9:00", "", audience = listOf("group:a"))
        val other = ExamEventDto("С++ [2]", listOf("Петров"), "11:00", "")
        val day = ExamDayDto("2027-01-11", "Б-123/2", listOf(own, other))
        fun find(query: String) = filterExams(listOf(day), query, "А-123/1", "group:a").singleOrNull()?.events

        assertEquals(day.events, find("  "))
        assertEquals(day.events, find("б-123"))
        assertEquals(listOf(own), find(" а-123/1 "))
        assertEquals(null, find("А-123"))
        assertEquals(listOf(other), find("с++ [2]"))
        assertEquals(listOf(other), find("ПЕТРОВ"))
    }

    @Test
    fun `одно время обозначает начало, интервал и пояснение сохраняются`() {
        assertEquals("Начало в 17:40", assessmentTime("17:40"))
        assertEquals("Начало в 8:20", assessmentTime(" 8.20 "))
        assertEquals("17:40–19:00", assessmentTime("17:40–19:00"))
        assertEquals("после консультации", assessmentTime("после консультации"))
        assertEquals("", assessmentTime(""))
    }
}
