package ru.whensclass.data

import java.time.LocalDate
import java.time.LocalDateTime
import kotlinx.serialization.json.Json
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test
import ru.whensclass.notify.LessonAlarms
import ru.whensclass.widget.currentLessonNumber
import ru.whensclass.widget.lessonTime
import ru.whensclass.widget.nextLesson
import ru.whensclass.widget.nextTick
import ru.whensclass.widget.millisOf
import ru.whensclass.widget.refreshDue
import ru.whensclass.widget.weekDays
import ru.whensclass.work.lessonChecks

/**
 * День со своими звонками: колледж сокращает пары перед праздником и пишет
 * время в таблице. У такого дня время, подсветка и напоминания — по его
 * звонкам, у остальных — по обычным.
 */
class DayBellsTest {

    private val json = Json { ignoreUnknownKeys = true }
    private val monday = LocalDate.of(2026, 10, 5)
    private val tuesday = monday.plusDays(1)

    private val body = """
        {"v":1,"g":"isp-924-1","gn":"ИСП-924/1","gen":"2026-10-05T00:00:00Z",
         "bells":{"1":["09:00","10:30"],"2":["10:40","12:10"],"5":["16:00","17:30"]},
         "days":[
          {"d":"2026-10-05","bl":{"1":["09:00","10:00"],"2":["10:10","11:10"],"5":["13:50","14:50"]},
           "l":[{"n":1,"s":"Физика"},{"n":2,"s":"История"},{"n":5,"s":"Право"}]},
          {"d":"2026-10-06","l":[{"n":2,"s":"Химия"},{"n":5,"s":"Право"}]}]}
    """.trimIndent()

    private val schedule = json.decodeFromString<ScheduleDto>(body)

    @Test
    fun `открытый экран следует проверкам сервера и ждёт окончания разбора`() {
        val bells = listOf("08:20", "10:00", "11:50", "13:30", "15:20", "17:00", "18:40")
            .mapIndexed { i, t -> (i + 1).toString() to listOf(t) }.toMap()
        val hits = (0..1439).filter { minute ->
            val now = monday.atStartOfDay().plusMinutes(minute.toLong())
            val last = millisOf(now.minusSeconds(30))
            assertFalse(refreshDue(bells, now.plusSeconds(19), last, 20))
            refreshDue(bells, now.plusSeconds(20), last, 20)
        }
        val planned = hits.filter { it % 5 == 0 }
        assertEquals(82, planned.size)
        assertEquals(planned.flatMap { listOf(it, it + 2) }, hits)
        assertEquals(360, hits.first())
        assertEquals(1420, planned.last())
        assertTrue(hits.containsAll(listOf(690, 790, 1110, 1115, 1120, 1125, 1130)))
        assertFalse(refreshDue(bells, monday.atTime(5, 59), 0, 20))
    }

    @Test
    fun `ждём повтор службы и сверяемся между проверками`() {
        val now = monday.atTime(13, 20, 30)
        val last = millisOf(now)
        assertTrue(refreshDue(emptyMap(), now, last - 10_000, 30))
        assertFalse(refreshDue(emptyMap(), now.plusSeconds(119), last, 30))
        assertTrue(refreshDue(emptyMap(), now.plusMinutes(2), last, 30))
        assertFalse(refreshDue(emptyMap(), now.plusMinutes(3), last + 120_000, 30))
        assertTrue(refreshDue(emptyMap(), now.plusMinutes(7), last + 120_000, 30))
    }

    @Test
    fun `в фоне только свои пары по сетке дня и за двадцать минут до них`() {
        assertEquals(
            listOf("08:40", "09:00", "09:50", "10:10", "13:30", "13:50"),
            schedule.lessonChecks(monday.atStartOfDay()).map { it.toLocalTime().toString() },
        )
        assertEquals(
            listOf("10:20", "10:40", "15:40", "16:00"),
            schedule.lessonChecks(tuesday.atStartOfDay()).map { it.toLocalTime().toString() },
        )
        assertTrue(schedule.lessonChecks(tuesday.plusDays(1).atStartOfDay()).isEmpty())
    }

    @Test
    fun `совпадающие пары дают одну проверку, отменённые и соседняя подгруппа пропускаются`() {
        val day = DayDto(monday.toString(), listOf(
            LessonDto(1, "Физика", cancelled = 1),
            LessonDto(2, "Химия", groups = "ИСП-924/2"),
            LessonDto(5, "Право"), LessonDto(5, "История"),
        ))
        val own = schedule.copy(days = listOf(day))
        assertEquals(2, own.lessonChecks(monday.atStartOfDay()).size)
        assertEquals(4, own.copy(kind = "teacher").lessonChecks(monday.atStartOfDay()).size)
    }

