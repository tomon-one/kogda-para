package ru.whensclass.ui

import java.time.LocalDateTime
import ru.whensclass.data.LessonDto
import ru.whensclass.data.ScheduleDto
import ru.whensclass.widget.currentLessonNumber
import ru.whensclass.widget.onlineLabel
import ru.whensclass.widget.parseTime
import ru.whensclass.widget.roomLabel

/**
 * «Где преподаватель сейчас» — только по расписанию: идущая пара (номер, место, группы, до
 * скольки), окно между парами или «пар больше нет». Перемен и уходов не знаем — об этом говорит
 * подпись рядом. null — сказать нечего: день служба не прочитала.
 */
fun teacherNow(schedule: ScheduleDto, now: LocalDateTime): String? {
    val today = now.toLocalDate()
    val date = today.toString()
    val day = schedule.days.firstOrNull { it.date == date }
    if (day == null) {
        val cov = schedule.coverage
        return "Сегодня пар нет".takeIf { cov.size == 2 && date in cov[0]..cov[1] }
    }
    // Что в этот день, служба не знает: «свободен» было бы выдумкой.
    if (day.unreadMark != null) return null
    if (day.absent) return "Сегодня выходной"
    val bells = schedule.bellsOf(day)
    val lessons = day.lessons.filterNot { it.isCancelled }
    if (lessons.isEmpty()) return "Сегодня пар нет"

    currentLessonNumber(bells, today, now)?.let { current ->
        val at = lessons.filter { it.number == current }
        if (at.isNotEmpty()) {
            val parts = mutableListOf("Сейчас $current-я пара")
            placeOf(at)?.let(parts::add)
            groupsOf(at)?.let(parts::add)
            bells[current.toString()]?.getOrNull(1)?.let { parts.add("до $it") }
            return parts.joinToString(", ")
        }
    }

    val nowSeconds = now.toLocalTime().toSecondOfDay()
    val windows = lessons.map { it.number }.distinct().map { number ->
        val range = bells[number.toString()] ?: return null
        val start = parseTime(range.getOrNull(0)) ?: return null
        val end = parseTime(range.getOrNull(1)) ?: return null
        if (end <= start) return null
        Window(start.toSecondOfDay(), end.toSecondOfDay(), range[0], range[1])
    }
    val next = windows.filter { it.start > nowSeconds }.minByOrNull { it.start }
        ?: return "На сегодня пар больше нет"
    val previous = windows.filter { it.end <= nowSeconds }.maxByOrNull { it.end }
    return if (previous != null) "Свободен с ${previous.endText} до ${next.startText}"
    else "Свободен до ${next.startText}"
}

private class Window(val start: Int, val end: Int, val startText: String, val endText: String)

/** Место пары: «онлайн», «каб. 214»; у блока в двух кабинетах — через запятую. */
private fun placeOf(lessons: List<LessonDto>): String? {
    return lessons.mapNotNull { if (it.isOnline) onlineLabel(it) else roomLabel(it.room) }
        .distinct().joinToString(", ").ifEmpty { null }
}

/** Группы пары: у преподавателя подпись стоит у каждой. */
private fun groupsOf(lessons: List<LessonDto>): String? =
    lessons.mapNotNull { it.groups?.trim()?.takeIf(String::isNotEmpty) }
        .distinct().joinToString(", ").ifEmpty { null }
