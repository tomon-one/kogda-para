package ru.whensclass.widget

import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.Dp
import androidx.glance.layout.size
import java.time.LocalDate
import ru.whensclass.data.DayDto
import ru.whensclass.data.LessonDto

/** «Неделя 7–12 сент.» по крайним дням расписания; без дат — просто «Неделя». */
internal fun weekTitle(days: List<WeekDay>): String {
    val from = days.minOfOrNull { it.date }
    val to = days.maxOfOrNull { it.date }
    return if (from == null || to == null) "Неделя" else formatWeekRange(from, to)
}

/** Недельный виджет — сегодня и шесть дней вперёд. */
internal const val WEEK_AHEAD = 6L

/**
 * С масштабом шрифта меняется только высота текста. Отступы остаются постоянными.
 * Glance не сообщает размеры строк, поэтому используем замеры на TECNO при масштабе 1,0 и 2,0.
 */
internal class RowSize(private val pad: Float, private val text: Float) {
    fun at(scale: Float): Dp = (pad + text * scale).dp
}

/** Шапка с логотипом и группой плюс отступы — то, что списку не достаётся. */
internal val HEADER_SPACE = RowSize(16f, 46f)

private val TITLE_ROW = RowSize(5f, 16f)
private val LESSON_ROW = RowSize(4f, 15f)
private val EMPTY_ROW = RowSize(3f, 14f)
internal val SUMMARY_ROW = RowSize(5f, 16f)

/** Раскладка недели: [open] ближайших дней парами, [shown] дней всего, остальные — «и ещё N дней». */
internal data class WeekFit(val open: Int, val shown: Int)

/**
 * По высотам [heights] определяем, сколько ближайших дней можно показать полностью.
 * Остальные дни сворачиваем в сводки или строку «и ещё N дней». У первого дня с занятиями
 * приоритет перед дальними сводками, чтобы была видна текущая пара.
 */
internal fun fitWeek(
    heights: List<Float>,
    free: Float,
    summary: Float,
    firstHasLessons: Boolean = true,
): WeekFit {
    val n = heights.size
    // Для [open] развёрнутых дней добавляем сводки и при необходимости строку «и ещё N дней».
    // Если места не хватает даже на развёрнутые дни, возвращаем null.
    fun shown(open: Int): Int? {
        val used = heights.take(open).sum()
        if (used + (n - open) * summary <= free) return n
        val room = ((free - used - summary) / summary).toInt()
        return if (room < 0) null else open + room.coerceAtMost(n - open - 1)
    }
    val whole = (n downTo 0).firstOrNull { shown(it) == n }
    return when {
        whole != null && whole > 0 -> WeekFit(whole, n)
        n > 0 && firstHasLessons && shown(1) != null -> WeekFit(1, shown(1)!!)
        whole != null -> WeekFit(0, n)
        else -> WeekFit(0, (shown(0) ?: 0).coerceAtLeast(1))
    }
}

internal fun dayHeight(day: WeekDay, scale: Float = 1f): Dp =
    TITLE_ROW.at(scale) + if (day.lessons.isEmpty()) EMPTY_ROW.at(scale) else LESSON_ROW.at(scale) * day.lessons.size


/** День недели в виджете: заголовок и пары, если они есть. */
internal class WeekDay(
    val date: LocalDate,
    val title: String,
    val isToday: Boolean,
    val lessons: List<LessonDto>,
    val absent: Boolean = false,
    /** Сервер день не прочитал: пары прежние или их нет вовсе. */
    val unread: ru.whensclass.data.UnreadDay? = null,
    /** Свои звонки дня; пусто — обычные. */
    val ownBells: Map<String, List<String>> = emptyMap(),
    /** Календарный график: сессия, каникулы или практика. */
    val state: ru.whensclass.data.DayState? = null,
)

internal fun weekDays(days: List<DayDto>, today: LocalDate): List<WeekDay> {
    return days.mapNotNull { day ->
        val date = runCatching { LocalDate.parse(day.date) }.getOrNull() ?: return@mapNotNull null
        // Для экономии места исключаем прошедшие дни.
        if (date.isBefore(today)) return@mapNotNull null
        // Из двух недель на телефоне показываем только ближайшие семь дней.
        if (date.isAfter(today.plusDays(WEEK_AHEAD))) return@mapNotNull null
        WeekDay(
            date, formatWeekDay(date), date == today, day.lessons, day.absent,
            unread = day.unread, ownBells = day.ownBells, state = day.state,
        )
    }
}
