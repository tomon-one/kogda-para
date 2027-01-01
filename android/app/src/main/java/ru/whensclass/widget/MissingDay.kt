package ru.whensclass.widget

import androidx.core.net.toUri
import androidx.compose.runtime.Composable
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.glance.GlanceModifier
import androidx.glance.action.clickable
import android.content.Intent
import androidx.glance.appwidget.action.actionRunCallback
import androidx.glance.appwidget.action.actionStartActivity
import androidx.glance.layout.Column
import androidx.glance.layout.fillMaxWidth
import androidx.glance.layout.padding
import androidx.glance.layout.size
import androidx.glance.text.Text
import androidx.glance.text.TextStyle
import java.time.LocalDate
import java.time.LocalDateTime
import ru.whensclass.data.LessonDto
import ru.whensclass.data.ScheduleDto

/** Показываем «Ещё не опубликовано», только исключив выходной, ошибку и неполные данные на телефоне. */
internal data class Missing(
    val text: String,
    val toSource: Boolean = false,
    /** Обновлять нечего: нажатие ведёт в приложение («выходной», «обновите приложение»). */
    val toApp: Boolean = false,
)

/** Без успешной проверки сегодня телефон мог ещё не получить опубликованное расписание. */
internal fun checkedToday(fetchedAt: Long, today: LocalDate): Boolean =
    fetchedAt >= today.atStartOfDay(COLLEGE_ZONE).toInstant().toEpochMilli()

internal fun missingDay(
    schedule: ScheduleDto,
    day: LocalDate,
    serverBroken: Boolean,
    /** Для недельного виджета — «на эти дни», а не «на этот день». */
    week: Boolean = false,
    /** Телефон проверял сервер сегодня ([checkedToday]). */
    checked: Boolean = true,
    /** Сервер эту сборку не обслуживает (426). */
    unsupported: Boolean = false,
    /** Сбой — колледж правит таблицу ([ru.whensclass.data.ServerState.editing]). */
    editing: Boolean = false,
): Missing {
    val covered = schedule.coverage.size == 2 && runCatching {
        !day.isBefore(LocalDate.parse(schedule.coverage[0])) &&
            !day.isAfter(LocalDate.parse(schedule.coverage[1]))
    }.getOrDefault(false)
    // Выходным считаем пропуск внутри полученного периода. `cov` может выходить за его границы.
    val dates = schedule.days.mapNotNull { runCatching { LocalDate.parse(it.date) }.getOrNull() }
    val inWindow = dates.isNotEmpty() && !day.isBefore(dates.min()) && !day.isAfter(dates.max())
    val off = Missing("Выходной", toApp = true)
    return when {
        // Для одного дня воскресенье означает выходной. В недельном виджете проверяем и следующие дни.
        day.dayOfWeek == java.time.DayOfWeek.SUNDAY && !week -> off
        covered && inWindow -> off
        unsupported -> Missing("Нужно обновить приложение", toApp = true)
        // Сбой — раньше несвежести: при сбое данные всегда стареют, а обновление не поможет.
        serverBroken -> Missing(
            if (editing) "Колледж правит таблицу" else "Сбой: расписание не обновляется", toSource = true,
        )
        // Если дата входит в период листа, но выходит за границы снимка, расписание нужно запросить заново.
        covered || !checked -> Missing(
            if (week) "Расписание на эти дни не загружено" else "Расписание на этот день не загружено",
        )
        // Если причина неизвестна, даём ссылку на исходную таблицу для проверки.
        else -> Missing(
            if (week) "Расписание на эти дни ещё не опубликовано"
            else "Расписание на этот день ещё не опубликовано",
            toSource = true,
        )
    }
}

/**
 * При нехватке места начинаем будущий день с первой пары, прошедший — с последних пар,
 * а сегодняшний — с ближайшей незавершённой.
 */
internal fun windowStart(
    lessons: List<LessonDto>,
    bells: Map<String, List<String>>,
    day: LocalDate,
    fits: Int,
    now: LocalDateTime,
): Int {
    // «Сейчас» приходит параметром: см. currentLessonNumber.
    val today = now.toLocalDate()
    if (day.isAfter(today)) return 0
    if (day.isBefore(today)) return maxOf(0, lessons.size - fits)
    val time = now.toLocalTime()
    val index = lessons.indexOfFirst { lesson ->
        val end = parseTime(bells[lesson.number.toString()]?.getOrNull(1))
        end == null || !time.isAfter(end)
    }
    // Все пары кончились: остаёмся в конце дня, а не прыгаем на утренние.
    if (index < 0) return maxOf(0, lessons.size - fits)
    if (index == 0) return 0
    // У конца дня не оставляем пустоту снизу: окно упирается в последнюю пару.
    return minOf(index, maxOf(0, lessons.size - fits))
}

/**
 * По возможности сдвигаем края видимого диапазона внутрь, чтобы занятия одного номера
 * оставались вместе. Если после сдвига не останется ни одной пары, сохраняем исходный диапазон.
 */
internal fun windowRange(lessons: List<LessonDto>, start: Int, fits: Int): IntRange {
    val end = minOf(lessons.size, start + fits)
    var from = start
    var to = end
    while (from in 1 until to && lessons[from].number == lessons[from - 1].number) from++
    while (to in (from + 1) until lessons.size && lessons[to].number == lessons[to - 1].number) to--
    return if (from < to) from until to else start until end
}

/** Число скрытых номеров до и после видимого диапазона. Учитываем и частично видимые занятия подгрупп. */
internal fun hiddenNumbers(lessons: List<LessonDto>, window: IntRange): Pair<Int, Int> {
    return numbers(lessons.subList(0, window.first)) to
        numbers(lessons.subList(window.last + 1, lessons.size))
}


/** Общие подсказки для всех трёх виджетов. */
internal const val NO_GROUP_HINT = "Откройте приложение и выберите группу или себя"
internal const val NOT_LOADED_HINT = "Расписание ещё не загружено"

/**
 * Надпись вместо пар. [open] — нажатие открывает приложение, а не обновляет: когда обновлять нечего
 * (группа не выбрана, свободный день).
 */
@Composable
internal fun MissingHint(
    text: String,
    colors: Palette,
    sourceUrl: String? = null,
    open: androidx.glance.action.Action? = null,
) {
    Column(
        modifier = GlanceModifier
            .fillMaxWidth()
            .clickable(open ?: actionRunCallback<RefreshAction>()),
    ) {
        Text(
            text,
            style = TextStyle(fontSize = 13.sp, color = colors.textDim),
            modifier = GlanceModifier.padding(vertical = 8.dp),
        )
        // «Нажмите, чтобы обновить» — только когда нажатие и правда обновляет.
        if (open == null && sourceUrl == null) {
            Text(
                "нажмите, чтобы обновить",
                style = TextStyle(fontSize = 11.sp, color = colors.accent),
            )
        } else if (sourceUrl != null) {
            // Не предлагаем повтор запроса, если сервер уже вернул все доступные данные.
            Text(
                "открыть таблицу колледжа",
                style = TextStyle(fontSize = 11.sp, color = colors.accent),
                modifier = GlanceModifier
                    .clickable(actionStartActivity(openSource(sourceUrl))),
            )
        }
    }
}


/** Таблица колледжа в браузере: первоисточник, когда дня у нас нет. */
private fun openSource(url: String): Intent =
    Intent(Intent.ACTION_VIEW, url.toUri())
        .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