    @Test
    fun `свои звонки — у своего дня, у остальных обычные`() {
        assertEquals("10:10–11:10", lessonTime(schedule.bellsOf(schedule.days[0]), 2))
        assertEquals("10:40–12:10", lessonTime(schedule.bellsOf(schedule.days[1]), 2))
        assertEquals(schedule.bells, schedule.bellsOn(tuesday))
        // Дня в расписании нет — обычные.
        assertEquals(schedule.bells, schedule.bellsOn(monday.minusDays(2)))
        assertEquals(schedule.bells, schedule.bellsOf(null))
    }

    @Test
    fun `идущая пара и следующий звонок — по звонкам дня`() {
        val now = monday.atTime(10, 20)
        assertEquals(2, currentLessonNumber(schedule.bellsOn(monday), monday, now))
        assertEquals(monday.atTime(11, 10), nextTick(schedule.bellsOn(monday), now))
        assertEquals("История", nextLesson(schedule, now)?.lesson?.subject)
        // По обычной сетке в 12:00 шла бы вторая, по своей следующая — пятая.
        assertEquals("Право", nextLesson(schedule, monday.atTime(12, 0))?.lesson?.subject)
    }

    @Test
    fun `напоминание — за минуты до звонка этого дня`() {
        val plan = LessonAlarms.plan(schedule, minutes = 5, now = LocalDateTime.of(2026, 10, 5, 6, 0))
        assertEquals(
            listOf("2026-10-05T08:55", "2026-10-05T10:05", "2026-10-05T13:45", "2026-10-06T10:35", "2026-10-06T15:55"),
            plan.map { it.at.toString() },
        )
        assertTrue(LessonAlarms.stillOn(schedule, "2026-10-05T13:50|Право"))
        assertFalse(LessonAlarms.stillOn(schedule, "2026-10-05T16:00|Право"))
        assertTrue(LessonAlarms.stillOn(schedule, "2026-10-06T16:00|Право"))
    }

    @Test
    fun `день от другой группы приходит со своими звонками`() {
        val mine = schedule.copy(days = listOf(DayDto(date = "2026-10-03"), schedule.days[1]))
        val merged = combineGroups(mine, listOf("ИСП-924/2" to schedule))
        assertEquals(listOf("2026-10-03", "2026-10-05", "2026-10-06"), merged.days.map { it.date })
        assertEquals("09:00–10:00", lessonTime(merged.bellsOn(monday), 1))
        assertEquals(schedule.bells, merged.bellsOn(tuesday))
    }

    @Test
    fun `в недельном виджете звонки едут вместе с днём`() {
        val week = weekDays(schedule.days, monday)
        assertEquals(listOf(true, false), week.map { it.ownBells.isNotEmpty() })
    }

    @Test
    fun `свои звонки переживают сохранение`() {
        val saved = json.decodeFromString<ScheduleDto>(json.encodeToString(ScheduleDto.serializer(), schedule))
        assertEquals(schedule.days[0].ownBells, saved.days[0].ownBells)
        assertTrue(saved.days[1].ownBells.isEmpty())
    }

    @Test
    fun `новая сетка на семь пар меняет подсветку, виджет и напоминания только на свой день`() {
        val date = LocalDate.of(2027, 1, 11)
        val grid = mapOf(
            "1" to listOf("08:20", "09:50"), "2" to listOf("10:00", "11:30"),
            "3" to listOf("11:50", "13:20"), "4" to listOf("13:30", "15:00"),
            "5" to listOf("15:20", "16:50"), "6" to listOf("17:00", "18:30"),
            "7" to listOf("18:40", "20:10"),
        )
        val day = DayDto(date = date.toString(), ownBells = grid, lessons = (1..7).map { LessonDto(it, "Предмет $it") })
        val changed = schedule.copy(days = listOf(schedule.days[1], day))
        assertEquals(schedule.bells, changed.bellsOn(tuesday))
        assertEquals(7, currentLessonNumber(changed.bellsOn(date), date, date.atTime(19, 20)))
        assertEquals(7, nextLesson(changed, date.atTime(18, 35))?.lesson?.number)
        fun alarms(lessons: List<LessonDto>) = LessonAlarms.plan(
            changed.copy(days = listOf(day.copy(lessons = lessons))), minutes = 20, now = date.atTime(6, 0),
        ).map { it.at.toLocalTime().toString() }
        // На короткой перемене напоминание попало бы на предыдущую пару или её конец.
        assertEquals(listOf("08:00"), alarms(day.lessons))
        assertEquals(listOf("08:00", "09:40", "11:30", "13:10", "15:00", "16:40", "18:20"),
            day.lessons.map { alarms(listOf(it)).single() })
    }
}
