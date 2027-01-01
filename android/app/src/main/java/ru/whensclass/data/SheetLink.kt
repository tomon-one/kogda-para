package ru.whensclass.data

import java.net.URI
import java.time.LocalDate

/**
 * Ссылка на блок выбранного дня в Google Таблицах. У преподавателя нет своей колонки,
 * поэтому используем колонку занятия или строку дня. Если нет ссылки на лист, берём адрес из `/v2/meta`.
 */
fun sheetLink(schedule: ScheduleDto?, day: LocalDate?, fallback: String?): String? {
    val base = schedule?.sourceUrl?.takeIf(::isSheetLink)
        ?: return fallback?.takeIf(::isSheetLink)
    val today = day?.toString()
    val dayDto = today?.let { d -> schedule.days.firstOrNull { it.date == d } }
        // Если даты нет в расписании, открываем следующий доступный день.
        ?: today?.let { d -> schedule.days.firstOrNull { it.date > d } }
    // После повторного заголовка колонка дня может отличаться от колонки группы.
    // У преподавателя и в старых ответах колонка указана у пары. Колонки дополнительных групп пропускаем.
    val own = dayDto?.lessons?.filter { schedule.isTeacher || it.groups == null || it.groups == schedule.groupName }
    val column = dayDto?.column ?: own?.firstNotNullOfOrNull { it.column } ?: schedule.column
    val row = dayDto?.row
    // На каждую пару отводится две строки. При отсутствии звонков берём шесть пар.
    val pairs = schedule.bells.keys.mapNotNull { it.toIntOrNull() }.maxOrNull() ?: 6
    return when {
        // В Google Таблицах на Android отдельная ячейка может оказаться у края экрана.
        // Выделяем весь блок дня шириной в четыре колонки, чтобы начало диапазона было легче найти.
        column != null && row != null ->
            "$base&range=$column$row:${shiftColumn(column, 3)}${row + 2 * pairs - 1}"
        column != null -> "$base&range=${column}1"
        row != null -> "$base&range=A$row"
        else -> base
    }
}

private fun isSheetLink(value: String): Boolean {
    val url = runCatching { URI(value) }.getOrNull() ?: return false
    return url.scheme.equals("https", ignoreCase = true) &&
        url.host.equals("docs.google.com", ignoreCase = true) &&
        url.path?.startsWith("/spreadsheets/d/") == true
}

/** Буквы колонки, сдвинутые на `by`: «EQ» + 4 -> «EU», «Z» + 1 -> «AA». */
internal fun shiftColumn(letters: String, by: Int): String {
    var number = letters.uppercase().fold(0) { acc, ch -> acc * 26 + (ch - 'A' + 1) } + by
    val out = StringBuilder()
    while (number > 0) {
        val rem = (number - 1) % 26
        out.insert(0, 'A' + rem)
        number = (number - 1) / 26
    }
    return out.toString()
}
